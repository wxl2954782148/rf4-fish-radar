# -*- coding: utf-8 -*-
"""输入注入层：op_c_api_x64.dll 的窗口绑定式后台注入（MIT, (c) 2020 DeepFire）。

来自原版石头鱼显 bundle：native/op_c_api_x64.dll（10MB，已拷进 radar_next/native/）。
实测 4.0.25755：OpBindWindow(hwnd,"normal","dx","dx",0) 返回 1，OpGetBindWindow 回读一致。

用法（入户补键）：
    inj = OpInjector(pid)          # 找游戏窗口 + 加载 dll + 绑定
    inj.press_key(0x20)            # 空格入护（短按 30ms）
    inj.press_key(0x08)            # 退格放生
    inj.close()

约束：
    - 只在游戏窗口不是前台时补发 WM_ACTIVATE(1) 维持 Unity 的“激活”判断，不抢焦点
    - 发键前清掉可能占着的 SHIFT/CTRL（我们自己不按着这些键，只是兜底）
    - 绑定丢了（OpIsBind=0）先重绑，最多 3 次，仍失败返回 False，绝不假装发成功
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_PKG = os.path.dirname(_HERE)                    # radar_next/
_LOCAL_NATIVE = os.path.join(os.environ.get("LOCALAPPDATA", ""), "F4石头鱼显", "native")

from . import paths

DLL_NAME = "op_c_api_x64.dll"
DLL_CANDIDATES = (
    os.path.join(paths.BUNDLE_NATIVE, DLL_NAME),
    os.path.join(_PKG, "native", DLL_NAME),
    os.path.join(os.path.dirname(_PKG), "native", DLL_NAME),
    os.path.join(_LOCAL_NATIVE, DLL_NAME),
)

VK_SHIFT, VK_LSHIFT, VK_CONTROL, VK_LCONTROL = 0x10, 0xA0, 0x11, 0xA2

_u32 = ctypes.windll.user32
WM_ACTIVATE = 0x0006
SMTO_ABORTIFHUNG = 0x0002 | 0x0001


def find_game_hwnd(pid: int) -> int:
    """按 PID 找游戏主窗口（优先可见的 UnityWndClass 窗口）。"""
    found: list[tuple[int, str, str]] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def _cb(h, _l):
        p = wt.DWORD(0)
        _u32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if int(p.value) == int(pid) and _u32.IsWindowVisible(h):
            t = ctypes.create_unicode_buffer(256)
            c = ctypes.create_unicode_buffer(256)
            _u32.GetWindowTextW(h, t, 256)
            _u32.GetClassNameW(h, c, 256)
            found.append((int(h), t.value, c.value))
        return True

    _u32.EnumWindows(_cb, 0)
    if not found:
        return 0
    for h, _t, c in found:
        if c.lower().startswith("unity"):
            return h
    return found[0][0]


def find_dll(path: str | None = None) -> str | None:
    for p in ([path] if path else list(DLL_CANDIDATES)):
        if p and os.path.isfile(p):
            return p
    return None


class OpInjector:
    """OP 库封装。构造失败不抛异常，看 .error / .available。"""

    def __init__(self, pid: int, dll_path: str | None = None, hwnd: int | None = None):
        self.pid = int(pid)
        self.dll_path = find_dll(dll_path)
        self.hwnd = int(hwnd) if hwnd else 0
        self.error = ""
        self._lib = None
        self._h = None
        self._bound = False
        self._last_activate = 0.0
        if not self.dll_path:
            self.error = "未找到 op_c_api_x64.dll（注入层不可用）"
            return
        if not self.hwnd:
            self.hwnd = find_game_hwnd(self.pid)
        if not self.hwnd:
            self.error = f"找不到游戏窗口（pid={self.pid}）"
            return
        try:
            os.add_dll_directory(os.path.dirname(self.dll_path))
        except (OSError, AttributeError):
            pass
        try:
            self._lib = ctypes.WinDLL(self.dll_path)
            self._declare()
            self._h = self._lib.OpCreate()
            if not self._h:
                self.error = "OpCreate 返回空句柄"
                self._lib = None
                return
        except (OSError, AttributeError) as e:
            self.error = f"加载注入库失败：{e}"
            self._lib = None
            return
        if not self._bind():
            self.error = f"OpBindWindow 绑定失败（hwnd={self.hwnd:#x}）"

    # ---------- dll 声明 ----------
    def _declare(self):
        L = self._lib
        L.OpCreate.restype = ctypes.c_void_p
        L.OpBindWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p,
                                   ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
        L.OpBindWindow.restype = ctypes.c_int
        for fn in ("OpUnBindWindow", "OpDestroy", "OpGetLastError", "OpIsBind"):
            if hasattr(L, fn):
                getattr(L, fn).argtypes = [ctypes.c_void_p]
                getattr(L, fn).restype = ctypes.c_int
        if hasattr(L, "OpGetBindWindow"):
            L.OpGetBindWindow.argtypes = [ctypes.c_void_p]
            L.OpGetBindWindow.restype = ctypes.c_void_p
        for fn in ("OpKeyDown", "OpKeyUp"):
            getattr(L, fn).argtypes = [ctypes.c_void_p, ctypes.c_int]
            getattr(L, fn).restype = ctypes.c_int
        # 滚轮 / 鼠标键（点锁用）：dll 有就声明，没有对应导出 = 该能力不可用
        for fn in ("OpWheelUp", "OpWheelDown", "OpLeftDown", "OpLeftUp", "OpRightDown", "OpRightUp"):
            if hasattr(L, fn):
                getattr(L, fn).argtypes = [ctypes.c_void_p]
                getattr(L, fn).restype = ctypes.c_int

    # ---------- 绑定 ----------
    @property
    def available(self) -> bool:
        return self._lib is not None and bool(self._h)

    @property
    def bound(self) -> bool:
        if not self.available:
            return False
        try:
            if hasattr(self._lib, "OpIsBind") and self._lib.OpIsBind(self._h) == 1:
                return True
            if hasattr(self._lib, "OpGetBindWindow"):
                return int(self._lib.OpGetBindWindow(self._h) or 0) == self.hwnd
        except Exception:
            pass
        return self._bound

    def _bind(self) -> bool:
        if not self.available:
            return False
        r = self._lib.OpBindWindow(self._h, ctypes.c_void_p(self.hwnd), "normal", "dx", "dx", 0)
        self._bound = (r == 1)
        if self._bound:
            self._activate()
        return self._bound

    def ensure_bound(self) -> bool:
        if not self.available:
            return False
        if self.bound:
            return True
        for i in (1, 2, 3):
            try:
                self._lib.OpUnBindWindow(self._h)
            except Exception:
                pass
            time.sleep(0.05 * i)
            if self._bind() and self.bound:
                self.error = ""
                return True
        self.error = "后台绑定丢失且重绑失败"
        return False

    def _activate(self):
        """游戏不是前台时补一条 WM_ACTIVATE(1)，不抢焦点（前台时什么都不发）。"""
        now = time.perf_counter()
        if now - self._last_activate < 0.25:
            return
        self._last_activate = now
        try:
            if int(_u32.GetForegroundWindow() or 0) == self.hwnd:
                return
            res = ctypes.c_size_t()
            _u32.SendMessageTimeoutW(wt.HWND(self.hwnd), WM_ACTIVATE, 1, 0,
                                     SMTO_ABORTIFHUNG, 150, ctypes.byref(res))
        except Exception:
            pass

    # ---------- 发键 ----------
    def _clear_modifiers(self):
        for vk in (VK_SHIFT, VK_LSHIFT, VK_CONTROL, VK_LCONTROL):
            try:
                self._lib.OpKeyUp(self._h, vk)
            except Exception:
                pass

    def press_key(self, vk: int, hold_ms: int = 30) -> bool:
        """短按一下键盘键（空格入护 / 退格放生）。成功 = down/up 都回 1。"""
        if vk <= 0 or not self.ensure_bound():
            return False
        self._activate()
        self._clear_modifiers()
        if self._lib.OpKeyDown(self._h, int(vk)) != 1:
            return False
        time.sleep(max(10, int(hold_ms)) / 1000.0)
        if self._lib.OpKeyUp(self._h, int(vk)) != 1:
            time.sleep(0.03)
            return self._lib.OpKeyUp(self._h, int(vk)) == 1
        return True

    # ---------- 滚轮 / 鼠标（点锁） ----------
    def _send_wheel_step(self, up: bool) -> bool:
        """拨一格滚轮。up=True → OpWheelUp（紧一档/+1），False → OpWheelDown（松一档/-1）。"""
        name = "OpWheelUp" if up else "OpWheelDown"
        if not self.available:
            self.error = "注入层不可用"
            return False
        fn = getattr(self._lib, name, None)
        if fn is None:
            self.error = f"注入库没有 {name} 导出，滚轮不可用"
            return False
        if not self.ensure_bound():
            return False
        self._activate()
        try:
            r = fn(self._h)
        except Exception as e:
            self.error = f"{name} 调用异常：{e}"
            return False
        if r != 1:
            self.error = f"{name} 返回 {r}（未生效）"
            return False
        return True

    def wheel(self, delta: int) -> bool:
        """滚轮拨档：delta>0 紧（档位+1），delta<0 松（档位-1），|delta| 格逐格发。

        任一格失败立刻返回 False 并写 .error —— 不吞错、不假装成功。
        """
        try:
            d = int(delta)
        except (TypeError, ValueError):
            self.error = f"wheel delta 非整数：{delta!r}"
            return False
        if d == 0:
            self.error = "wheel delta=0"
            return False
        n = abs(d)
        if n > 30:
            self.error = f"wheel delta 过大（{d}）"
            return False
        for i in range(n):
            if not self._send_wheel_step(d > 0):
                return False
            if i + 1 < n:
                time.sleep(0.015)   # 15ms 间隔防滚轮合并丢失，同时保证批量复位足够快
        return True

    def mouse_left(self, down: bool) -> bool:
        """左键按下/抬起（点锁抬杆/收线预留）。dll 无导出时明确写不可用。"""
        name = "OpLeftDown" if down else "OpLeftUp"
        if not self.available:
            self.error = "注入层不可用"
            return False
        fn = getattr(self._lib, name, None)
        if fn is None:
            self.error = f"注入库没有 {name} 导出，鼠标左键不可用"
            return False
        if not self.ensure_bound():
            return False
        self._activate()
        try:
            r = fn(self._h)
        except Exception as e:
            self.error = f"{name} 调用异常：{e}"
            return False
        if r != 1:
            self.error = f"{name} 返回 {r}（未生效）"
            return False
        return True

    def close(self):
        try:
            if self.available:
                self._lib.OpUnBindWindow(self._h)
                self._lib.OpDestroy(self._h)
        except Exception:
            pass
        self._h = None
        self._lib = None
        self._bound = False


class Injector:
    """老接口兼容（鼠标接口未接，留给点锁用）。"""

    def __init__(self, pid: int = 0, dll_path: str | None = None):
        self._op = OpInjector(pid, dll_path) if pid else None
        self.dll_path = self._op.dll_path if self._op else None
        self.error = "" if (self._op and self._op.available) else (self._op.error if self._op else "未指定 pid")

    @property
    def available(self) -> bool:
        return bool(self._op and self._op.available)

    def press_key(self, vk: int, hold_ms: int = 30) -> bool:
        return bool(self._op and self._op.press_key(vk, hold_ms))

    def close(self):
        if self._op:
            self._op.close()

    def mouse_left(self, down: bool) -> bool:
        if self._op is None:
            self.error = "注入层未初始化"
            return False
        ok = self._op.mouse_left(down)
        if not ok:
            self.error = self._op.error
        return ok

    def wheel(self, delta: int) -> bool:
        if self._op is None:
            self.error = "注入层未初始化"
            return False
        ok = self._op.wheel(delta)
        if not ok:
            self.error = self._op.error
        return ok
