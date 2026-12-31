# -*- coding: utf-8 -*-
"""游戏内全局热键（RegisterHotKey，不依赖鼠标点到鱼显、不要求游戏切后台）。

    F5   打开 / 关闭点锁（自动调档）
    F9   打开 / 关闭拉力诊断置顶窗（开着每秒自动刷新）

用独立线程跑 GetMessage 循环收 WM_HOTKEY，Signal 跨线程投递到 Qt 主线程执行，
MOD_NOREPEAT 保证按住不放只触发一次。
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes as w

from PySide6.QtCore import QObject, Signal

# (hotkey_id, VK, 显示名)
BINDINGS = [
    (1, 0x78, "F9"),   # VK_F9
    (2, 0x74, "F5"),   # VK_F5：开关点锁
]

WM_HOTKEY = 0x0312
WM_APP_STOP = 0x8001
WM_APP_RETRY = 0x8002
MOD_NOREPEAT = 0x4000


class GlobalHotkeys(QObject):
    triggered = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.thread_id = 0
        self.failed: list[str] = []
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._stop_requested = False

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="rf4-hotkeys", daemon=True)
        self._thread.start()
        self._ready.wait(3.0)

    def _loop(self):
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        self.thread_id = k32.GetCurrentThreadId()
        ok_ids: set[int] = set()
        self.failed = self._register_missing(u32, ok_ids)
        self._ready.set()
        msg = w.MSG()
        try:
            while not self._stop_requested:
                r = u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r <= 0:      # 0 = WM_QUIT, -1 = 出错
                    break
                if msg.message == WM_HOTKEY:
                    self.triggered.emit(int(msg.wParam))
                elif msg.message == WM_APP_STOP:
                    break
                elif msg.message == WM_APP_RETRY:
                    self.failed = self._register_missing(u32, ok_ids)
        finally:
            for hid, _vk, _label in BINDINGS:
                u32.UnregisterHotKey(None, hid)

    @staticmethod
    def _register_missing(u32, ok_ids: set[int]) -> list[str]:
        failed = []
        for hid, vk, label in BINDINGS:
            if hid in ok_ids:
                continue
            if u32.RegisterHotKey(None, hid, MOD_NOREPEAT, vk):
                ok_ids.add(hid)
            else:
                failed.append(label)
        return failed

    def retry_failed(self):
        """占用冲突释放后补注册（在热键线程内执行，避免跨线程注册到错的队列）。"""
        if self.thread_id and self.failed:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, WM_APP_RETRY, 0, 0)

    def stop(self):
        self._stop_requested = True
        if self.thread_id:
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, WM_APP_STOP, 0, 0)
            self.thread_id = 0
        self._thread = None
