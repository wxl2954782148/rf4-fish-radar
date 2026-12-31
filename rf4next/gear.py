# -*- coding: utf-8 -*-
"""手持钓组承载 / 拉力诊断（移植自石头鱼显 diag_equipment.py，只读不写）。

用途：读当前手持竿这一整套装备 —— 鱼竿 / 轮子 / 主线 / 鱼钩 / 前导线 —— 各自承载（kgf，已扣磨损），
取最弱环节 → 有效上限 → 允许锁到几档。原版入口叫「诊断手持竿摩擦拉力」。

读取链按 4.0.25755 重新对齐（2026-12-30 实机探明，全部只读 + 类名/字段名指纹校验）：

    Fisher+224 → 手持钓组 RodReelRigFishingSet
      +48  Rod("Rod") → +48 模型 A → +80 竿 payload（承载 +208 / 耐久 +60 / meta +32）
      +712 Reel("Reel") → +104 轮子数据块 R → +80 轮子 payload（承载 +152 / 耐久 +60 / meta +32）
      A+232 主线包装对象 → +80 主线 payload（承载 +136 / 耐久 +60 / meta +32）
      +56  Rig(Rig*) → +112 钓组物品组 B
            B+128 → 本钓组完整槽位 List`1（轮/主线/铅芯线/前导线/钩/铅坠/饵…）：
              包装 +200 → payload，+144 → 槽位名(String)
              主线 payload：载荷 +136；铅芯线 payload：载荷 +128（key 含 leadcore / 专用类）；
              前导线 payload：载荷 +152（key shock_* 为减震引线）；鱼钩 payload：载荷 +128
            B+184 / B+224 等直挂包装字段作补充兜底（按 payload 指针去重；铅坠/饵/报警器不计入拉力）
      +208 受力对象 FORCE_INPUT：+16 load(N) / +24 rod_in(N) / +29 half_line(byte)
      +600 分母 den（float，25755 新位置；25725 在 +488）
    payload+32 元数据 meta：+24 品牌 / +32 型号 key / +48 名称（均为 String）
    重力：类型缓存槽 1126（类 JIJIIIIIII…）静态区 +20 = 9.81（25725 在槽 20400）

注意：25755 的字段名全部被混淆，字段指纹 = 类名 + 偏移 + kind + 字段名哈希串（见常量表）。
25725 的旧偏移（Fisher+208 / set+488 / 19 类旧名）在这里一律不再使用。
计算部分与读取分开（analyze / report_lines 是纯函数，可单测）。
"""
from __future__ import annotations

import json
import math
import os
import struct

from .mem import MemoryError_
from .probe import TYPE_CACHE_RVA

# ---------- 25755 链偏移 ----------
OFF_FISHER_SET = 224             # Fisher+224 手持钓组（25725 是 232）
OFF_SET_ROD = 48                 # RodRigFishingSet +48 → Rod
OFF_SET_RIG = 56                 # +56 → Rig*
OFF_SET_REEL = 712               # +712 → Reel
OFF_SET_FORCE_INPUT = 208        # +208 → 受力对象
OFF_SET_DENOM = 600              # +600 分母（float）

OFF_ROD_MODEL = 48               # Rod+48 → 模型 A
OFF_ROD_PAYLOAD = 80             # A+80 → 竿 payload
OFF_LINE_WRAP = 232              # A+232 → 主线包装对象
OFF_REEL_DATA = 104              # Reel+104 → 轮子数据块 R
OFF_REEL_PAYLOAD = 80            # R+80 → 轮子 payload
OFF_WRAP_PAYLOAD = 80            # 主线包装对象+80 → payload
OFF_RIG_ITEMS = 112              # Rig+112 → 钓组物品组 B
OFF_B_ITEM_LIST = 128            # B+128 → 本钓组全部槽位物品的 List`1（轮/主线/铅芯线/引线/钩/铅坠/饵…）
OFF_HOOK_WRAP = 184              # B+184 → 鱼钩包装对象（补充兜底）
OFF_LEADER_WRAP = 224            # B+224 → 前导线包装对象（补充兜底）
OFF_STORAGE_PAYLOAD = 200        # 槽位包装对象+200 → payload（部分容器在 +80）
OFF_STORAGE_NAME = 144           # 包装对象+144 → 槽位名（String，部分为空）

OFF_PAYLOAD_META = 32            # 所有 payload：+32 → meta
OFF_META_BRAND = 24              # meta+24 品牌（String）
OFF_META_KEY = 32                # meta+32 型号 key（String）
OFF_META_NAME = 48               # meta+48 名称（String）
OFF_LOAD_DURABILITY = 60         # 所有 payload：+60 耐久（1.0 全新）

OFF_ROD_LOAD = 208
OFF_REEL_LOAD = 152
OFF_LINE_LOAD = 136
OFF_HOOK_LOAD = 128
OFF_LEADER_LOAD = 152

# 受力对象字段
OFF_FORCE_LOAD = 16
OFF_FORCE_ROD_INPUT = 24
OFF_FORCE_HALF_LINE = 29

# ---------- 25755 重力 ----------
GRAVITY_CLASS_IDX = 1126         # 25725 的 20400 在 25755 是 ParentConstraint，不能用
GRAVITY_CLASS_NAME = "JIJIIIIIIIJJJJJIIJIJIIIIJJIJIIJJJJJJJIJJIIIIIJJ"
OFF_STATIC_FIELDS = 184
OFF_GRAVITY_VALUE = 20

