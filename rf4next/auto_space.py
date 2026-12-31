# -*- coding: utf-8 -*-
"""入户补键 C8：结算弹窗出现时自动按键 —— 该留的按空格入户，该放的按退格放生。

留鱼策略沿用石头鱼显的 keep_policy（六档，语义与原版 diansuo_core 逐条对齐）：

    0 全保留      全部空格入户
    1 只留达标    档位 >= 2 留；不达标（1）退格放生
    2 只留上星    只留 ★（grade == 3）
    3 只留上蓝    只留 ◆（grade == 4）
    4 只留星蓝    留 ★ 或 ◆（grade in 3,4）
    5 全释放      全部退格放生（档位未知也放）

保护：档位未知（grade == 0，比如新鱼还没填阈值）时，除「全释放」外一律按空格入户，绝不误放。

已完成：策略配置 + 按键决策 + 弹窗类名/冷却判定（纯逻辑，可单测）。
待游戏在线：读 UI 弹窗对象确认“卡片在屏”（原版读 dialog_state 列表），以及 inject.py 对接 op dll 发键。
"""
from __future__ import annotations

KEEP_POLICY_ALL = 0
KEEP_POLICY_QUALIFIED = 1
KEEP_POLICY_STAR = 2
KEEP_POLICY_BLUE = 3
KEEP_POLICY_STAR_BLUE = 4
KEEP_POLICY_RELEASE = 5
KEEP_POLICY_NAMES = ("全保留", "只留达标", "只留上星", "只留上蓝", "只留星蓝", "全释放")
KEEP_POLICY_DEFAULT = KEEP_POLICY_ALL

VK_SPACE = 0x20   # 入护（保留）
VK_BACK = 0x08    # 放生（退格）


def keep_policy_flags(policy) -> tuple[bool, bool, bool]:
    """策略 → (只留达标, 只留上星, 只留上蓝)。非法值回落默认。"""
    try:
        p = int(policy)
    except (TypeError, ValueError):
        p = KEEP_POLICY_DEFAULT
    if p < 0 or p >= len(KEEP_POLICY_NAMES):
        p = KEEP_POLICY_DEFAULT
    return (p == KEEP_POLICY_QUALIFIED,
            p in (KEEP_POLICY_STAR, KEEP_POLICY_STAR_BLUE),
            p in (KEEP_POLICY_BLUE, KEEP_POLICY_STAR_BLUE))


def keep_policy_from_flags(cfg: dict) -> int:
    """旧三勾选字段 → 策略编号（老配置/老方案没写 keep_policy 时推导）。"""
    q = bool(cfg.get("keep_only_qualified"))
    s = bool(cfg.get("keep_only_star"))
    b = bool(cfg.get("keep_only_blue"))
    if q:
        return KEEP_POLICY_QUALIFIED
    if s and b:
        return KEEP_POLICY_STAR_BLUE
    if s:
        return KEEP_POLICY_STAR
    if b:
        return KEEP_POLICY_BLUE
    return KEEP_POLICY_ALL


def keep_policy_of(cfg: dict) -> int:
    """配置 → 策略编号。keep_policy 缺省/为空/非法时回退旧三勾选推导。"""
    raw = cfg.get("keep_policy")
    if raw is None or raw == "":
        return keep_policy_from_flags(cfg)
    try:
        p = int(raw)
    except (TypeError, ValueError):
        return keep_policy_from_flags(cfg)
    if 0 <= p < len(KEEP_POLICY_NAMES):
        return p
    return keep_policy_from_flags(cfg)


def policy_label(policy) -> str:
    p = keep_policy_of({"keep_policy": policy})
    return KEEP_POLICY_NAMES[p]


def decide_keep(policy, grade: int | None) -> tuple[bool, str]:
    """这条鱼该不该入户 → (keep, 原因)。grade: 0未知 1不达标 2达标 3稀有★ 4超级稀有◆。"""
    p = keep_policy_of({"keep_policy": policy})
    g = int(grade or 0)
    if p == KEEP_POLICY_RELEASE:
        return False, "全释放"
    if not g:
        return True, "档位未知，不误放"
    want_q, want_star, want_blue = keep_policy_flags(p)
    if want_q:
        keep = g >= 2
    elif want_star or want_blue:
        keep = (want_star and g == 3) or (want_blue and g == 4)
    else:
        keep = True
    return keep, (KEEP_POLICY_NAMES[p] + ("·留" if keep else "·放"))


def choose_key(policy, grade: int | None) -> tuple[int, bool, int, str]:
    """返回 (vk, keep, grade, 原因)：0x20 空格入护 / 0x08 退格放生。"""
    g = int(grade or 0)
    keep, why = decide_keep(policy, g)
    return (VK_SPACE if keep else VK_BACK), keep, g, why


def is_settle_dialog(name: str) -> bool:
    """按弹窗类名判断是不是起鱼结算卡片（原版：只认 RUIGameResultDialog 一类）。"""
    n = (name or "").strip()
    return n.endswith("GameResultDialog") or n.endswith("GameResultCard")


def should_press(active_dialogs: list[str], last_press_at: float, now: float,
                 cfg: dict | None = None, cooldown_s: float = 0.8) -> bool:
    """总开关 + 冷却 + 结算弹窗是否在屏。cfg 缺省只看弹窗/冷却。"""
    if cfg is not None and not cfg.get("auto_space_enabled", True):
        return False
    if now - last_press_at < cooldown_s:
        return False
    return any(is_settle_dialog(n) for n in active_dialogs)
