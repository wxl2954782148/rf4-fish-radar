# -*- coding: utf-8 -*-
"""本机设置（radar_next/data/settings.json）。

只存运行期可调、需要重启后保留的开关；鱼种表在 species_user.json，别混。
字段：
    keep_policy        入户留鱼策略 0..5（见 auto_space.KEEP_POLICY_NAMES）
    auto_space_enabled 入户补键总开关
    keep_only_qualified / keep_only_star / keep_only_blue  旧三勾选镜像（兼容老口径）
"""
from __future__ import annotations

import json
import os
import threading

from . import paths

DATA = paths.USER_DATA
SETTINGS_PATH = os.path.join(DATA, "settings.json")
paths.seed_user_file(os.path.join(paths.RF_DATA, "settings.json"), SETTINGS_PATH)

DEFAULTS = {
    "keep_policy": 0,          # 0 全保留
    "auto_space_enabled": True,
    "keep_only_qualified": False,
    "keep_only_star": False,
    "keep_only_blue": False,
    # 点锁（T4）：默认关；档位/阈值都可在右键菜单里调
    "diansuo_enabled": False,
    "diansuo_unlock_pct": 85.0,
    "diansuo_gear_max": 29,
    "diansuo_restore_gear": 29,
    # 游戏内全局热键 F9 开关拉力诊断窗（鼠标被游戏锁定时也能按）
    "global_hotkeys": True,
    "show_hotkey_hint": True,   # 窗口底部显示快捷键提示条
    # 窗口相对位置记忆（相对屏幕工作区的比例 0..1，不存固定像素；None = 未存过）
    "win_rx": None,
    "win_ry": None,
    "diag_rx": None,
    "diag_ry": None,
}

_lock = threading.RLock()


def load() -> dict:
    out = dict(DEFAULTS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            for k in DEFAULTS:
                if k in raw:
                    out[k] = raw[k]
    except (OSError, ValueError):
        pass
    return out


def save(cfg: dict):
    with _lock:
        os.makedirs(DATA, exist_ok=True)
        tmp = SETTINGS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=1)
        os.replace(tmp, SETTINGS_PATH)


def update(**patch) -> dict:
    cfg = load()
    cfg.update(patch)
    save(cfg)
    return cfg
