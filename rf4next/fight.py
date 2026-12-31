# -*- coding: utf-8 -*-
"""上钩鱼详情（移植自鲸鱼娘 GameActivityReader.ReadFightSample / ReadBiteDetailsV2 / ReadFightLoadV2）。

在 FishStateProbe 找到 Fish 对象之后，从同一批对象上读出卡片要显示的业务字段（4.0.25755）：
    bite = Fish+64      （上钩对象，类名 JIIJIJIJIJIII…）
    info = bite+56      （上钩鱼数据对象，类名 JIJIIIII…）
    info+56  : 16 字节 GUID（与探针帧里的 GUID 必须一致）
    info+40  : 品质原始值 1..4 → 档位（1→8 不达标? 见 GRADE_MAP）
    info+112 : 鱼种 key（IL2CPP String，kind 14）→ 类名需为 "String"
    info+80  : 重量（整数克；bite+136 的 float 在 25755 不是重量）
    info+40  : 1 未达标 / 2 达标 / 3 星鱼★ / 4 蓝冠◆
    set+536  : 拉力对象（类名 IJJIIJIII…），+28 为 float 牛顿 → /9.81 = kgf
每一步都先核对类名 / 字段布局（字段名:偏移:kind），不对就放弃该字段而不是读错值。
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field

from .layout import LayoutMismatch
from .mem import MemoryError_

# 4.0.25755：info+40 原值直接对应品级（1 未达标 / 2 达标 / 3 星鱼★ / 4 蓝冠◆）
GRADE_MAP = {1: 1, 2: 2, 3: 3, 4: 4}
GRADE_LABEL = {0: "未知", 1: "不达标", 2: "达标", 3: "稀有★", 4: "超级稀有◆"}

BITE_CLASS = "JIIJIJIJIJIIIJJJJIJJIIJJJIIJJJIJJJJJIIIIJIJJIJJ"
INFO_CLASS = "JIJIIIIIIJIJIJIJIJIIIIJJJIJIIJIJJJJIIIIIIIJIJJJ"
LOAD_CLASS = "IJJIIJIIIJJJIIIJJJIJIJJJIIIJIJIIIIJIIJIIJIIIJIJ"

# (字段名, 偏移, kind) —— 25755
F_BITE_56 = ("JJIJJIIIIJJIIJIIJJIIJIIIJJIIJJIIJIIIIIJIIIIIIIJ", 56, 18)
F_GUID_56 = ("JIJIIJJJJIJIIIIJIIIJJJIJJJIJJJJIJJJIJJJIJIIIJIJ", 56, 17)
F_SPECIES_112 = ("IIJIIIJIIJJJIJIJIJJJIIIIJIJJJIIJIJJIIJIIIIJIJJI", 112, 14)
F_INFO_136 = ("JJIJIJJIIJIJIJJIJJIIJJIJJIIIJJIIJJJIJJIJJJJIIJI", 136, 12)
F_GRADE_40 = ("JIIIJJJIIIIJIJJIIJJJJJIIJIIJJJJJJJIIJIJJJJJIIII", 40, 17)
F_WEIGHT_136 = ("IIJIJIIJJIIIIIJJJIJIJJIJIIIJJJJJIJIJIIIJIIJIJIJ", 136, 12)
# 25755 真正重量 = info+80 整数克（bite+136 那个 float 不是重量：同池鱼几乎一模一样且随时间漂）
F_WEIGHT_80 = ("JJIIIIJIJJJIJJIIJIJJIIJIIIIJIJJJIJIJIIJJJJIJJIJ", 80, 8)
F_LOAD_536 = ("JJJIJJJIJIIIIJIIIJIIIIJJIIIIJIJIIIJJIJJIIJIJJII", 536, 18)
F_LOAD_28 = ("JJJJJIJJJJJIJJIJIIJIIIJIJIJJJJIIJIJJJJJJJIJJJIJ", 28, 12)


@dataclass
class FightSample:
    fish_id: str = ""
    state_flags: int = 0
    has_bound_actor: bool = False
    load_kgf: float | None = None
    has_verified_load: bool = False
    grade: int = 0
    weight_g: int | None = None
    species_id: str | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def is_fighting(self) -> bool:
        return bool(self.state_flags) or self.has_bound_actor

    @property
    def grade_label(self) -> str:
        return GRADE_LABEL.get(self.grade, "未知")

    def as_dict(self) -> dict:
        return {
            "fish_id": self.fish_id,
            "fighting": self.is_fighting,
            "load_kgf": None if self.load_kgf is None else round(self.load_kgf, 3),
            "grade": self.grade, "grade_label": self.grade_label,
            "weight_g": self.weight_g, "species_id": self.species_id,
            "errors": self.errors,
        }


class FightReader:
    def __init__(self, mem, image: int):
        self.mem = mem
        self.image = image
        self._checked: set[str] = set()
        self._cache_class: dict[int, str] = {}

    # ---- 类型/字段校验 ----
    def class_of(self, obj: int) -> str:
        if obj <= 0:
            return ""
        try:
            klass = self.mem.q(obj)
        except MemoryError_:
            return ""
        return self.class_name(klass)

    def class_name(self, klass: int) -> str:
        if klass in self._cache_class:
            return self._cache_class[klass]
        try:
            nm = self.mem.cstr_utf8(self.mem.q(klass + 16), 128)
        except MemoryError_:
            nm = ""
        self._cache_class[klass] = nm
        return nm

    def expect_obj(self, obj: int, name: str):
        got = self.class_of(obj)
        if got != name:
            raise LayoutMismatch(f"期望 {name}，实际 {got!r}")

    def base_class(self, obj: int, expected: str) -> int:
        klass = self.mem.q(obj)
        for _ in range(12):
            if klass < 65536:
                break
            if self.class_name(klass) == expected:
                return klass
            klass = self.mem.q(klass + 88)
        raise LayoutMismatch(f"继承链不匹配：{expected}")

    def check_field(self, klass: int, fname: str, offset: int, kind: int):
        key = f"{klass:X}:{fname}:{offset}:{kind}"
        if key in self._checked:
            return
        seen = set()
        for _ in range(12):
            if klass < 65536 or klass in seen:
                break
            seen.add(klass)
            try:
                n = self.mem.u16(klass + 292)
            except MemoryError_:
                break
            if 1 <= n <= 512:
                arr = self.mem.q(klass + 128)
                for i in range(n):
                    base = arr + i * 32
                    if self.mem.cstr_utf8(self.mem.q(base), 128) != fname:
                        continue
                    tptr = self.mem.q(base + 8)
                    tinfo = self.mem.read(tptr, 16)
                    off = self.mem.i32(base + 24)
                    if off != offset or tinfo[10] != kind or bool(struct.unpack_from("<H", tinfo, 8)[0] & 0x10):
                        raise LayoutMismatch(f"字段布局未通过：{fname}")
                    self._checked.add(key)
                    return
            klass = self.mem.q(klass + 88)
        raise LayoutMismatch(f"字段布局未通过：{fname}")

    # ---- 业务 ----
    def read(self, set_addr: int, actor: int) -> FightSample | None:
        s = FightSample()
        try:
            return self._read(set_addr, actor, s)
        except (MemoryError_, LayoutMismatch) as e:
            s.errors.append(str(e))
            return s if s.fish_id else None

    def _read(self, set_addr: int, actor: int, s: FightSample) -> FightSample | None:
        if actor == 0:
            return None
        if self.class_of(actor) != "Fish":
            return None
        state = self.mem.i32(actor + 236)
        bite = self.mem.q(actor + 64)
        owner = self.mem.q(actor + 160)
        if owner != set_addr:
            owner = self.mem.q(actor + 216)
        if owner != set_addr or bite == 0:
            return None
        self.expect_obj(bite, BITE_CLASS)
        bk = self.mem.q(bite)
        self.check_field(bk, *F_BITE_56)
        info = self.mem.q(bite + 56)
        if info == 0:
            s.errors.append("上钩鱼数据尚未就绪")
            return s
        self.expect_obj(info, INFO_CLASS)
        ik = self.mem.q(info)
        self.check_field(ik, *F_GUID_56)
        self.check_field(ik, *F_SPECIES_112)
        gid = self.mem.read(info + 56, 16).hex()
        if set(gid) == {"0"}:
            s.errors.append("上钩鱼标识尚未就绪")
            return s
        s.fish_id = gid
        s.state_flags = 1 if state == 2 else 0
        s.has_bound_actor = state == 2
        self._read_load(set_addr, s)
        if s.is_fighting:
            self._read_details(bite, ik, s)
        # 二次一致性校验
        owner2 = self.mem.q(actor + 160)
        if owner2 != set_addr:
            owner2 = self.mem.q(actor + 216)
        if (owner2 != set_addr or self.mem.q(actor + 64) != bite or self.mem.q(bite + 56) != info
                or self.mem.i32(actor + 236) != state or self.mem.read(info + 56, 16).hex() != gid):
            s.errors.append("上钩鱼对象正在变化")
            return None
        return s

    def _read_load(self, set_addr: int, s: FightSample):
        """25755: set+536 = 拉力对象，+28 float 牛顿 → /9.81 = kgf。"""
        try:
            sk = self.base_class(set_addr, "RodRigFishingSet")
            self.check_field(sk, *F_LOAD_536)
            obj = self.mem.q(set_addr + 536)
            if obj:
                self.expect_obj(obj, LOAD_CLASS)
                ok = self.mem.q(obj)
                self.check_field(ok, *F_LOAD_28)
                n = self.mem.f32(obj + 28)
                kg = n / 9.81
                if math.isfinite(kg) and 0 <= kg <= 100000 and self.mem.q(set_addr + 536) == obj:
                    s.load_kgf = kg
                    s.has_verified_load = True
        except (MemoryError_, LayoutMismatch) as e:
            s.errors.append(f"拉力: {e}")

    def _read_details(self, bite: int, info_class: int, s: FightSample):
        try:
            self.check_field(info_class, *F_GRADE_40)
            q = self.mem.i32(self.mem.q(bite + 56) + 40)
            if 1 <= q <= 4:
                s.grade = GRADE_MAP.get(q, 0)
        except (MemoryError_, LayoutMismatch) as e:
            s.errors.append(f"档位: {e}")
        try:
            info = self.mem.q(bite + 56)
            self.check_field(self.mem.q(info), *F_WEIGHT_80)
            g = self.mem.i32(info + 80)
            if 0 < g <= 200000000:
                s.weight_g = int(g)
        except (MemoryError_, LayoutMismatch) as e:
            s.errors.append(f"重量: {e}")
        try:
            info = self.mem.q(bite + 56)
            sp = self.mem.q(info + 112)
            if sp:
                self.expect_obj(sp, "String")
                n = self.mem.i32(sp + 16)
                if 1 <= n <= 96:
                    txt = self.mem.read(sp + 20, n * 2).decode("utf-16-le", "replace")
                    if self.mem.q(info + 112) == sp:
                        s.species_id = txt
        except (MemoryError_, LayoutMismatch) as e:
            s.errors.append(f"鱼种: {e}")
