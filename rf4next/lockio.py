# -*- coding: utf-8 -*-
"""点锁（T4）感知层：只读 4.0.25755 手持带轮钓组的「当前档位 / 当前受力 / 线组最大拉力」。

读取链（与旧版 25725 LockReader 同思路，偏移按 25755 重找；每一步都校验类型/字段）：
    GameController → … → Fisher+224 = 手持钓组（必须 RodReelRigFishingSet，手竿无轮不可用）
    钓组+712  → Reel
    Reel+104  → ReelData（类 JIJJIIIJIIJIII…）
    ReelData+216 (int32) = 0 起始档位 step_raw（0..29）；真实显示档位 DisplayStep = step_raw + 1（1..30，30 = 锁死）
    ReelData+232 (float)= 摩擦目标力 N（30 档锁死为 float.MaxValue，1..29 档为有限非负值且随档位线性变化）
    钓组+536  → 拉力对象（类 IJJIIJIII…），+28 float = 实时受力（牛顿）→ /9.81 = kgf
    钓组+600  → 分母 den（牛顿，随当前最弱部件承载变化；旧版在 set+488）→ /9.81 = kgf
    读数一致性：同拍连读两遍 step_raw / force / den，不一致或「档位-力值」不自洽视为过渡帧
    （transient=True，作废本拍，由上层冻结超时跳过，不当作永久故障停手）。

每个字段在首次读取时用 IL2CPP 字段表核对（字段名+偏移+kind），对不上就返回 valid=False，
绝不带病读数（点锁会真发滚轮，读错档位比读不到更危险）。

对外：
    LockSample(valid, error, at, set_addr, reel_addr, gear, load_kgf, line_max_kgf, fighting, fish_id)
    LockReader(probe).read(frames=None) -> LockSample
"""
from __future__ import annotations

import ctypes
import math
import time
from dataclasses import dataclass

_u32 = ctypes.windll.user32
VK_LBUTTON, VK_RBUTTON = 0x01, 0x02


def user_mouse_buttons() -> tuple[bool, bool]:
    """玩家物理左键/右键是否按着（只读 GetAsyncKeyState，不发输入）。"""
    return bool(_u32.GetAsyncKeyState(VK_LBUTTON) & 0x8000), bool(_u32.GetAsyncKeyState(VK_RBUTTON) & 0x8000)

from .layout import Inspector, LayoutMismatch
from .mem import MemoryError_

# ---- 4.0.25755 偏置（按 25755 字段表重找，见模块说明） ----
SET_REEL = 712              # RodReelRigFishingSet → Reel
REEL_DATA = 104             # Reel → ReelData
DATA_STEP = 216             # ReelData int32：0 起始 step_raw(0..29)，显示档位 = step_raw + 1(1..30)
DATA_FORCE = 232            # ReelData float：摩擦目标力 N（30 档锁死 = float.MaxValue）
SET_LOAD = 536              # FishingSet → 拉力对象（与 fight.py 同一对象）
OBJ_LOAD_N = 28             # 拉力对象 +28 float 牛顿
SET_LINE_MAX = 600          # 钓组 → 分母 den float（牛顿，随最弱环节承载变化；与 gear.OFF_SET_DENOM 同源）
GRAVITY = 9.81

# ---- 类型 / 字段指纹 ----
SET_CLASS = "RodReelRigFishingSet"
REEL_CLASS = "Reel"
REEL_DATA_CLASS = "JIJJIIIJIIJIIIJIJIJJJIJJJJIJIJIIIIJIIJJIJIJJJII"
LOAD_CLASS = "IJJIIJIIIJJJIIIJJJIJIJJJIIIJIJIIIIJIIJIIJIIIJIJ"

