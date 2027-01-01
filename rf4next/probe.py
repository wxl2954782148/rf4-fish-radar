# -*- coding: utf-8 -*-
"""鱼状态探针（移植自鲸鱼娘 FishStateProbe.cs 的 Sample / ReadOwnFishActors / WorldPosition / DistanceSpeed）。

读取链（4.0.25755，全部只读，每步都带类型校验）：
    GameAssembly + TypeCacheRva(0x7084250) → cache
    cache+58376 = GameController 类 → +184 静态区 → *static = GameController 实例
    GameController+40 → GameLevelLoader → +112 → FishingSceneController → +72 → Fisher
    Fisher+224 = 手持钓组(RodReelRigFishingSet)；Fisher+360 = List<FishingSet>（已放下的竿）
    cache+46608 → 鱼对象注册表（类 JIIIJJJJ…）→ Dictionary<Guid, Fish> → 每条 Fish:
        +236 状态(2=搏鱼中)，+64 持钩对象(bite)，+48 Transform，+72 环境(鱼深)，+160/+216 所属钓组
    bite+56 → 鱼实例信息（+56 GUID，+40 品质原值，+112 鱼种 key(String)，+136 重量g）
    鱼深：BodyEnvironment+33 启用标志，+72 水深(米)

帧字段：竿地址、是否手持、鱼 GUID、状态、鱼深、距离、远近速度、耐力%、初始耐力。
"""
from __future__ import annotations

import math
import os
import struct
import threading
import time
from dataclasses import dataclass, field

from .layout import Inspector, LayoutMismatch, LayoutNotReady, load_profile
from .mem import ProcessMemory, MemoryError_

TYPE_CACHE_RVA = 0x7084250           # 4.0.25755 类型缓存 RVA（0x72424E0 为 4.0.25725）
RVA_GC_CLASS_CACHE = 58376           # GameController 在类型缓存里的位置(字节偏) = 7297*8
RVA_FISH_REGISTRY = 46608            # 鱼对象注册表根 = 5826*8
RVA_FISH_KLASS = 19984               # Fish 类 = 2498*8
FISH_ACTOR_CLASS = "JIIIJJJJIJJIJIJJJIIJJJJJJJJJJJIIJJIJIIIIJJJIIII"

# ---- 出线米数（4.0.25755）：钓组(RodReelRigFishingSet)+576 float；+616 为同值副本；+532/+500 略小约 0.1~0.3 ----
SET_CLASS = "RodReelRigFishingSet"
SET_LINE_OUT = ("IIJJIIJIIIIJJJIIJIJJIJJIJJIJJIJJJJJIIJIJJJJIIJJ", 576, 12)
SET_LINE_OUT_ALT = ("JJIIIJIJJJIJIIJIIJJIIJJIIJJIIIIIIIIJIIJIJJJIIIJ", 616, 12)
# 耐力（25755）：bite 对象本身（GameAssembly .u6mod RVA 0x7a2ca30 耐力函数实锤：
# 类名校验 BITE_CLASS + 解码 +76/+80 上限(>0)、+112/+116 已做功(>=0)，pct=1-work/cap）
BITE_STAM_CLASS = "JIIJIJIJIJIIIJJJJIJJIIJJJIIJJJIJJJJJIIIIJIJJIJJ"
BITE_CAP_76 = ("JIJIJJJIJIJIJIIIJIJIIJIJJIIIJIIJIIJIJJIIIIJIIII", 76, 17)
BITE_WORK_112 = ("JJIJJJJJJIJJJIIIIJIIJJIJIIJJIIIIJJJIJJIJIIIIIJJ", 112, 17)


def decode_stam_float(buf: bytes) -> float | None:
    """25755 编码浮点（8 字节：u0 在前 4 字节、key 在后 4 字节）：swap16(u0) ^ key 后按 float 解。"""
    if len(buf) < 8:
        return None
    u0, key = struct.unpack_from("<II", buf, 0)
    if not key:
        return None
    sw = (u0 & 0xFF0000FF) | ((u0 & 0xFF00) << 8) | ((u0 >> 8) & 0xFF00)
    return _f32(struct.pack("<I", sw ^ key), 0)