# ---------- 25755 类名 ----------
ROD_MODEL_TYPE = "IJIJIIJIJJIJJIJIJJIIIIJIJIIIIIIJJIJJJIIJIIIJIJI"
ROD_PAYLOAD_TYPE = "JJJIIIJIJIIJJJIIJIIIIJJIJJIIJJIJJIIIIIJIIJJJJII"
REEL_DATA_TYPE = "JIJJIIIJIIJIIIJIJIJJJIJJJJIJIJIIIIJIIJJIJIJJJII"
REEL_PAYLOAD_TYPE = "IJJJJIJIIJJJJJIIJJJJJIIJJJIIIIJIJIJIIJJJJIIIIJJ"
LINE_WRAP_TYPE = "JIIJJIJJJIIIJJIIJIIIJIJJJIJJJJIJIIJJJIJIJJIJJIJ"
LINE_PAYLOAD_TYPE = "JIJJJIJIJIIIJIJIJIJIIJJIIIJJIJIJJJJIJIIIJIJJIIJ"
RIG_ITEMS_TYPE = "IJIJJIJJIIJJJJJJIJIJIJJJIJIIIJJIIIIJIIJJJIJJJII"
HOOK_WRAP_TYPE = "JIJJJJJIJJIJIJIIJJJJIIIIIIIIIIIJIIIIIJJJIIIIJIJ"
HOOK_PAYLOAD_TYPE = "JIIIJIIIIIIIJIJIJJJIIJIJIJIJIIIJJIIJIIIIIIIJJJI"
LEADER_WRAP_TYPE = "JJIJJJIJIIJIIJIJIJIJIIJIIIJIJJIIJJIIIIJJJIIJIIJ"
LEADER_PAYLOAD_TYPE = "IJJIJJJIJJJIJIJJJIJJIJJIIJJIIIIJJIJIIIIJIJIIJJI"
LEADCORE_PAYLOAD_TYPE = "JIJIJIIIIIIJJIJIJIJJJIIJIJIJJJJIJJIIJJJIJIJJJJJ"   # 铅芯线 payload（如 sm_leadcore_*）
OFF_LEADCORE_LOAD = 128          # 铅芯线承载 +128（与钩的承载偏移相同，靠类名/key 区分）
FORCE_INPUT_TYPE = "JIJIIJIJIIIIIIJJIJJJJIJIJIIIIIJJIIIJIIJIIIIJIJJ"

# ---------- 25755 字段指纹 (字段名, 偏移, kind)，均从类型缓存实测核对 ----------
F_NAME_LOAD = "IJJJJIJIJJJJJIIJJIIJJJJJJJIIJJIJIJJIIIIJIIJIIJI"
F_NAME_DUR = "IJIIJJIIIIJIIIIIJJJIIJJIJJIIIJIJJJIJIJIIJIJIIIJ"
F_NAME_META = "IJJIJIIJJIIIJIIJJIJJIIIIJIJJJIIIJJIIJIJJIIJJJII"

F_FISHER_SET = ("JJJIJJJIJJJJJJJIJJJIIIJIIIIJJJJIIJIIIJJJIIIIIIJ", 224, 18)
F_SET_ROD = ("JIJIJJJIIIJJJJIIIJIIJJJJJJJJJJJJJJIIJIJIJIIJIIJ", 48, 18)
F_SET_RIG = ("IJIJJIJIIJIIIIJJIIJIIIIIIIIIJJIJIJJIIIJJIIJJIII", 56, 18)
F_SET_REEL = ("JJJJJIIJIIIJJIIJIIIIJJJJJJIJIJIJJJJIJJIIJIJIJJI", 712, 18)
F_SET_FORCE = ("JJJJIJJIJIIIIIIIJJIJJIJJIJJIIIJJJIJIJIIJJIIJIII", 208, 18)
F_SET_DEN = ("JJJJIJJJIJJIJJIJJIJIIIJIIIIJJIJJJJIJJJIJIIIJJJI", 600, 12)
F_ROD_MODEL = ("IIIJJJIIJJIJJJIIIJJIJJJIJJJIJIJIIIIIIJIJIJJIIIJ", 48, 18)
F_A_ROD_PAYLOAD = ("IIIIJJIIJJIIJIJIJIIJJIIJJIIJIJJJJJJIJIIIJJIJJJJ", 80, 18)
F_A_LINE_WRAP = ("IJIJIIIJJIJJIJJIJIJIIIIJIIIJJJJIIJIIJIJJIJIJJIJ", 232, 18)
F_REEL_R = ("<JJIJIJIIIIJJIJIJJIIIJJJJJIIIIJIJIJIJJIJIIIIJJJI>k__BackingField", 104, 18)
F_R_REEL_PAYLOAD = ("IIIIJJIIJJIIJIJIJIIJJIIJJIIJIJJJJJJIJIIIJJIJJJJ", 80, 18)
F_LINEWRAP_PAYLOAD = ("IIIIJJIIJJIIJIJIJIIJJIIJJIIJIJJJJJJIJIIIJJIJJJJ", 80, 18)
F_RIG_B = ("IIIJJJIIJJIJJJIIIJJIJJJIJJJIJIJIIIIIIJIJIJJIIIJ", 112, 18)
F_B_HOOK = ("IIIJIIJJJIJJJJJIIJJIJIIIJJIIIJIJIJJJIJIIJJJJIII", 184, 18)
F_B_LEADER = ("IIIIIIIJJIIJJIIJIIIJJJIIJJJIIJJJJIJJIIIIIIIJIJI", 224, 18)
F_B_ITEM_LIST = ("IIJJJIIJJJJJIIIJJJJJJJIJIJJJJJIJIJIIIIJJIIJIIJI", 128, 21)
F_WRAP_PAYLOAD = ("IJIIIJJIJJJIJJIIJIJJJIIIJIJJJJJJJJJIIIJIJIIJJII", 200, 18)
F_WRAP_NAME = ("IIIJIIJIJJJIIIIJIJJJJJIJIIIJIIJIJJJJIIIJJIJJIJJ", 144, 14)
F_FI_LOAD = ("JIJJJIJJJJJIJJJJJIIIIJIIJIIJIJIJJJIIJJJJIJJJJJJ", 16, 12)
F_FI_ROD_IN = ("JJJIIJIIJJJIJJJIJIJIIIJJIIIIIIJIIIIJJJIIIIJIJJI", 24, 12)
F_FI_HALF = ("JIJIJIJJIJIIIJJJJJJIIIJJJIIJJIJIIJIJIIIJIIIJJII", 29, 2)
F_PAYLOAD_DUR = (F_NAME_DUR, OFF_LOAD_DURABILITY, 12)
F_PAYLOAD_META = (F_NAME_META, OFF_PAYLOAD_META, 18)