F_REEL_DATA = ("<JJIJIJIIIIJJIJIJJIIIJJJJJIIIIJIJIJIJJIJIIIIJJJI>k__BackingField", 104, 18)
F_DATA_STEP = ("<IIJJIJJJIJIIJIIJIIJJJIJIJJIIJJJJJJIJJIIIIIIIIII>k__BackingField", 216, 8)
F_DATA_FORCE = ("<IIJJIJIIJJIJJJJIJJJJIIJIJIJJJIJJJIIIJIIIIJIIJJJ>k__BackingField", 232, 12)
F_SET_LOAD = ("JJJIJJJIJIIIIJIIIJIIIIJJIIIIJIJIIIJJIJJIIJIJJII", 536, 18)
F_LOAD_N = ("JJJJJIJJJJJIJJIJIIJIIIJIJIJJJJIIJIJJJJJJJIJJJIJ", 28, 12)
F_SET_LINE_MAX = ("JJJJIJJJIJJIJJIJJIJIIIJIIIIJJIJJJJIJJJIJIIIJJJI", 600, 12)

STEP_MIN, STEP_MAX = 1, 30          # DisplayStep：1..29 泄力档（29 = 最大非锁死摩擦），30 = 锁死（∞）
RAW_MIN, RAW_MAX = 0, 29            # ReelData+216 的原始 0 起始值
FLT_MAX_FLOOR = 1e30                # float.MaxValue 量级下限（正常力值几百~几千 N）
RD_GRAVITY = 9.80665                # 轮子力值内嵌的重力系数（实测 100kgf 轮满档线性 980.665 N）

# 轮子额定线性满档摩擦兜底链（用于刚开机就在 30 锁死档、还没缓存单档力的情况；均与 gear.py 同源）
OFF_RD_RLP = 80
F_RD_RLP = ("IIIIJJIIJJIIJIJIJIIJJIIJJIIJIJJJJJJIJIIIJJIJJJJ", OFF_RD_RLP, 18)
REEL_PAYLOAD_CLASS = "IJJJJIJIIJJJJJIIJJJJJIIJJJIIIIJIJIJIIJJJJIIIIJJ"
F_RLP_BRAKE_COMP = ("JIIIJIJIIJJIIJJJJIJIJIIIIJJJIJIIIJJIIIJIJIIIIII", 192, 18)
F_BRAKE_MAX_KGF = ("IJIIJJIIIIJJIIJIJIIJJJJIIJIIIIJIJIJIIJJJJJJIJJJ", 128, 12)
OFF_BRAKE_MAX_KGF = 128


@dataclass
class LockSample:
    valid: bool = False
    error: str = ""
    at: float = 0.0
    set_addr: int = 0
    reel_addr: int = 0
    gear: int | None = None          # DisplayStep 1..30（29 = 最大非锁死摩擦，30 = 锁死）
    load_kgf: float | None = None    # 实时受力 kgf
    line_max_kgf: float | None = None
    force_raw: float | None = None   # ReelData+232 原值（N，30 档为 float.MaxValue）
    fighting: bool = False
    fish_id: str = ""
    lmb_down: bool = False
    rmb_down: bool = False
    transient: bool = False          # True = 过渡/并发脏帧：作废本拍但不触发永久停手
    step_raw: int | None = None      # 0..29 原始档位（诊断用）
    unit_force: float | None = None  # 单档摩擦目标力 N/档（1~29 档实测恒定，用于自动推安全档 S）
    den_n: float | None = None       # 分母 den 原值（牛顿，set+600）

    @property
    def binding(self) -> str:
        return f"set:{self.set_addr:X}:reel:{self.reel_addr:X}"

    def as_dict(self) -> dict:
        return {
            "valid": self.valid, "error": self.error, "gear": self.gear,
            "step_raw": self.step_raw, "transient": self.transient,
            "unit_force": self.unit_force,
            "load_kgf": None if self.load_kgf is None else round(self.load_kgf, 3),
            "line_max_kgf": None if self.line_max_kgf is None else round(self.line_max_kgf, 3),
            "force_raw": None if self.force_raw is None else round(self.force_raw, 3),
            "fighting": self.fighting, "fish_id": self.fish_id,
            "lmb": self.lmb_down, "rmb": self.rmb_down,
        }