@dataclass
class FishFrame:
    held: bool = False
    set_address: int = 0
    fish_id: str = ""
    state: int | None = None
    depth: float | None = None      # 鱼深(米)
    bait_depth: float | None = None  # 饵落水深度(米，水面到饵)
    distance: float | None = None   # 鱼离竿距离(米)
    speed: float | None = None      # 远近速度(米/秒，正=远去)
    stamina_pct: int | None = None  # 剩余耐力 %
    initial_endurance: float | None = None
    line_out: float | None = None   # 出线米数（钓组 +576；空竿收完线为 0）
    tip: str = ""                   # 状态提示（卡片上给“未识别/读取中”用）
    actor: int = 0                  # Fish 对象地址（不对外输出，供 fight.py 继续读详情）

    def as_dict(self) -> dict:
        return {
            "held": self.held, "set": hex(self.set_address), "fish_id": self.fish_id,
            "state": self.state, "depth": None if self.depth is None else round(self.depth, 2),
            "bait_depth": None if self.bait_depth is None else round(self.bait_depth, 2),
            "distance": None if self.distance is None else round(self.distance, 2),
            "speed": None if self.speed is None else round(self.speed, 2),
            "stamina": self.stamina_pct,
            "line_out": None if self.line_out is None else round(self.line_out, 2),
            "tip": self.tip,
        }


@dataclass
class _Motion:
    fish_id: str
    actor: int
    at: float
    distance: float
    speed: float | None = None


@dataclass
class OwnFish:
    fish_id: str
    actor: int


def _f32(b: bytes, off: int) -> float | None:
    v = struct.unpack_from("<f", b, off)[0]
    return None if (math.isinf(v) or math.isnan(v)) else v


def decode_encoded_float(b: bytes, off: int = 0) -> float:
    """解码 bite 对象里的 8 字节编码浮点（对应 DecodeEncodedFloat）。"""
    u0, u1 = struct.unpack_from("<II", b, off)
    v = ((u0 & 0xFFFF) | ((u0 & 0xFF0000) << 8) | ((u0 & 0xFF000000) >> 8)) & 0xFFFFFFFF
    return struct.unpack("<f", struct.pack("<I", v ^ u1))[0]


def decode_encoded_float_alt(data: bytes, off: int) -> float | None:
    """ReadFishStamina 用的另一种字节重排（与 decode_encoded_float 掩码不同，原样保留）。"""
    num = struct.unpack_from("<i", data, off + 4)[0]
    if num == 0:
        return None
    n2 = struct.unpack_from("<I", data, off)[0]
    v = ((n2 & 0xFFFFFFFF) & 0xFFFF0000) | ((n2 & 0xFF) << 16) | ((n2 >> 16) & 0xFF)
    return _f32(struct.pack("<I", (v ^ (num & 0xFFFFFFFF)) & 0xFFFFFFFF), 0)


def mem_q(mem: ProcessMemory, addr: int) -> int:
    return mem.q(addr)