# ---------- 摩擦当量 ff 读取（25755 实机核对） ----------
# ReelData = reel+104（OFF_REEL_DATA）。注意这里的档位是 0 起始 step_raw（0..29），
# 显示档位 display_step = step_raw + 1（1..30）；30 档锁死时 force 为 float.MaxValue，
# 1..29 档 force 与 display_step 严格成正比（本例每档 32.68885 N，满档线性值 = 100 kgf×g）。
OFF_RD_STEP_RAW = 216
OFF_RD_FORCE = 232
F_RD_STEP_RAW = ("<IIJJIJJJIJIIJIIJIIJJJIJIJJIIJJJJJJIJJIIIIIIIIII>k__BackingField", OFF_RD_STEP_RAW, 8)
F_RD_FORCE = ("<IIJJIJIIJJIJJJJIJJJJIIJIJIJJJIJJJIIIJIIIIJIIJJJ>k__BackingField", OFF_RD_FORCE, 12)
# 冷启动已在 30 档（锁死，无历史缓存）时的兜底：轮子额定线性满档摩擦（kgf）
OFF_RLP_BRAKE_COMP = 192
OFF_BRAKE_MAX_KGF = 128
F_RLP_BRAKE_COMP = ("JIIIJIJIIJJIIJJJJIJIJIIIIJJJIJIIIJJIIIJIJIIIIII", OFF_RLP_BRAKE_COMP, 18)
F_BRAKE_MAX_KGF = ("IJIIJJIIIIJJIIJIJIIJJJJIIJIIIIJIJIJIIJJJJJJIJJJ", OFF_BRAKE_MAX_KGF, 12)
FLOAT_MAX = 3.4028234663852886e38
FF_CACHE_DEN_TOL = 0.03          # 缓存的 den 与当前 den 偏差 ≤3% 才复用（防止换线后分母已变）

MAX_SLIP_STEP = 29
DEFAULT_UNLOAD_RATIO = 0.92
WEAR_LO, WEAR_HI = 0.0001, 1.0

from . import paths

DATA_DIR = paths.RF_DATA
_catalog_cache: dict | None = None


def _catalog() -> dict:
    global _catalog_cache
    if _catalog_cache is None:
        out = {}
        try:
            with open(os.path.join(DATA_DIR, "gear_catalog.json"), "r", encoding="utf-8") as f:
                for it in (json.load(f) or {}).get("Items") or []:
                    if it.get("Id"):
                        out[str(it["Id"])] = it
        except (OSError, ValueError):
            pass
        _catalog_cache = out
    return _catalog_cache


def gear_display(key: str, brand: str = "") -> str:
    """装备 key（+ 品牌）→ 展示名；目录里没有就退回 key，不编造名字。"""
    if not key:
        return ""
    it = _catalog().get(key)
    name = (it or {}).get("Name") or ""
    if not name:
        return key
    if brand and brand.lower() not in name.lower():
        disp = "WTA" if brand.lower() == "wta" else brand[:1].upper() + brand[1:]
        name = f"{disp} {name}"
    return name


def _ok(v) -> bool:
    try:
        return isinstance(v, (int, float)) and 0.0 < float(v) < 100000.0
    except (TypeError, ValueError):
        return False


def _has_cjk(s: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in (s or ""))


# ---------- 纯计算 ----------

def analyze(parts: list[tuple[str, float]], gravity: float | None, den: float | None, *,
            wear: bool = True, guard: bool = True, strength: int = 85,
            unload_ratio: float | None = None, weak_gear_full_lock: bool = False,
            ff: float | None = None, step: int | None = None, load_kgf: float | None = None,
            extra: dict | None = None, why: str = "") -> dict:
    """按原版 diag_equipment._probe_with 的公式算 最弱环节 / 有效上限 / 允许档位。"""
    extra = extra or {}
    good = [p for p in parts if _ok(p[1])]
    weakest = min(good, key=lambda p: p[1]) if good else None
    out = {
        "ok": False, "nohand": False, "why": why, "parts": parts, "extra": extra,
        "gravity": gravity, "denominator": den, "weakest": weakest,
        "strength": int(strength), "guard": bool(guard),
        "weak_gear_full_lock": bool(weak_gear_full_lock),
        "step": step, "load_kgf": load_kgf, "limit": None, "ff": None,
        "upper": None, "ceiling": None, "wear_applied": bool(wear),
    }
    g_ok = isinstance(gravity, (int, float)) and 0.0 < float(gravity) < 1000.0
    d_ok = isinstance(den, (int, float)) and 0.0 < float(den) < 10000000.0
    if not g_ok or not d_ok:
        out["why"] = out["why"] or "重力 / 分母读不到，算不出有效上限"
        return out
    min_parts = 2 if extra.get("no_reel") else 4
    if why or not good or len(parts) < min_parts:
        return out
    gravity = float(gravity)
    den = float(den)
    limit = weakest[1] * gravity / den
    out["limit"] = limit
    ff_v = None
    if ff is not None:
        try:
            if float(ff) > 0.0:
                ff_v = float(ff)
        except (TypeError, ValueError):
            ff_v = None
    if ff_v is None and extra.get("reel_slip") is not None and extra.get("reel_factor") is not None:
        slip, factor = extra.get("reel_slip"), extra.get("reel_factor")
        if 0.0 < slip <= 10000.0 and 0.0 < factor <= 1.0:
            ff_v = slip * factor * gravity / den
    out["ff"] = ff_v
    upper = float(unload_ratio) if unload_ratio is not None else DEFAULT_UNLOAD_RATIO
    if guard:
        upper = min(upper, limit * 0.95)
    out["upper"] = upper
    if ff_v and ff_v > 0.0:
        out["ceiling"] = max(1, int(min(float(MAX_SLIP_STEP), limit * 0.95 * 30.0 / ff_v)))
    out["ok"] = True
    return out


def _calc_ff_from_force(force: float | None, step: int | None, den: float | None) -> float | None:
    """满档摩擦当量 = (当前档力值 × 30 / 显示档位) / den。

    与原版 reel_lock_core 定义 FullFrictionRatio = force × 30 / step / Denominator 一致，
    且满足 evaluate 的口径：当前档摩擦当量 = ff × step / 30 = force / den。
    锁死档（step=30）force 为 FLT_MAX，不能线性外推，返回 None 交由缓存/额定值兜底。
    """
    if step is None or not (1 <= int(step) < 30):
        return None
    if force is None or not den or den <= 0:
        return None
    try:
        fv = float(force)
        if not math.isfinite(fv) or fv < 0.0 or fv > 1e30:
            return None
        ff = (fv * 30.0 / float(step)) / float(den)
        if math.isfinite(ff) and 0.0 < ff < 1000.0:
            return ff
    except (TypeError, ValueError, ZeroDivisionError):
        pass
    return None


