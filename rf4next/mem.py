# -*- coding: utf-8 -*-
"""只读进程内存访问层（ctypes，对应鲸鱼娘 GameReadOnlyReader.Memory / FishStateProbe.Read）。

约束沿用原实现：只申请 PROCESS_QUERY_INFORMATION|PROCESS_VM_READ，只做 ReadProcessMemory。
"""
from __future__ import annotations

import ctypes
import struct
from ctypes import wintypes

PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
ACCESS = PROCESS_VM_READ | PROCESS_QUERY_INFORMATION

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.restype = wintypes.BOOL
_k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
_k32.ReadProcessMemory.restype = wintypes.BOOL

ADDR_MIN = 0x10000
ADDR_MAX = 0x7FFFFFFFFFFF
CHUNK_MAX = 131072


class MemoryError_(OSError):
    pass


class ProcessMemory:
    """一个进程的只读句柄。线程共享前由调用方自行加锁。"""

    def __init__(self, pid: int):
        self.pid = pid
        h = _k32.OpenProcess(ACCESS, False, pid)
        if not h:
            raise MemoryError_(f"OpenProcess 失败: {ctypes.get_last_error()}")
        self.h = h

    def close(self):
        if self.h:
            _k32.CloseHandle(self.h)
            self.h = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def read(self, address: int, count: int) -> bytes:
        if address < ADDR_MIN or address > ADDR_MAX or count < 1 or count > CHUNK_MAX:
            raise MemoryError_("read 边界越界")
        buf = ctypes.create_string_buffer(count)
        got = ctypes.c_size_t(0)
        ok = _k32.ReadProcessMemory(self.h, ctypes.c_void_p(address), buf, count, ctypes.byref(got))
        if not ok or got.value != count:
            raise MemoryError_("读取失败（对象正在变化）")
        return buf.raw

    def q(self, address: int) -> int:
        """读 int64 指针。"""
        return struct.unpack("<q", self.read(address, 8))[0]

    def i32(self, address: int) -> int:
        return struct.unpack("<i", self.read(address, 4))[0]

    def u16(self, address: int) -> int:
        return struct.unpack("<H", self.read(address, 2))[0]

    def f32(self, address: int) -> float:
        return struct.unpack("<f", self.read(address, 4))[0]

    def cstr(self, address: int, limit: int = 256) -> str:
        """IL2CPP 字符串对象内容：对象 +16 起是 UTF-16LE 字符（长度在 +16? 见 String 布局）。"""
        raise NotImplementedError("字符串请用以下两种具体方法之一")

    def cstr_utf8(self, address: int, limit: int = 128) -> str:
        """类元数据里的名字：+0 起以 \\0 结尾的 UTF-8。"""
        raw = self.read(address, limit)
        n = raw.find(b"\x00")
        if n < 0:
            raise MemoryError_("名字越界")
        return raw[:n].decode("utf-8", "replace")

    def il2cpp_string(self, obj: int) -> str:
        """System.String 对象：+16 长度(int32)，+20 起 UTF-16LE。"""
        n = self.i32(obj + 16)
        if n < 0 or n > 4096:
            raise MemoryError_("字符串长度异常")
        return self.read(obj + 20, n * 2).decode("utf-16-le", "replace")