class FishStateProbe:
    def __init__(self, target, mem: ProcessMemory | None = None, profile: dict | None = None):
        self.target = target
        self.mem = mem or ProcessMemory(target.pid)
        self.profile = profile or load_profile()
        self.image = target.assembly_base
        self._lock = threading.Lock()
        self._motion: dict[int, _Motion] = {}
        self._clock0 = time.perf_counter()
        self.last_error: str = ""
        self._validate_cache: dict[str, dict] = {}
        # 竿号（快捷键槽位）自动识别：
        #   25755 没有可直接读的槽位字段，Fisher+360 的钓组列表只是可变池（顺序会被换位打乱，不能当槽位用）。
        #   做法：程序在后台静默监听数字键 1..9（只在游戏前台时），按下 k 键后手持切到的那根钓组就是 k 号竿；
        #   剩下的没按到过的先按首次出现顺序补到空槽位。用户正常切竿即可，不需要任何手动校准。
        self.slot_map: dict[int, int] = {}      # 钓组地址 -> 槽位号(1..n)
        self._seen_order: dict[int, int] = {}
        self._insp = Inspector(self.mem)
        self._field_ok: dict[tuple[int, str], bool] = {}
        self._bait_chain: dict[int, tuple[tuple[int, ...], int, str]] = {}  # set -> (指针偏移链, env偏移, 饵类名)

    def close(self):
        self.mem.close()

    # ---------- 基础 ----------
    def _p(self, addr: int) -> int:
        return self.mem.q(addr)

    def _klass_name(self, klass: int) -> str:
        """klass 指针 → 类名（类型缓存里存的就是 Klass*）。"""
        if klass == 0:
            return ""
        return self.mem.cstr_utf8(self._p(klass + 16), 128)

    def class_of(self, obj: int) -> str:
        if obj == 0:
            return ""
        klass = self._p(obj)
        return self.mem.cstr_utf8(self._p(klass + 16), 128)

    def expect_type(self, obj: int, name: str):
        got = self.class_of(obj)
        if got != name:
            raise LayoutMismatch(f"期望类型 {name}，实际 {got!r}")

    # ---------- 位置/速度 ----------
    def world_position(self, transform: int) -> list[float] | None:
        if transform == 0:
            return None
        try:
            a = self._p(transform + 16)
            if a == 0:
                return None
            b = self._p(a + 40)
            if b == 0:
                return None
            raw = self.mem.read(b + 144, 12)
            vals = []
            for i in range(3):
                v = _f32(raw, i * 4)
                if v is None or abs(v) >= 100000:
                    raise MemoryError_("坐标布局不匹配")
                vals.append(v)
            if self._p(transform + 16) != a or self._p(a + 40) != b:
                return None
            return vals
        except MemoryError_:
            return None

    def _distance_speed(self, set_addr: int, fish_tf: int, fish_id: str,
                        fisher_pos: list[float] | None) -> tuple[float | None, float | None]:
        pos = self.world_position(fish_tf)
        if pos is None or fisher_pos is None:
            self._motion.pop(set_addr, None)
            return None, None
        dist = math.sqrt(sum((pos[i] - fisher_pos[i]) ** 2 for i in range(3)))
        now = time.perf_counter() - self._clock0
        cur = _Motion(fish_id, fish_tf, now, dist)
        prev = self._motion.get(set_addr)
        if prev and prev.fish_id == fish_id and prev.actor == fish_tf:
            dt = now - prev.at
            if dt < 0.08:
                return dist, prev.speed
            if dt <= 0.8:
                v = (dist - prev.distance) / dt
                if abs(v) <= 50.0:
                    v = v * 0.65 + prev.speed * 0.35 if prev.speed is not None else v
                    cur.speed = 0.0 if abs(v) < 0.025 else v
        self._motion[set_addr] = cur
        return dist, cur.speed

    def _verified_float(self, obj: int, klass: int, spec: tuple[str, int, int]) -> float | None:
        """按（字段名, 偏移, kind）核对过元数据才读 float；核对不过返回 None。"""
        fname, off, kind = spec
        key = (klass, fname)
        ok = self._field_ok.get(key)
        if ok is None:
            ok = False
            try:
                for f in self._insp.fields(klass):
                    if f["Name"] == fname:
                        ok = (f["Offset"] == off and f["Kind"] == kind and not f["Static"])
                        break
            except (MemoryError_, LayoutMismatch, LayoutNotReady):
                return None
            self._field_ok[key] = ok
        if not ok:
            return None
        return _f32(self.mem.read(obj + off, 4), 0)

    def _set_line_out(self, set_addr: int) -> float | None:
        """出线米数（25755）：RodReelRigFishingSet +576 float；读不到或荒谬值退回 +616。"""
        try:
            if self.class_of(set_addr) != SET_CLASS:
                return None
            klass = self._p(set_addr)
            v = self._verified_float(set_addr, klass, SET_LINE_OUT)
            if v is None or not math.isfinite(v) or v < 0 or v > 10000:
                v = self._verified_float(set_addr, klass, SET_LINE_OUT_ALT)
            if v is None or not math.isfinite(v) or v < 0 or v > 10000:
                return None
            return v
        except (MemoryError_, LayoutMismatch, LayoutNotReady):
            return None

    def _verified_val16(self, klass: int, spec: tuple[str, int, int]) -> bool:
        """核对 kind=17 值类型字段元数据（按类+字段名缓存结果）。"""
        fname, off, kind = spec
        key = (klass, fname)
        ok = self._field_ok.get(key)
        if ok is None:
            ok = False
            try:
                for f in self._insp.fields(klass):
                    if f["Name"] == fname:
                        ok = (f["Offset"] == off and f["Kind"] == kind and not f["Static"])
                        break
            except (MemoryError_, LayoutMismatch, LayoutNotReady):
                return False
            self._field_ok[key] = ok
        return ok

    def _bite_stamina(self, bite: int) -> int | None:
        """25755 剩余耐力%：bite+112 已做功 / (bite+76 上限)，pct=round((1-work/cap)*100)。"""
        try:
            if self.class_of(bite) != BITE_STAM_CLASS:
                return None
            klass = self._p(bite)
            if not (self._verified_val16(klass, BITE_CAP_76) and self._verified_val16(klass, BITE_WORK_112)):
                return None
            cap = decode_stam_float(self.mem.read(bite + 76, 8))
            work = decode_stam_float(self.mem.read(bite + 112, 8))
            if cap is None or work is None or self.class_of(bite) != BITE_STAM_CLASS:
                return None
            if not (0 < cap < 1e8 and 0 <= work < 1e8):
                return None
            ratio = 1.0 - work / cap
            if not math.isfinite(ratio):
                return None
            return int(math.floor(max(0.0, min(1.0, ratio)) * 100.0 + 0.5))
        except (MemoryError_, LayoutMismatch, LayoutNotReady):
            return None

    def _env_water_depth(self, env: int, holder: int, env_off: int) -> float | None:
        """读 BodyEnvironment 水深（+33 active=1，+72 float 米），与鱼深同字段同口径。"""
        if not env or self.class_of(env) != "BodyEnvironment":
            return None
        try:
            raw = self.mem.read(env + 32, 48)
            if raw[1] != 1:
                return None
            v = _f32(raw, 72 - 32)
            if v is None or v < -5.0 or v > 10000.0:
                return None
            if self._p(holder + env_off) != env:
                return None
            return round(max(0.0, v), 2)
        except (MemoryError_, LayoutMismatch, LayoutNotReady):
            return None

    def _resolve_bait_chain(self, set_addr: int) -> tuple[tuple[int, ...], int, str] | None:
        """在钓组 set 的引用字段树（≤4层）里按类名定位饵对象及其 BodyEnvironment。

        优先级：LureSimple（路亚饵本体）> Hook（底钓饵穿在钩上）> Feeder。
        偏移不写死，按 set 地址缓存；每拍读取时复核类名防对象池复用错位。
        """
        ins = self._insp
        prio = {"LureSimple": 0, "Hook": 1, "Feeder": 2}
        best: dict[str, tuple[tuple[int, ...], int, str]] = {}
        seen: set[int] = set()

        def walk(o: int, depth: int, chain: tuple[int, ...]):
            if not o or o in seen or depth > 4:
                return
            seen.add(o)
            try:
                c = self.class_of(o)
            except Exception:
                return
            if c in prio:
                try:
                    for fx in ins.fields(mem_q(self.mem, o)):
                        if fx.get("Static") or fx.get("Kind") not in (18, 21, 29):
                            continue
                        off = fx["Offset"]
                        if off < 16 or off > 1020:
                            continue
                        cand = self._p(o + off)
                        if cand and self.class_of(cand) == "BodyEnvironment":
                            item = (chain + (0,), off, c)   # 占位，下面统一存「到饵」链 + env_off
                            best[c] = ((chain), off, c)
                            break
                except Exception:
                    pass
                return
            if not c or c.startswith(("System.", "UnityEngine", "Transform")) or any(
                    k in c for k in ("Material", "Shader", "Animation", "Audio")):
                return
            try:
                flds = ins.fields(mem_q(self.mem, o))
            except Exception:
                return
            for fx in flds:
                if fx.get("Static") or fx.get("Kind") not in (18, 21, 29):
                    continue
                off = fx["Offset"]
                if off < 16 or off > 1016:
                    continue
                q = self._p(o + off)
                if q and 0x10000000000 < q < 0x7fffffffffff:
                    walk(q, depth + 1, chain + (off,))

        walk(set_addr, 0, ())
        for want in ("LureSimple", "Hook", "Feeder"):
            if want in best:
                return best[want]
        return None

    def bait_depth_of(self, set_addr: int) -> float | None:
        if not set_addr:
            return None
        cached = self._bait_chain.get(set_addr)
        if cached is None:
            try:
                cached = self._resolve_bait_chain(set_addr)
            except Exception:
                cached = None
            if cached is None:
                return None
            self._bait_chain[set_addr] = cached
        offsets, env_off, want_cls = cached
        try:
            cur = set_addr
            for off in offsets:
                cur = self._p(cur + off)
                if not cur:
                    self._bait_chain.pop(set_addr, None)
                    return None
            if self.class_of(cur) != want_cls:
                self._bait_chain.pop(set_addr, None)
                return None
            env = self._p(cur + env_off)
            return self._env_water_depth(env, cur, env_off)
        except (MemoryError_, LayoutMismatch, LayoutNotReady):
            return None
        except Exception:
            return None

    def _fish_depth(self, fish: int, env: int) -> float | None:
        """25755: BodyEnvironment 启用标志在 +33，水深 float 在 +72。"""
        if env == 0:
            return None
        try:
            if self.class_of(env) != "BodyEnvironment":
                return None
            raw = self.mem.read(env + 32, 180)
            if raw[1] != 1:
                return None
            f0 = _f32(raw, 40)                      # env+72
            if f0 is None or f0 < 0 or f0 > 10000:
                return None
            if self._p(fish + 72) != env:
                return None
            return f0
        except (MemoryError_, LayoutMismatch):
            return None

    # ---------- 鱼对象注册表 ----------
    def _read_own_fish_actors(self, cache: int, sets: set[int]) -> tuple[dict[int, OwnFish], bool]:
        out: dict[int, OwnFish] = {}
        if not sets:
            return out, False
        ins = Inspector(self.mem)
        root = ins.p(cache + RVA_FISH_REGISTRY)
        if root == 0:
            return out, False
        ins.expect(root, FISH_ACTOR_CLASS)
        holder = ins.p(root + 184)
        if holder == 0:
            return out, False
        dic = ins.p(holder + 152)
        if dic == 0:
            return out, False
        ins.expect(ins.p(dic), "Dictionary`2")
        raw = self.mem.read(dic, 48)
        entries = struct.unpack_from("<q", raw, 24)[0]
        count = struct.unpack_from("<i", raw, 32)[0]
        ver = struct.unpack_from("<i", raw, 44)[0]
        if entries == 0 or count < 0 or count > 4096:
            raise LayoutMismatch("鱼对象注册表数量超出范围")
        ins.expect(ins.p(entries), "Entry[]")
        cap = ins.i(entries + 24)
        if cap < 0 or cap > 16384:
            raise LayoutMismatch("鱼对象注册表容量超出范围")
        fish_klass = ins.p(cache + RVA_FISH_KLASS)
        if fish_klass == 0:
            return out, False
        ins.expect(fish_klass, "Fish")
        for i in range(0, cap, 128):
            n = min(128, cap - i)
            chunk = self.mem.read(entries + 32 + i * 32, n * 32)
            for j in range(n):
                base = j * 32
                if struct.unpack_from("<i", chunk, base)[0] < 0:
                    continue
                actor = struct.unpack_from("<q", chunk, base + 24)[0]
                if actor == 0 or ins.p(actor) != fish_klass:
                    continue
                owner = ins.p(actor + 160)
                if owner not in sets:
                    owner = ins.p(actor + 216)
                if owner in sets:
                    if owner in out:
                        out[owner] = None  # 同一钓组出现两条 → 作废（原版语义）
                    else:
                        out[owner] = OwnFish(chunk[base + 8: base + 24].hex(), actor)
        if (ins.p(root + 184) != holder or ins.p(holder + 152) != dic or ins.p(dic + 24) != entries
                or ins.i(dic + 32) != count or ins.i(dic + 44) != ver):
            raise MemoryError_("鱼对象注册表正在变化")
        return out, True

    def held_set(self) -> int:
        """当前手持钓组地址（Fisher+224），读不到返回 0。"""
        try:
            fisher, st = self.find_fisher()
        except (MemoryError_, LayoutMismatch, LayoutNotReady):
            return 0
        if not fisher:
            return 0
        held = self._p(fisher + 224)
        return held if held > 0x10000 else 0

    def slot_of(self, set_addr: int) -> int | None:
        """钓组地址 → 竿号(1..n)。已通过按键认出的直接用；没认过的按首次出现顺序补齐空槽位。"""
        if not set_addr:
            return None
        if set_addr in self.slot_map:
            return self.slot_map[set_addr]
        taken = set(self.slot_map.values())
        free = [i for i in range(1, 10) if i not in taken]
        unknown = [x for x in self._seen_order if x not in self.slot_map]
        # 按首次出现顺序占空位（临时显示；等按到对应数字键会自动纠正）
        try:
            rank = unknown.index(set_addr)
        except ValueError:
            rank = len(unknown)
        if rank < len(free):
            return free[rank]
        return len(taken) + 1

    @property
    def slot_of_set(self) -> dict[int, int]:
        """{钓组地址: 竿号}（含未按键前按空槽位补齐的临时编号）。"""
        out = {}
        for s in list(self._seen_order):
            v = self.slot_of(s)
            if v:
                out[s] = v
        return out

    def note_slot_key(self, slot: int, set_addr: int | None = None) -> bool:
        """数字键 slot 按下且手持的是 set_addr：钉死「这根钓组 = slot 号竿」。"""
        s_addr = int(set_addr or 0) or self.held_set()
        if not s_addr:
            return False
        # 同一槽位被别的钓组占了（换过竿/重拿），以新观测为准
        for old_s, old_k in list(self.slot_map.items()):
            if old_k == slot and old_s != s_addr:
                del self.slot_map[old_s]
        self.slot_map[s_addr] = int(slot)
        try:
            import time as _t
            from . import paths as _paths
            with open(os.path.join(_paths.USER_DATA, "slot_learn.log"), "a", encoding="utf-8") as f:
                f.write(f"{_t.strftime('%H:%M:%S')} key={slot} set={hex(s_addr)} map=" +
                        ",".join(f"{hex(k)}->{v}" for k, v in self.slot_map.items()) + "\n")
        except Exception:
            pass
        return True

    def _order_frames(self, frames: list[FishFrame]) -> list[FishFrame]:
        for fr in frames:
            self._seen_order.setdefault(fr.set_address, len(self._seen_order))
        return sorted(frames, key=lambda fr: (self.slot_of(fr.set_address) or 999,
                                              self._seen_order.get(fr.set_address, 999)))

    # ---------- 主采样 ----------
    def sample(self) -> tuple[list[FishFrame], str]:
        """读一次所有钓组的鱼状态。返回 (帧列表, 状态词)。

        状态词：ready / no-game-scene / no-fisher / no-sets / registry-not-ready / layout-mismatch:…
        """
        with self._lock:
            try:
                return self._sample_locked()
            except (MemoryError_, LayoutNotReady) as e:
                self.last_error = str(e)
                return [], f"reading: {e}"
            except LayoutMismatch as e:
                self.last_error = str(e)
                return [], f"layout-mismatch: {e}"

    def find_fisher(self) -> tuple[int, str]:
        """只定位当前 Fisher 角色对象（供手持竿诊断用），不涉及鱼注册表。"""
        cache = self._p(self.image + TYPE_CACHE_RVA)
        if cache == 0:
            return 0, "类型缓存未就绪"
        gc_klass = self._p(cache + RVA_GC_CLASS_CACHE)
        if self._klass_name(gc_klass) != "GameController":
            raise LayoutMismatch(f"类型缓存失配（GameController 位置上是 {self._klass_name(gc_klass)!r}）")
        static = self._p(gc_klass + 184)
        gc = self._p(static) if static else 0
        if gc == 0:
            return 0, "游戏还没进图"
        loader = self._p(gc + 40)
        scene = self._p(loader + 112) if loader else 0
        if scene == 0 or self.class_of(scene) != "FishingSceneController":
            return 0, "不在钓鱼场景"
        fisher = self._p(scene + 72)
        if fisher == 0 or self.class_of(fisher) != "Fisher":
            return 0, "钓鱼场景未就绪"
        return fisher, "ready"

    def _sample_locked(self) -> tuple[list[FishFrame], str]:
        image = self.image
        cache = self._p(image + TYPE_CACHE_RVA)
        if cache == 0:
            return [], "version-mismatch: 类型缓存未就绪（客户端可能已更新，与适配版本不一致）"
        gc_klass = self._p(cache + RVA_GC_CLASS_CACHE)
        if self._klass_name(gc_klass) != "GameController":
            raise LayoutMismatch(f"类型缓存失配（GameController 位置上是 {self._klass_name(gc_klass)!r}）")
        static = self._p(gc_klass + 184)
        gc = self._p(static) if static else 0
        if gc == 0:
            self._motion.clear()
            return [], "waiting-game: 游戏还没进图"
        loader = self._p(gc + 40)
        scene = self._p(loader + 112) if loader else 0
        if scene == 0 or self.class_of(scene) != "FishingSceneController":
            self._motion.clear()
            return [], "waiting-scene: 不在钓鱼场景"
        fisher = self._p(scene + 72)
        if fisher == 0 or self.class_of(fisher) != "Fisher":
            return [], "waiting-fisher: 钓鱼场景未就绪"
        held_set = self._p(fisher + 224)
        sets_list = self._p(fisher + 360)
        if sets_list == 0 or self.class_of(sets_list) != "List`1":
            return [], "waiting-sets: 钓组列表未就绪"
        n = self._i32(sets_list + 24)
        if n < 0 or n > 32:
            return [], "waiting-sets: 钓组数量异常"
        sets_order: list[int] = []
        if held_set:
            sets_order.append(held_set)
        if n > 0:
            items = self._p(sets_list + 16)
            if items == 0:
                return [], "waiting-sets: 钓组列表数据为空"
            raw = self.mem.read(items + 32, 8 * n)
            for k in range(n):
                a = struct.unpack_from("<q", raw, k * 8)[0]
                if a and a not in sets_order:
                    sets_order.append(a)
        sets: set[int] = set(sets_order)
        if sets:
            self.slot_map = {k: v for k, v in self.slot_map.items() if k in sets}
            self._seen_order = {k: v for k, v in self._seen_order.items() if k in sets}
        actors, ready = self._read_own_fish_actors(cache, sets)
        if not ready:
            return [], "registry-not-ready: 鱼对象注册表未就绪"
        fisher_pos = self.world_position(self._p(fisher + 72))
        frames: list[FishFrame] = []
        for set_addr in sets_order:
            line_out = self._set_line_out(set_addr)
            own = actors.get(set_addr)
            if own is None:
                # 空竿也要出帧（卡片固定按竿号显示「等待上钩」，收鱼后卡片不消失、不挪位）
                frames.append(FishFrame(held=(set_addr == held_set), set_address=set_addr,
                                        state=None, actor=0, tip="idle", line_out=line_out))
                continue
            actor = own.actor
            try:
                if self.class_of(actor) != "Fish":
                    continue
                state = self._i32(actor + 236)
                frame = FishFrame(held=(set_addr == held_set), set_address=set_addr, fish_id=own.fish_id,
                                  state=state, actor=actor, line_out=line_out)
                frames.append(frame)
                if state != 2:          # 2 = 搏鱼中；其它状态只给“有鱼/状态”，不读细节
                    continue
                bite = self._p(actor + 64)
                if bite == 0:
                    continue
                info = self._p(bite + 56)
                if info == 0:
                    continue
                gid = self.mem.read(info + 56, 16).hex()
                if gid != own.fish_id:
                    frame.tip = "GUID 对不上"
                    continue
                frame.depth = self._fish_depth(actor, self._p(actor + 72))
                rigid = self._p(actor + 48)
                if rigid:
                    frame.distance, frame.speed = self._distance_speed(set_addr, rigid, gid, fisher_pos)
                # 耐力%（25755）：bite+112 work / bite+76 cap（游戏 .u6mod 耐力公式函数同款解码与公式）
                frame.stamina_pct = self._bite_stamina(bite)
                frame.initial_endurance = None
                if self._p(actor + 64) != bite or self._p(bite + 56) != info or self._i32(actor + 236) != 2:
                    frames.pop()
            except (MemoryError_, LayoutMismatch):
                continue
        active_sets = set(sets_order)
        for k in list(self._bait_chain.keys()):
            if k not in active_sets:
                self._bait_chain.pop(k, None)
        for fr in frames:
            fr.bait_depth = self.bait_depth_of(fr.set_address)
        return self._order_frames(frames), "ready"

    def _i32(self, addr: int) -> int:
        return self.mem.i32(addr)