def report_lines(d: dict) -> list[str]:
    """把 probe() 的结果排成人能读的几行（对应原版 diag_equipment.report_lines）。"""
    if d.get("nohand"):
        return ["手上没有拿杆子。", "请先手持一根鱼竿（手竿或带轮竿都可以），再按 F9 查看。"]
    lines: list[str] = []
    extra = d.get("extra") or {}
    no_reel = bool(extra.get("no_reel"))
    parts = d.get("parts") or []
    names = extra.get("gear_names") or {}
    lowest = d.get("weakest")
    if not d.get("ok"):
        lines.append("读不到手持钓组。")
        if d.get("why"):
            lines.append(f"  {d['why']}")
        if parts:
            lines.append("  （已读到的部件）")
            for name, val in parts:
                lines.append(f"  {name:<4s} {val:8.2f} kgf")
        return lines
    wear = extra.get("wear") or {}
    nominal = extra.get("nominal") or {}
    head = "手持钓组承载（已扣磨损后的当前值）" if d.get("wear_applied") else "手持钓组承载（按标称强度）"
    lines.append(("手竿·无渔轮  " if no_reel else "") + head)
    for name, val in parts:
        tail = ""
        nm = names.get(name) or ""
        if nm:
            tail += f"  【{nm}】"
        w = wear.get(name)
        if w is not None and w > 1e-9:
            tail += f" 磨损 {w * 100.0:.1f}%"
        nm_base = nominal.get(name)
        if nm_base is not None and abs(nm_base - val) > 0.005:
            tail += f" 本体 {nm_base:.2f}"
        if lowest and name == lowest[0] and val == lowest[1]:
            tail += "   ← 最弱"
        lines.append(f"  {name:<5s} {val:8.2f} kgf{tail}")
    if d.get("gravity") is not None and d.get("denominator") is not None:
        lines.append(f"  重力 {d['gravity']:.4f}    分母 {d['denominator']:.1f}")
    if extra.get("half_line"):
        lines.append("主线状态               半线（承载按一半算）")
    limit = d.get("limit")
    if limit is not None:
        if no_reel:
            lines.append(f"最弱环节 / 主线强度比     {limit * 100.0:.1f}%（{limit:.4f}）")
        else:
            lines.append(f"有效上限（按最弱环节）  {limit:.4f}")
    if no_reel:
        lines.append("手竿没有渔轮和摩擦档位，不存在「锁几档」；超力时按最弱环节断：")
        if lowest:
            wname, wval = lowest
            if wname == "主线":
                msg = f"→ 最弱的是主线（{wval:.2f} kgf）：超力先断主线，对鱼竿有保护。"
            elif wname == "鱼竿":
                msg = f"→ 最弱的是鱼竿（{wval:.2f} kgf）：比线组还脆，超力先断竿！别硬拔。"
            elif wname == "鱼钩":
                msg = f"→ 最弱的是鱼钩（{wval:.2f} kgf）：超力先拉直/断钩，竿和主线相对安全。"
            else:
                msg = f"→ 最弱的是{wname}（{wval:.2f} kgf）：超力先从这一节断，主线和鱼竿相对安全。"
            lines.append(msg)
        if d.get("load_kgf") is not None:
            lines.append(f"当前负荷               {float(d['load_kgf']):.2f} kgf")
        return lines
    ff = d.get("ff")
    if ff:
        lines.append(f"满档摩擦当量（30 档）    {ff:.6f}")
    strength = int(d.get("strength") or 85)
    lines.append(f"点锁阈值                {strength}%（{strength / 100.0:.2f}）")
    ceiling = d.get("ceiling")
    guard = bool(d.get("guard"))
    if ceiling is None:
        lines.append("算不出允许档位（摩擦组件数据不全），只能按力度点锁。")
    elif ceiling >= MAX_SLIP_STEP:
        lines.append("→ 承载不是拉力，钓组够强：按承载可以锁到 29 档以上，不会被压档，可以点锁。")
    elif guard:
        lines.append(f"→ 承载不是拉力，钓组不够强：按承载只能锁到 {ceiling} 档，会被压档，不推荐点锁。")
        lines.append(f"   装备承载限制开着，摩擦高过 {ceiling} 档会被自动往下压 ——")
        lines.append("   这就是「摩擦自己往下掉」的来源。")
    elif d.get("weak_gear_full_lock"):
        lines.append(f"→ 承载不是拉力，按承载只敢锁到 {ceiling} 档；装备承载限制已关，且勾选了「低于设定的点锁阈值仍顶满 30 档（危险）」——不会被自动压档（只按力度放线）。")
    else:
        lines.append(f"→ 承载不是拉力，按承载只敢锁到 {ceiling} 档；装备承载限制已关，默认按诊断上限封顶（不顶满 30 档，只限档位、不压放线阈值）。")
        lines.append("   要恢复顶满 30 档（危险），勾选「诊断上限不足 29 档时，低于设定的点锁阈值仍顶满 30 档」。")
    upper = d.get("upper")
    if d.get("step") and ff and upper is not None:
        now = float(ff) * int(d["step"]) / 30.0
        lines.append(f"当前 {int(d['step'])} 档的摩擦当量   {now:.6f}")
        if now > upper:
            lines.append(f"   已超有效上限 {upper:.4f} → 现场会打滑 / 被降档")
        else:
            lines.append(f"   在有效上限内（余量 {float(upper) - now:.6f}）")
    if d.get("load_kgf") is not None:
        lines.append(f"当前负荷               {float(d['load_kgf']):.2f} kgf")
    return lines


# ---------- 读取（只读，每步校验类型/字段布局） ----------

