# -*- coding: utf-8 -*-
"""IL2CPP 运行时布局校验（移植自鲸鱼娘 GameRuntimeLayout.cs）。

思路：内置 game_layout.json 描述 19 个关键类型的 类索引/类名/字段(名+偏移+kind+static)（4.0.25755）。
连上游戏后逐类型对照游戏运行时的类元数据，任何一项对不上就拒绝读取并明确报错。
"""
from __future__ import annotations

import json
import os
import struct

from .mem import ProcessMemory, MemoryError_

from . import paths

DATA_DIR = paths.RF_DATA
PROFILE_PATH = os.path.join(DATA_DIR, "game_layout.json")


class LayoutMismatch(Exception):
    """结构校验失败（类型/字段对不上）。"""


class LayoutNotReady(Exception):
    """元数据还没就绪（游戏未进图 / 加载中）。"""


def load_profile(path: str = PROFILE_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        prof = json.load(f)
    if not prof.get("Types") or len(prof["Types"]) < 15:
        raise LayoutMismatch("内置布局配置无效")
    return prof


class Inspector:
    """在 ProcessMemory 之上提供类元数据读取。"""

    def __init__(self, mem: ProcessMemory):
        self.mem = mem

    def p(self, addr: int) -> int:
        return self.mem.q(addr)

    def i(self, addr: int) -> int:
        return self.mem.i32(addr)

    def text(self, addr: int) -> str:
        if addr == 0:
            raise LayoutNotReady("类型名称元数据尚未就绪")
        return self.mem.cstr_utf8(addr, 256)

    def name(self, klass: int) -> str:
        if klass == 0:
            raise LayoutNotReady("类型元数据尚未就绪")
        return self.text(self.p(klass + 16))

    def namespace(self, klass: int) -> str:
        return self.text(self.p(klass + 24))

    def expect(self, klass: int, name: str, ns: str | None = None):
        if self.name(klass) != name or (ns is not None and self.namespace(klass) != ns):
            raise LayoutMismatch(f"类型不匹配：{name}")

    def fields(self, klass: int) -> list[dict]:
        out: list[dict] = []
        seen = set()
        depth = 0
        while klass != 0 and depth < 16:
            if klass in seen:
                raise LayoutMismatch("类型继承链循环")
            seen.add(klass)
            n = self.mem.u16(klass + 292)
            if n > 512:
                raise LayoutMismatch(f"类型字段数量异常：{self.name(klass)}")
            arr = self.p(klass + 128)
            if n > 0 and arr == 0:
                raise LayoutNotReady(f"字段元数据尚未就绪：{self.name(klass)}")
            if n:
                raw = self.mem.read(arr, n * 32)
                for k in range(n):
                    base = k * 32
                    name_ptr = struct.unpack_from("<q", raw, base)[0]
                    type_ptr = struct.unpack_from("<q", raw, base + 8)[0]
                    off = struct.unpack_from("<i", raw, base + 24)[0]
                    if type_ptr == 0:
                        raise LayoutNotReady("字段类型元数据尚未就绪")
                    tinfo = self.mem.read(type_ptr, 16)
                    out.append({
                        "Name": self.text(name_ptr),
                        "Offset": off,
                        "Kind": tinfo[10],
                        "Static": bool(struct.unpack_from("<H", tinfo, 8)[0] & 0x10),
                    })
            depth += 1
            klass = self.p(klass + 88)
        return out


def validate(mem: ProcessMemory, module_base: int, profile: dict) -> None:
    """对照 profile 校验全部类型（对应 GameRuntimeLayout.Validate）。"""
    ins = Inspector(mem)
    cache = ins.p(module_base + profile["CacheRva"])
    if cache == 0:
        raise LayoutNotReady("类型缓存尚未就绪")
    for t in profile["Types"]:
        idx = t["Index"]
        if idx < 0 or idx > 50000:
            raise LayoutMismatch("类型索引越界")
        klass = ins.p(cache + idx * 8)
        ins.expect(klass, t["Name"], t["Namespace"])
        got = ins.fields(klass)
        want = t["Fields"]
        for w in want:
            hit = [f for f in got if f["Name"] == w["Name"] and f["Offset"] == w["Offset"]
                   and f["Kind"] == w["Kind"] and f["Static"] == bool(w.get("Static"))]
            if len(hit) != 1:
                raise LayoutMismatch(f"字段布局不匹配：{t['Name']}.{w['Name']}")
    if ins.p(module_base + profile["CacheRva"]) != cache:
        raise LayoutNotReady("类型缓存正在变化")


def validate_live_chain(mem: ProcessMemory, module_base: int, profile: dict) -> str:
    """校验现役对象链（GameController→…→Fisher→FishingSet）。返回当前状态描述。"""
    ins = Inspector(mem)
    cache = ins.p(module_base + profile["CacheRva"])
    gc_klass = ins.p(cache + 7297 * 8)          # 4.0.25755: GameController 类索引 7297
    ins.expect(gc_klass, "GameController", "RF4.Client")
    static = ins.p(gc_klass + 184)
    if static == 0:
        raise LayoutNotReady("GameController 静态区尚未就绪")
    gc = ins.p(static)
    if gc == 0:
        return "waiting-scene"          # 还没进图
    ins.expect(ins.p(gc), "GameController", "RF4.Client")
    loader = ins.p(gc + 40)
    if loader == 0:
        return "waiting-scene"
    ins.expect(ins.p(loader), "GameLevelLoader", "RF4.Client")
    scene = ins.p(loader + 112)
    if scene == 0 or ins.name(ins.p(scene)) != "FishingSceneController":
        return "waiting-scene"
    ins.expect(ins.p(scene), "FishingSceneController", "RF4.Client")
    fisher = ins.p(scene + 72)
    if fisher == 0:
        return "waiting-fisher"
    ins.expect(ins.p(fisher), "Fisher", "RF4.Client.FishingScene")
    rig = ins.p(fisher + 224)
    if rig == 0:
        return "waiting-rig"
    k = ins.p(rig)
    ok = False
    for _ in range(12):
        if k == 0:
            break
        if ins.name(k) == "FishingSet":
            ok = True
            break
        k = ins.p(k + 88)
    if not ok:
        raise LayoutMismatch("钓组继承链不匹配：FishingSet")
    rig_type = ins.p(rig + 56)
    if rig_type != 0 and len(ins.name(ins.p(rig_type))) == 0:
        raise LayoutMismatch("钓组类型为空")
    return "ready"
