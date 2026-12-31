# -*- coding: utf-8 -*-
"""自检命令行：连上 rf4_x64 → 校验布局 → 打印每根竿/每条鱼读到的帧。

用法：
    python -m rf4next.cli               # 跑一次
    python -m rf4next.cli --watch 10    # 连续 10 秒每秒一帧
    python -m rf4next.cli --check       # 只做布局校验（不开采样）
    python -m rf4next.cli --diag        # 手持钓竿拉力/承载诊断（读数+报告）
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from . import target as target_mod
from .layout import LayoutMismatch, LayoutNotReady, load_profile, validate, validate_live_chain
from .mem import ProcessMemory
from .probe import FishStateProbe
from .fight import FightReader


def run_once(args) -> int:
    pids = target_mod.find_pids()
    if not pids:
        print("未找到 rf4_x64.exe（游戏没开）。找个有游戏的时候再跑一次即可。")
        return 2
    print(f"找到游戏进程: {pids}")
    t = None
    last_err = None
    for pid in pids:
        try:
            t = target_mod.verify(pid)
            break
        except target_mod.TargetError as e:
            last_err = e
    if t is None:
        print(f"进程校验未通过: {last_err}")
        return 2
    print(f"PID={t.pid}  GameAssembly={t.assembly_path}  base=0x{t.assembly_base:X}")
    print(f"GameAssembly sha256={t.assembly_sha256}  {'=已知版本' if t.runtime_verified else '≠已知版本，走运行时布局校验'}")
    prof = load_profile()
    with ProcessMemory(t.pid) as mem:
        try:
            validate(mem, t.assembly_base, prof)
            print(f"布局校验通过：{len(prof['Types'])} 个类型 / 字段全部对得上")
        except LayoutNotReady as e:
            print(f"布局校验未就绪（游戏还在加载？）: {e}")
            return 1
        except LayoutMismatch as e:
            print(f"布局校验失败（客户端版本对不上，拒绝读取）: {e}")
            return 1
        try:
            st = validate_live_chain(mem, t.assembly_base, prof)
            print(f"对象链状态: {st}")
        except (LayoutNotReady, LayoutMismatch) as e:
            print(f"对象链校验: {e}")
        if args.check:
            return 0
        if args.diag:
            from .gear import GearDiag, report_lines
            probe = FishStateProbe(t, mem=mem, profile=prof)
            d = GearDiag(mem, t.assembly_base, probe).probe(guard=True, strength=85)
            for line in report_lines(d):
                print(line)
            return 0
        probe = FishStateProbe(t, mem=mem, profile=prof)
        fight = FightReader(mem, t.assembly_base)

        def report(frames, state):
            print(f"采样状态: {state}  共 {len(frames)} 根竿上有鱼")
            for f in frames:
                d = f.as_dict()
                if f.actor:
                    fs = fight.read(f.set_address, f.actor)
                    if fs is not None:
                        d["fight"] = fs.as_dict()
                print("   ", json.dumps(d, ensure_ascii=False))

        if args.watch:
            end = time.time() + args.watch
            while time.time() < end:
                frames, state = probe.sample()
                print(f"[{time.strftime('%H:%M:%S')}] {state}  frames={len(frames)}")
                for f in frames:
                    d = f.as_dict()
                    if f.actor:
                        fs = fight.read(f.set_address, f.actor)
                        if fs is not None:
                            d["fight"] = fs.as_dict()
                    print("   ", json.dumps(d, ensure_ascii=False))
                time.sleep(1.0)
        else:
            frames, state = probe.sample()
            report(frames, state)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="rf4next.cli")
    ap.add_argument("--check", action="store_true", help="只做布局校验")
    ap.add_argument("--watch", type=float, default=0, help="连续观察 N 秒")
    ap.add_argument("--diag", action="store_true", help="手持钓竿拉力/承载诊断")
    return run_once(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