class GearDiag:
    def __init__(self, mem, image: int, probe):
        self.mem = mem
        self.image = image
        self.fsp = probe                 # 不能叫 self.probe：会盖住 probe() 方法
        self._cache_type: dict[int, str] = {}
        self._checked: set[tuple] = set()
        self._ff_cache: dict[str, tuple[float, float]] = {}   # binding -> (den, ff)

    # -- 基础读 --
    def _p(self, addr: int) -> int:
        return self.mem.q(addr)

    def _f(self, addr: int) -> float | None:
        try:
            v = self.mem.f32(addr)
            return v if v == v and abs(v) != float("inf") else None
        except MemoryError_:
            return None

    def class_of(self, obj: int) -> str:
        if obj <= 0:
            return ""
        try:
            klass = self._p(obj)
        except MemoryError_:
            return ""
        return self.class_of_klass(klass)

    def class_of_klass(self, klass: int) -> str:
        if klass in self._cache_type:
            return self._cache_type[klass]
        nm = ""
        try:
            nm = self.mem.cstr_utf8(self._p(klass + 16), 128)
        except MemoryError_:
            nm = ""
        self._cache_type[klass] = nm
        return nm

    def unity_text(self, obj: int) -> str:
        """Unity/IL2CPP String 对象（UTF-16LE）；坏地址/脏长度返回空。"""
        if obj <= 0x10000:
            return ""
        try:
            n = self.mem.i32(obj + 16)
            if n <= 0 or n > 256:
                return ""
            return self.mem.read(obj + 20, n * 2).decode("utf-16-le", "replace").strip()
        except (MemoryError_, UnicodeError):
            return ""

    # -- 字段指纹校验 --
    def check_field(self, klass: int, fname: str, offset: int, kind: int):
        """字段名 + 偏移 + kind 必须与 25755 布局一致，否则拒绝读取（防止更新后读错位）。"""
        key = (klass, fname, offset, kind)
        if key in self._checked:
            return
        seen = set()
        k = klass
        for _ in range(12):
            if k < 65536 or k in seen:
                break
            seen.add(k)
            try:
                n = self.mem.u16(k + 292)
            except MemoryError_:
                break
            if 1 <= n <= 512:
                arr = self._p(k + 128)
                for i in range(n):
                    base = arr + i * 32
                    if self.mem.cstr_utf8(self._p(base), 128) != fname:
                        continue
                    tptr = self._p(base + 8)
                    tinfo = self.mem.read(tptr, 16)
                    off = self.mem.i32(base + 24)
                    if off != offset or tinfo[10] != kind or bool(struct.unpack_from("<H", tinfo, 8)[0] & 0x10):
                        raise ValueError(f"字段布局未通过：{fname[:10]}… @+{offset}")
                    self._checked.add(key)
                    return
            k = self._p(k + 88)
        raise ValueError(f"字段布局未通过：{fname[:10]}… @+{offset}")

    # -- 元数据 / 耐久 --
    def meta(self, payload: int) -> dict:
        """payload+32 → meta：品牌/型号 key/名称（String）。读不到返回空 dict。"""
        out = {"brand": "", "key": "", "name": ""}
        if not payload:
            return out
        try:
            meta = self._p(payload + OFF_PAYLOAD_META)
            if meta <= 0x10000:
                return out
            # meta 类因装备种类不同而不同（字段名哈希不通用），这里按值校验：三格必须都是 String
            raw = self.mem.read(meta + OFF_META_BRAND, 32)
            brand = struct.unpack_from("<Q", raw, 0)[0]
            key = struct.unpack_from("<Q", raw, 8)[0]
            name = struct.unpack_from("<Q", raw, 24)[0]     # meta+48
            for field, val in (("brand", brand), ("key", key), ("name", name)):
                if val > 0x10000 and self.class_of(val) == "String":
                    out[field] = self.unity_text(val)
        except MemoryError_:
            pass
        return out

    def gear_name(self, payload: int) -> str:
        m = self.meta(payload)
        for s in (m["name"], m["key"]):
            if s and _has_cjk(s):
                brand = m["brand"] or ""
                if brand and brand.lower() not in s.lower():
                    disp = "WTA" if brand.lower() == "wta" else brand[:1].upper() + brand[1:]
                    return f"{disp} {s}"
                return s
        if m["key"]:
            return gear_display(m["key"], m["brand"])
        return m["name"]

    def wear_keep(self, payload: int) -> float:
        """payload+60 耐久残值（1.0 全新）；读不到 / 越界一律按 1.0。"""
        if not payload:
            return 1.0
        try:
            self.check_field(self._p(payload), *F_PAYLOAD_DUR)
        except (MemoryError_, ValueError):
            return 1.0
        v = self._f(payload + OFF_LOAD_DURABILITY)
        if v is not None and WEAR_LO <= v <= WEAR_HI:
            return v
        return 1.0

    def _payload_float(self, payload: int, off: int, fname: str) -> float | None:
        """读 payload 上已校验过的 float 字段（类名/字段名不符 → None）。"""
        if not payload:
            return None
        try:
            self.check_field(self._p(payload), fname, off, 12)
        except (MemoryError_, ValueError):
            return None
        v = self._f(payload + off)
        if v is None or not (0.0 < v < 100000.0):
            return None
        return v

    def gravity(self) -> float | None:
        try:
            cache = self._p(self.image + TYPE_CACHE_RVA)
            if not cache:
                return None
            gcls = self._p(cache + GRAVITY_CLASS_IDX * 8)
            if not gcls or self.class_of_klass(gcls) != GRAVITY_CLASS_NAME:
                return None
            statics = self._p(gcls + OFF_STATIC_FIELDS)
            if not statics:
                return None
            g = self._f(statics + OFF_GRAVITY_VALUE)
            if g is not None and 0.0 < g < 1000.0:
                return g
            return None
        except MemoryError_:
            return None

    def force_input(self, fset: int) -> dict | None:
        """set+208 受力对象：+16 load(N) / +24 rod_in(N) / +29 half_line(byte)。"""
        if not fset:
            return None
        try:
            fi = self._p(fset + OFF_SET_FORCE_INPUT)
            if not fi or self.class_of(fi) != FORCE_INPUT_TYPE:
                return None
            fk = self._p(fi)
            self.check_field(fk, *F_FI_LOAD)
            self.check_field(fk, *F_FI_ROD_IN)
            self.check_field(fk, *F_FI_HALF)
            raw = self.mem.read(fi + OFF_FORCE_LOAD, 14)
            load = struct.unpack_from("<f", raw, 0)[0]
            rod_in = struct.unpack_from("<f", raw, 8)[0]
            half = raw[13] != 0
            return {"load": float(load), "rod_in": float(rod_in), "half_line": bool(half)}
        except (MemoryError_, ValueError):
            return None

    def base_class(self, obj: int, expected: str) -> int:
        """对象 → 类元数据里名为 expected 的那一层（含继承链）；找不到抛 ValueError。"""
        k = self._p(obj)
        for _ in range(12):
            if k < 65536:
                break
            if self.class_of_klass(k) == expected:
                return k
            k = self._p(k + 88)
        raise ValueError(f"继承链不匹配：{expected}")

    def _set_payload(self, fset: int):
        """钓组链：返回 (rod_payload, reel_payload, line_payload, why)。类名/字段指纹不对就拒绝。"""
        fk = self._p(fset)             # 实际类（check_field 会沿继承链往上找）
        self.check_field(fk, *F_SET_ROD)
        self.check_field(fk, *F_SET_RIG)
        # +712 Reel 字段只存在于 RodReelRigFishingSet（带轮竿）；手竿 RodRigFishingSet 继承 FishingSet，
        # 没有该字段，硬查指纹会直接抛「字段布局未通过」。
        has_reel_field = False
        kk = fk
        for _ in range(12):
            if kk < 65536:
                break
            if self.class_of_klass(kk) == "RodReelRigFishingSet":
                has_reel_field = True
                break
            kk = self._p(kk + 88)
        if has_reel_field:
            self.check_field(fk, *F_SET_REEL)
        rod = self._p(fset + OFF_SET_ROD)
        if not rod or self.class_of(rod) != "Rod":
            return 0, 0, 0, "手持钓组里读不到鱼竿对象"
        self.check_field(self._p(rod), *F_ROD_MODEL)
        a = self._p(rod + OFF_ROD_MODEL)
        if not a or self.class_of(a) != ROD_MODEL_TYPE:
            return 0, 0, 0, "鱼竿模型对象异常（Rod+48 不是预期类型）"
        self.check_field(self._p(a), *F_A_ROD_PAYLOAD)
        self.check_field(self._p(a), *F_A_LINE_WRAP)
        rp = self._p(a + OFF_ROD_PAYLOAD)
        if not rp or self.class_of(rp) != ROD_PAYLOAD_TYPE:
            return 0, 0, 0, "读不到鱼竿数据（payload 类型不符）"

        reel = self._p(fset + OFF_SET_REEL) if has_reel_field else 0
        rlp = 0
        if reel:
            if self.class_of(reel) != "Reel":
                return rp, 0, 0, "轮子组件类型不符"
            self.check_field(self._p(reel), *F_REEL_R)
            r = self._p(reel + OFF_REEL_DATA)
            if not r or self.class_of(r) != REEL_DATA_TYPE:
                return rp, 0, 0, "读不到轮子数据（Reel+104 类型不符）"
            self.check_field(self._p(r), *F_R_REEL_PAYLOAD)
            rlp = self._p(r + OFF_REEL_PAYLOAD)
            if not rlp or self.class_of(rlp) != REEL_PAYLOAD_TYPE:
                return rp, 0, 0, "读不到渔轮拉力（payload 类型不符）"

        lw = self._p(a + OFF_LINE_WRAP)
        lp = 0
        if lw and self.class_of(lw) == LINE_WRAP_TYPE:
            self.check_field(self._p(lw), *F_LINEWRAP_PAYLOAD)
            lp = self._p(lw + OFF_WRAP_PAYLOAD)
            if lp and self.class_of(lp) != LINE_PAYLOAD_TYPE:
                lp = 0
        return rp, rlp, lp, ""

    def _wrap_payload(self, w: int) -> int:
        """槽位包装对象 → 物品 payload：优先 +200，兼容 +80 的二级容器；只认带 meta/已知类的子对象。"""
        if not w:
            return 0
        for off in (OFF_STORAGE_PAYLOAD, 80):
            try:
                p = self._p(w + off)
            except MemoryError_:
                continue
            if p <= 0x10000:
                continue
            if self.class_of(p) in (LINE_PAYLOAD_TYPE, LEADCORE_PAYLOAD_TYPE, LEADER_PAYLOAD_TYPE,
                                    HOOK_PAYLOAD_TYPE, REEL_PAYLOAD_TYPE):
                return p
            m = self.meta(p)
            if m.get("key") or m.get("name"):
                return p
        return 0

    def _wrap_label(self, w: int) -> str:
        try:
            q = self._p(w + OFF_STORAGE_NAME)
            if q > 0x10000 and self.class_of(q) == "String":
                return self.unity_text(q)
        except MemoryError_:
            pass
        return ""

    def _classify_tackle_payload(self, hp: int) -> tuple[str, float] | None:
        """识别线组里的承载类部件：主线/额外线材、铅芯线、前导线/减震引线、鱼钩。

        铅坠/饵/报警器/PVA 等不匹配以下类名与 key，一律返回 None（它们的 +128/+136 是重量不是拉力）。
        """
        if not hp:
            return None
        pc = self.class_of(hp)
        key = (self.meta(hp).get("key") or "").lower()
        if pc == LEADCORE_PAYLOAD_TYPE or "leadcore" in key:
            cur = self._payload_float(hp, OFF_LEADCORE_LOAD, F_NAME_LOAD)
            return ("铅芯线", cur) if cur is not None else None
        if pc == LINE_PAYLOAD_TYPE:
            cur = self._payload_float(hp, OFF_LINE_LOAD, F_NAME_LOAD)
            return ("线材", cur) if cur is not None else None
        if pc == LEADER_PAYLOAD_TYPE or (key.startswith("leader") and pc != REEL_PAYLOAD_TYPE):
            cur = self._payload_float(hp, OFF_LEADER_LOAD, F_NAME_LOAD)
            kind = "减震引线" if "shock" in key else "前导线"
            return (kind, cur) if cur is not None else None
        if pc == HOOK_PAYLOAD_TYPE:
            cur = self._payload_float(hp, OFF_HOOK_LOAD, F_NAME_LOAD)
            return ("鱼钩", cur) if cur is not None else None
        return None

    def equip_storages(self, fset: int, main_lp: int = 0) -> list[tuple[str, int, float, str]]:
        """本钓组的线/铅芯线/前导线/鱼钩：[(kind, payload, 当前承载, 槽位标签)]，按 payload 去重。

        主来源：B+128 槽位 List`1（包含线组全部槽位，铅芯线就在这里，旧的 B+184/+224 硬编码会漏掉它）。
        补充：B 上直挂包装字段（184/192/208/216/224/232/264）与 B 子树浅扫的钩 payload（防路亚钩漏读），
        全部按 payload 指针去重，不会重复计入也不会跨钓组串数据。
        """
        out: list[tuple[str, int, float, str]] = []
        seen_w: set[int] = set()
        seen_p: set[int] = set()

        def take_wrap(w: int):
            if not w or w in seen_w:
                return
            seen_w.add(w)
            hp = self._wrap_payload(w)
            if not hp or hp in seen_p or hp == main_lp:
                return
            got = self._classify_tackle_payload(hp)
            if got is None:
                return
            kind, cur = got
            if kind == "线材":     # 非主线的额外线材段（主线上一步已单独加）
                kind = "额外线材"
            seen_p.add(hp)
            out.append((kind, hp, cur, self._wrap_label(w)))

        try:
            rig = self._p(fset + OFF_SET_RIG)
            if not rig or not self.class_of(rig).startswith("Rig"):
                return out
            self.check_field(self._p(rig), *F_RIG_B)
            b = self._p(rig + OFF_RIG_ITEMS)
            if not b or self.class_of(b) != RIG_ITEMS_TYPE:
                return out

            # 1) B+128 完整槽位列表
            lst = self._p(b + OFF_B_ITEM_LIST)
            if lst > 0x10000 and self.class_of(lst).startswith("List"):
                self.check_field(self._p(b), *F_B_ITEM_LIST)
                n = self.mem.i32(lst + 24)
                arr = self._p(lst + 16)
                if 0 < n <= 64 and arr > 0x10000:
                    for i in range(n):
                        take_wrap(self._p(arr + 32 + 8 * i))

            # 2) B 上直挂的包装字段（兼容没有走 B+128 列表的部件；按 payload 指针去重）
            # 注意：不做 B 子树任意指针浅扫，会沿共享缓存/模板指到别的竿钩上（已实测串入过 29.12kgf 亮片钩）。
            self.check_field(self._p(b), *F_B_HOOK)
            self.check_field(self._p(b), *F_B_LEADER)
            for off in (184, 192, 208, 216, 224, 232, 264):
                take_wrap(self._p(b + off))
        except (MemoryError_, ValueError):
            return out
        return out

    def read_parts(self, fset: int, wl: bool = True):
        """读 竿/轮/线/钩/前导线 承载 → (parts, extra, why)。"""
        parts: list[tuple[str, float]] = []
        extra: dict = {"gear_names": {}, "wear": {}, "nominal": {}}
        wear: dict = extra["wear"]
        nominal: dict = extra["nominal"]
        names: dict = extra["gear_names"]

        def add_part(kind: str, payload: int, cur: float, mult: float = 1.0):
            keep = self.wear_keep(payload)
            wear[kind] = 1.0 - keep
            nom = (cur / keep if keep > 0 else cur) * mult
            nominal[kind] = nom
            parts.append((kind, (cur * mult) if wl else nom))
            nm = self.gear_name(payload)
            if nm:
                names[kind] = nm

        try:
            self.base_class(fset, "RodRigFishingSet")   # 不是钓组对象直接抛给调用方
            rp, rlp, lp, why = self._set_payload(fset)
        except (MemoryError_, ValueError) as e:
            return parts, extra, f"装备链字段布局校验未通过（{e}）"
        if why:
            return parts, extra, why

        # 鱼竿
        rod_cur = self._payload_float(rp, OFF_ROD_LOAD, F_NAME_LOAD)
        if rod_cur is None:
            return parts, extra, "读不到鱼竿强度（payload 字段异常）"
        add_part("鱼竿", rp, rod_cur)

        # 轮子（手竿无轮：标记 no_reel 后继续读主线/引线/钩，照样算最弱环节）
        if not rlp:
            extra["no_reel"] = True
        else:
            reel_cur = self._payload_float(rlp, OFF_REEL_LOAD, F_NAME_LOAD)
            if reel_cur is None:
                return parts, extra, "读不到渔轮拉力（字段异常）"
            add_part("轮子", rlp, reel_cur)

        # 受力对象 / 半线
        force = self.force_input(fset)
        extra["force"] = force
        half_line = bool(force and force.get("half_line"))
        extra["half_line"] = half_line

        # 主线
        if not lp:
            return parts, extra, "这根竿没上主线"
        line_cur = self._payload_float(lp, OFF_LINE_LOAD, F_NAME_LOAD)
        if line_cur is None:
            return parts, extra, "读不到主线数据（线材 payload 异常）"
        add_part("主线", lp, line_cur, 0.5 if half_line else 1.0)

        # 铅芯线 / 额外线材 / 前导线 / 减震引线 / 鱼钩（来自槽位列表，按类型分组排序，同名多件加序号）
        order = {"铅芯线": 0, "额外线材": 1, "前导线": 2, "减震引线": 3, "鱼钩": 4}
        grouped: dict[str, list[tuple[str, float]]] = {}
        cnt_by_kind: dict[str, int] = {}
        hooks = 0
        for kind, hp, cur, _label in self.equip_storages(fset, lp):
            cnt_by_kind[kind] = cnt_by_kind.get(kind, 0) + 1
            label = kind if cnt_by_kind[kind] == 1 else f"{kind}{cnt_by_kind[kind]}"
            keep = self.wear_keep(hp)
            wear[label] = 1.0 - keep
            nom = cur / keep if keep > 0 else cur
            nominal[label] = nom
            val = cur if wl else nom
            grouped.setdefault(label, []).append((label, val))
            nm = self.gear_name(hp)
            if nm:
                names[label] = nm
            if kind == "鱼钩":
                hooks += 1
        flat = []
        for label, items in grouped.items():
            base = label.rstrip("0123456789") if label[-1:].isdigit() else label
            flat.extend((it[0], it[1], order.get(base, 9)) for it in items)
        flat.sort(key=lambda t: t[2])
        parts.extend((t[0], t[1]) for t in flat)
        extra["n_hooks"] = hooks
        if hooks == 0:
            return parts, extra, "钓组上没有鱼钩（钩子没绑 / 读不到）"
        return parts, extra, ""

    def read_friction(self, fset: int, den: float | None, g: float | None, extra: dict) -> tuple[float | None, int | None]:
        """只读取当前摩擦档位与满档摩擦当量 ff → (ff, display_step)。

        优先级与原版一致：非锁档实时算 (force*30/step)/den 并写缓存 →
        锁死档/过渡拍回读同 binding 缓存（校验 den 未漂移）→
        冷启动已在 30 档时用轮子额定线性满档摩擦（kgf）兜底。
        全程只读，任何一步失败只退化为 None，不影响承载报告主体。
        """
        step = None
        try:
            reel = self._p(fset + OFF_SET_REEL)
            if not reel or self.class_of(reel) != "Reel":
                return None, None
            rd = self._p(reel + OFF_REEL_DATA)
            if not rd or self.class_of(rd) != REEL_DATA_TYPE:
                return None, None
            rk = self._p(rd)
            self.check_field(rk, *F_RD_STEP_RAW)
            self.check_field(rk, *F_RD_FORCE)
            raw = self.mem.i32(rd + OFF_RD_STEP_RAW)
            if 0 <= raw <= 29:
                step = int(raw) + 1
            extra["step_raw"] = raw
            force = self._f(rd + OFF_RD_FORCE)
            extra["reel_force_raw"] = force
            binding = f"set:{fset:X}:reel:{reel:X}"
            den_v = float(den) if den and den > 0 else 0.0

            ff_live = _calc_ff_from_force(force, step, den_v)
            if ff_live is not None and den_v > 0:
                self._ff_cache[binding] = (den_v, ff_live)
                extra["ff_source"] = "live"
                return ff_live, step

            cached = self._ff_cache.get(binding)
            if cached is not None and den_v > 0:
                c_den, c_ff = cached
                if c_den > 0 and abs(den_v - c_den) <= FF_CACHE_DEN_TOL * c_den:
                    extra["ff_source"] = "cache"
                    return c_ff, step

            # 冷启动兜底：轮子 payload 的额定线性满档摩擦（kgf）× g / den
            if den_v > 0 and g and g > 0 and step == MAX_SLIP_STEP + 1:
                try:
                    self.check_field(self._p(rd), *F_R_REEL_PAYLOAD)
                    rlp = self._p(rd + OFF_REEL_PAYLOAD)
                    if rlp and self.class_of(rlp) == REEL_PAYLOAD_TYPE:
                        self.check_field(self._p(rlp), *F_RLP_BRAKE_COMP)
                        comp = self._p(rlp + OFF_RLP_BRAKE_COMP)
                        if comp > 0x10000:
                            self.check_field(self._p(comp), *F_BRAKE_MAX_KGF)
                            max_kgf = self._f(comp + OFF_BRAKE_MAX_KGF)
                            if max_kgf and 0.0 < max_kgf < 10000.0:
                                ff_r = (max_kgf * float(g)) / den_v
                                if math.isfinite(ff_r) and 0.0 < ff_r < 1000.0:
                                    self._ff_cache[binding] = (den_v, ff_r)
                                    extra["ff_source"] = "rated"
                                    return ff_r, step
                except (MemoryError_, ValueError):
                    pass
        except (MemoryError_, ValueError) as e:
            extra["ff_error"] = str(e)
        return None, step

    def probe(self, *, wear_on_load: bool = True, strength: int = 85, guard: bool = True,
              weak_gear_full_lock: bool = False, load_kgf: float | None = None) -> dict:
        """读一次手持钓组并计算。返回 dict（ok / why / parts / limit / ceiling / ...）。"""
        try:
            fisher, st = self.fsp.find_fisher()
        except MemoryError_ as e:
            return {"ok": False, "nohand": False, "why": f"读不到角色（{e}）"}
        if not fisher:
            return {"ok": False, "nohand": False, "why": f"读不到角色（{st}）"}
        try:
            fset = self._p(fisher + OFF_FISHER_SET)
        except MemoryError_ as e:
            return {"ok": False, "nohand": False, "why": f"读不到手持钓组（{e}）"}
        if not fset:
            return {"ok": False, "nohand": True, "why": "手上没有拿杆子"}
        cname = self.class_of(fset)
        try:
            self.base_class(fset, "RodRigFishingSet")
        except (MemoryError_, ValueError):
            return {"ok": False, "nohand": False,
                    "why": f"手持的不是钓组（{cname or '未知对象'}）——可能在拿抄网 / 鱼护"}
        try:
            self.check_field(self._p(fisher), *F_FISHER_SET)
        except (MemoryError_, ValueError) as e:
            return {"ok": False, "nohand": False, "why": f"Fisher+224 字段布局不符（{e}）"}

        parts, extra, why = self.read_parts(fset, wear_on_load)
        g = self.gravity()
        den = None
        try:
            self.check_field(self._p(fset), *F_SET_DEN)
            den = self._f(fset + OFF_SET_DENOM)
        except (MemoryError_, ValueError):
            den = None
        if den is not None and not (0.0 < den < 10000000.0):
            den = None
        extra["den_raw"] = den
        force = extra.get("force")
        if load_kgf is None and force and g and _ok(g):
            kg = force.get("load", 0.0) / float(g)
            if 0.0 <= kg < 100000.0:
                load_kgf = kg
        ff, step = (None, None)
        if not extra.get("no_reel"):
            ff, step = self.read_friction(fset, den, g, extra)
        d = analyze(parts, g, den, wear=wear_on_load, guard=guard, strength=strength,
                    weak_gear_full_lock=weak_gear_full_lock, ff=ff, step=step, load_kgf=load_kgf,
                    extra=extra, why=why)
        d["ok"] = (why == "" and d["ok"])
        return d
