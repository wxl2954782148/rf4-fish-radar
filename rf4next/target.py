# -*- coding: utf-8 -*-
"""游戏进程定位与身份校验（移植自鲸鱼娘 GameTarget.cs / GameProcessLocator.cs）。"""
from __future__ import annotations

import ctypes
import hashlib
import os
from ctypes import wintypes
from dataclasses import dataclass, field

PROCESS_NAME = "rf4_x64.exe"
KNOWN_ASSEMBLY_SHA256 = "F100240BA5F3C4499491ED0F1657A9D09D01913B52EC0A89159ACD0B228819CC"

TH32CS_SNAPPROCESS = 0x2
TH32CS_SNAPMODULE = 0x8
TH32CS_SNAPMODULE32 = 0x10
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260)]


class MODULEENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("th32ModuleID", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("GlblcntUsage", wintypes.DWORD), ("ProccntUsage", wintypes.DWORD), ("modBaseAddr", ctypes.c_void_p),
                ("modBaseSize", wintypes.DWORD), ("hModule", ctypes.c_void_p), ("szModule", wintypes.WCHAR * 256),
                ("szExePath", wintypes.WCHAR * 260)]


_k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
_k32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
_k32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]


class TargetError(Exception):
    pass


@dataclass
class Target:
    pid: int
    exe_path: str
    assembly_path: str
    assembly_base: int
    assembly_sha256: str
    runtime_verified: bool = False
    unity_base: int = 0
    unity_size: int = 0
    extra: dict = field(default_factory=dict)


def find_pids(name: str = PROCESS_NAME) -> list[int]:
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE or not snap:
        return []
    out: list[int] = []
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        if _k32.Process32FirstW(snap, ctypes.byref(e)):
            while True:
                if e.szExeFile.lower() == name.lower():
                    out.append(int(e.th32ProcessID))
                if not _k32.Process32NextW(snap, ctypes.byref(e)):
                    break
    finally:
        _k32.CloseHandle(snap)
    return out


def list_modules(pid: int) -> list[dict]:
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid)
    if snap == INVALID_HANDLE_VALUE or not snap:
        raise TargetError(f"无法枚举 PID {pid} 的模块（可能需要管理员权限）")
    out: list[dict] = []
    try:
        m = MODULEENTRY32W()
        m.dwSize = ctypes.sizeof(m)
        if _k32.Module32FirstW(snap, ctypes.byref(m)):
            while True:
                out.append({"name": m.szModule, "path": m.szExePath,
                            "base": int(m.modBaseAddr or 0), "size": int(m.modBaseSize)})
                if not _k32.Module32NextW(snap, ctypes.byref(m)):
                    break
    finally:
        _k32.CloseHandle(snap)
    return out


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def verify(pid: int) -> Target:
    """校验进程身份：exe 必须是 rf4_x64.exe，GameAssembly.dll 必须与其同目录，算出文件摘要。"""
    mods = list_modules(pid)
    if not mods:
        raise TargetError(f"PID {pid} 模块列表为空")
    exe = mods[0]["path"]
    if os.path.basename(exe).lower() != PROCESS_NAME:
        raise TargetError("目标不是 rf4_x64.exe，未读取游戏内存")
    assert os.path.basename(exe).lower() == PROCESS_NAME
    asm = [m for m in mods if m["name"].lower() == "gameassembly.dll"]
    if not asm:
        raise TargetError("GameAssembly.dll 尚未加载，请等游戏进入后再试")
    if len(asm) > 1:
        raise TargetError("存在多个 GameAssembly.dll 模块，无法确认读取目标")
    a = asm[0]
    right = os.path.join(os.path.dirname(os.path.abspath(exe)), "GameAssembly.dll")
    if os.path.normcase(os.path.abspath(a["path"])) != os.path.normcase(os.path.abspath(right)):
        raise TargetError("加载的 GameAssembly.dll 不在该游戏 EXE 同目录，未读取内存")
    digest = _sha256(a["path"])
    t = Target(pid=pid, exe_path=exe, assembly_path=a["path"], assembly_base=a["base"],
               assembly_sha256=digest, runtime_verified=(digest == KNOWN_ASSEMBLY_SHA256))
    for m in mods:
        if m["name"].lower() == "unityplayer.dll":
            t.unity_base, t.unity_size = m["base"], m["size"]
    return t