class LockReader:
    """一帧一帧只读点锁状态。任何异常/校验失败都落到 LockSample(valid=False)。"""

    def __init__(self, probe):
        self.probe = probe
        self.mem = probe.mem
        self._ins = Inspector(self.mem)
        self._fields_cache: dict[int, dict] = {}
        self._checked: set[str] = set()
        self._unit_by_reel: dict[int, float] = {}   # reel 地址 -> 单档摩擦牛数（同轮子跨档位恒定）

    # ---------- 元数据校验 ----------
    def _field_map(self, klass: int) -> dict:
        fm = self._fields_cache.get(klass)
        if fm is None:
            fm = {}
            try:
                for f in self._ins.fields(klass):
                    if not f.get("Static"):
                        fm[f["Name"]] = (f["Offset"], f["Kind"])
            except Exception:
                fm = {}
            self._fields_cache[klass] = fm
        return fm

    def _check(self, klass: int, spec: tuple[str, int, int]):
        fname, off, kind = spec
        key = f"{klass:X}:{fname}"
        if key in self._checked:
            return
        got = self._field_map(klass).get(fname)
        if got != (off, kind):
            raise LayoutMismatch(f"字段布局未通过：{fname[:16]}…（期望 +{off}/k{kind}，实际 {got}）")
        self._checked.add(key)

    def _read_unit_force(self, reel: int, data: int, dk: int, step: int, fr1: float, probe) -> float | None:
        """单档摩擦牛数 F_unit：非锁档用 force/step 并缓存；30 锁死档用缓存或轮子额定满档力兜底。"""
        if not hasattr(self, "_unit_by_reel"):
            self._unit_by_reel = {}
        if step < STEP_MAX and fr1 > 0.0:
            u = fr1 / float(step)
            if 0.01 < u < 1e6:
                self._unit_by_reel[reel] = u
                return u
        cached = self._unit_by_reel.get(reel)
        if cached:
            return cached
        # 冷启动直接处于 30 锁死档：从轮子额定满档线性摩擦（kgf）推算
        try:
            self._check(dk, F_RD_RLP)
            rlp = self.mem.q(data + OFF_RD_RLP)
            if rlp and probe.class_of(rlp) == REEL_PAYLOAD_CLASS:
                kp = self.mem.q(rlp)
                self._check(kp, F_RLP_BRAKE_COMP)
                comp = self.mem.q(rlp + F_RLP_BRAKE_COMP[1])
                if comp:
                    self._check(self.mem.q(comp), F_BRAKE_MAX_KGF)
                    max_kgf = self._f32(comp + OFF_BRAKE_MAX_KGF)
                    if math.isfinite(max_kgf) and 0.0 < max_kgf < 10000.0:
                        u = max_kgf * RD_GRAVITY / 30.0
                        self._unit_by_reel[reel] = u
                        return u
        except (MemoryError_, LayoutMismatch):
            pass
        return None

    # ---------- 读 ----------
    def _f32(self, addr: int) -> float:
        return self.mem.f32(addr)

    def read(self, frames=None) -> LockSample:
        s = LockSample(at=time.perf_counter())
        try:
            return self._read(s, frames)
        except (MemoryError_, LayoutMismatch) as e:
            s.valid = False
            s.transient = False
            s.error = str(e)
            s.gear = None
            s.load_kgf = None
            s.line_max_kgf = None
            return s
        except Exception as e:  # 任何意外都不要把半截数据当 valid
            s.valid = False
            s.transient = False
            s.error = f"读数异常：{e}"
            s.gear = None
            s.load_kgf = None
            s.line_max_kgf = None
            return s

    def _read(self, s: LockSample, frames) -> LockSample:
        probe, mem, ins = self.probe, self.mem, self._ins
        fisher, st = probe.find_fisher()
        if not fisher:
            s.error = st or "找不到角色对象"
            return s
        held = mem.q(fisher + 224)
        if not held or probe.class_of(held) != SET_CLASS:
            nm = probe.class_of(held) if held else "空"
            s.error = f"手持不是带轮钓组（{nm}）"
            return s
        s.set_addr = held
        reel = mem.q(held + SET_REEL)
        if not reel:
            s.error = "钓组上没有轮子对象"
            return s
        if probe.class_of(reel) != REEL_CLASS:
            s.error = f"轮子类型不符（{probe.class_of(reel)}）"
            return s
        s.reel_addr = reel
        rk = mem.q(reel)
        self._check(rk, F_REEL_DATA)
        data = mem.q(reel + REEL_DATA)
        if not data:
            s.error = "轮子数据对象为空"
            return s
        if probe.class_of(data) != REEL_DATA_CLASS:
            s.error = f"轮子数据类型不符（{probe.class_of(data)}）"
            return s
        dk = mem.q(data)
        self._check(dk, F_DATA_STEP)
        self._check(dk, F_DATA_FORCE)

        # 先读受力对象并校验字段布局（布局不符属真故障，非 transient）
        sk = mem.q(held)
        self._check(sk, F_SET_LOAD)
        self._check(sk, F_SET_LINE_MAX)
        fobj = mem.q(held + SET_LOAD)
        if fobj:
            if probe.class_of(fobj) != LOAD_CLASS:
                raise LayoutMismatch(f"拉力对象类型不符（{probe.class_of(fobj)}）")
            self._check(mem.q(fobj), F_LOAD_N)

        # 同一拍连读两遍，游戏写一半导致前后不一致时作废本拍（SourceRace）
        sr1 = mem.i32(data + DATA_STEP)
        fr1 = self._f32(data + DATA_FORCE)
        lm1 = self._f32(held + SET_LINE_MAX)
        sr2 = mem.i32(data + DATA_STEP)
        fr2 = self._f32(data + DATA_FORCE)
        lm2 = self._f32(held + SET_LINE_MAX)
        if (sr1 != sr2 or fr1 != fr2 or lm1 != lm2
                or mem.q(held + SET_REEL) != reel or mem.q(reel + REEL_DATA) != data):
            s.error = "读数并发变化（下一拍重读）"
            s.transient = True
            return s

        if not (RAW_MIN <= sr1 <= RAW_MAX):
            s.error = f"档位越界（step_raw={sr1}）"
            s.transient = True
            return s
        step = int(sr1) + 1          # DisplayStep 1..30
        if not math.isfinite(fr1):
            s.error = "摩擦力值非有限数"
            s.transient = True
            return s
        coherent = (fr1 >= FLT_MAX_FLOOR) if step == STEP_MAX else (0.0 <= fr1 < FLT_MAX_FLOOR)
        if not coherent:
            s.error = f"档位/摩擦力过渡未同步（step={step} force={fr1:.1f}）"
            s.transient = True
            return s
        if not (math.isfinite(lm1) and 0.0 < lm1 < 1e7):
            s.error = f"分母读数异常（{lm1}）"
            s.transient = True
            return s

        s.step_raw = int(sr1)
        s.gear = step
        s.force_raw = float(fr1)
        s.line_max_kgf = lm1 / GRAVITY
        s.den_n = float(lm1)
        s.unit_force = self._read_unit_force(reel, data, dk, step, fr1, probe)

        # 实时受力：set+536 拉力对象 +28 牛顿
        if fobj:
            n = self._f32(fobj + OBJ_LOAD_N)
            if math.isfinite(n) and 0.0 <= n <= 1e6:
                s.load_kgf = n / GRAVITY
        if s.load_kgf is None:
            s.error = "实时受力读数异常"
            s.transient = True
            return s

        # 搏斗状态（由外部主采样帧给出；没有就当作没鱼）
        if frames:
            for f in frames:
                try:
                    if f.set_address == held:
                        s.fighting = (f.state == 2 and bool(f.actor))
                        s.fish_id = f.fish_id or ""
                        break
                except Exception:
                    continue
        s.lmb_down, s.rmb_down = user_mouse_buttons()
        s.valid = True
        return s
