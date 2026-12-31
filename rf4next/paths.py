# -*- coding: utf-8 -*-
"""源码 / PyInstaller 单文件 exe 统一路径解析。

- 源码运行（FROZEN=False）：所有路径与旧版 __file__ 推导完全一致，行为零变化。
- 打包运行（FROZEN=True）：
  · 只读内置资源（gear_catalog/game_layout/fish_weights/初始 settings 与鱼种表）在 sys._MEIPASS 内；
  · 可写配置、日志、用户鱼种表放在 exe 同级目录的 data/ 下，关闭重开不丢失；
  · 内置 op_c_api_x64.dll 在 sys._MEIPASS/native 下。
"""
from __future__ import annotations

import os
import shutil
import sys

FROZEN = bool(getattr(sys, "frozen", False))

_HERE_PKG = os.path.dirname(os.path.abspath(__file__))          # 源码: radar_next/rf4next
_HERE_PROJ = os.path.dirname(_HERE_PKG)                         # 源码: radar_next

if FROZEN:
    BUNDLE_ROOT = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    EXE_DIR = os.path.dirname(os.path.abspath(sys.executable))
    # 只读资源根（spec 中 rf4next/data 与 data 均按原相对结构打入）
    RF_DATA = os.path.join(BUNDLE_ROOT, "rf4next", "data")
    BUNDLE_TOP_DATA = os.path.join(BUNDLE_ROOT, "data")
    BUNDLE_NATIVE = os.path.join(BUNDLE_ROOT, "native")
    # 可写目录：存系统应用数据目录（%APPDATA%\RF4FishRadar），exe 旁边保持纯净单文件，拷给别人不带任何附属目录
    _base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or EXE_DIR
    USER_DATA = os.path.join(_base, "RF4FishRadar")
    USER_TOP_DATA = os.path.join(_base, "RF4FishRadar")
else:
    RF_DATA = os.path.join(_HERE_PKG, "data")
    BUNDLE_TOP_DATA = os.path.join(_HERE_PROJ, "data")
    BUNDLE_NATIVE = os.path.join(_HERE_PROJ, "native")
    USER_DATA = os.path.join(_HERE_PKG, "data")
    USER_TOP_DATA = os.path.join(_HERE_PROJ, "data")


def seed_user_file(bundle_file: str, target_file: str):
    """打包模式下首次运行把内置初始配置/鱼种表复制到 exe 同级 data/；已存在绝不覆盖。"""
    if not FROZEN or os.path.exists(target_file) or not os.path.isfile(bundle_file):
        return
    try:
        os.makedirs(os.path.dirname(target_file), exist_ok=True)
        shutil.copyfile(bundle_file, target_file)
    except OSError:
        pass
