# -*- coding: utf-8 -*-
"""入户补键（C8）：起鱼结算卡片在屏时自动补键 —— 该留的按空格入护，该放的按退格放生。

为什么之前“不生效”：app 里只有菜单和配置，没有轮询、没有弹窗读取、注入层也是 raise 骨架。
本模块把三件事补齐（4.0.25755 实测结构）：

一、读卡片（read_card_state）
    GameController + 32  → UIController                     （25725 在 GC+40，25755 挪到 +32）
    UIController + 160   → List<弹窗>（当前在屏的弹窗对象）  （25725 是 +120，25755 挪到 +160）
    列表里出现类名 RUIGameResultDialog = 起鱼结算卡片（入护/放生）
    RUIGameResultDialog + 184 m_widget  → RUIGameResultWidget
    RUIGameResultWidget + 152 m_footer  → RUIGameResultFooterWidget
    RUIGameResultFooterWidget + 160 m_btnOk → 按钮控件（挂上了 = 入场动画结束，按键才吃）
    偏移全部按 25755 的字段表（layout.Inspector.fields 按字段名核对过）；对象每次逐级校验类名。

二、补键节奏（照原版 diansuo_wengzi._keep_key_tick 的时序，实测卡片只活 0.4~1.8 秒）
    · 卡片出现（且按钮已挂上）后等 0.25s 发第一下，之后每 0.3s 补一次，只在卡片仍在屏时发
    · 6 秒后还没关就降到 1 秒一次，累计 20 发还赖着就停手交给手动
    · 卡片消失 → 立即停、复位
    · 退格（放生）最多补 3 发；3 发用完且卡片赖屏超 8 秒 → 不是鱼卡（礼袋只认空格）→ 改按空格
    · 档位：取“刚才消失的那条搏斗中的鱼”的档位（30 秒内有效），读不到按未知（0）→ 除「全释放」外一律空格
    · 策略/总开关每次现读 cfg（右键菜单改完下一拍生效）

三、发键（inject.OpInjector）：op_c_api_x64.dll 窗口绑定式后台注入，OpKeyDown/OpKeyUp。
"""
from __future__ import annotations

import os
import time

from . import auto_space
from .probe import RVA_GC_CLASS_CACHE, TYPE_CACHE_RVA

# ---- 4.0.25755 弹窗链偏移（字节） ----
GC_UI_FIELD = 32        # GameController.m_ui -> UIController
UI_DIALOG_LIST = 160    # UIController 当前弹窗 List`1
DLG_WIDGET = 184        # RUIGameResultDialog.m_widget
WIDGET_FOOTER = 152     # RUIGameResultWidget.m_footer
FOOTER_BTN_OK = 160     # RUIGameResultFooterWidget.m_btnOk

# ---- 补键时序 ----
FIRST_DELAY_S = 0.25        # 卡片出现 → 第一下
REPEAT_S = 0.30             # 连补间隔
SLOW_AFTER_S = 6.0          # 超过 6 秒降到慢速
SLOW_REPEAT_S = 1.0
MAX_PRESS_TOTAL = 20        # 累计上限（约 6 秒连补）
BS_MAX_PRESS = 3            # 退格最多补 3 发
BS_GIFT_SWITCH_S = 8.0      # 退格用完 + 赖屏超 8s → 当礼袋改空格
GRADE_MEMORY_S = 30.0       # 起鱼档位记忆窗口

from . import paths

_DATA = paths.USER_DATA
LOG_PATH = os.path.join(_DATA, "keep.log")


def log_line(msg: str, path: str | None = None):
    """一行一条，带本地时间；写失败不影响主流程。"""
    try:
        os.makedirs(os.path.dirname(path or LOG_PATH), exist_ok=True)
        with open(path or LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def read_card_state(probe) -> dict:
    """读当前弹窗列表 + 鱼卡按钮链。只在卡片在屏且有 RUIGameResultDialog 时 keep=True。"""
    st = {"up": False, "keep": False, "ready": False, "kind": "", "kinds": [],
          "others": [], "widget": 0, "footer": 0, "btn": 0}
    mem = probe.mem
    try:
        cache = mem.q(probe.image + TYPE_CACHE_RVA)
        if not cache:
            return st
        gc_klass = mem.q(cache + RVA_GC_CLASS_CACHE)
        if not gc_klass or probe._klass_name(gc_klass) != "GameController":
            return st
        static = mem.q(gc_klass + 184)
        gc = mem.q(static) if static else 0
        if not gc:
            return st
        ui = mem.q(gc + GC_UI_FIELD)
        if not ui or probe.class_of(ui) != "UIController":
            return st
        lst = mem.q(ui + UI_DIALOG_LIST)
        if not lst or probe.class_of(lst) != "List`1":
            return st
        n = mem.i32(lst + 24)
        if n < 0 or n > 64:
            return st
        if n == 0:
            return st
        arr = mem.q(lst + 16)
        if not arr:
            return st
        st["up"] = True
        dlg = 0
        for i in range(min(n, 8)):
            obj = mem.q(arr + 32 + 8 * i)
            if not obj:
                continue
            name = probe.class_of(obj)
            if not name:
                continue
            st["kinds"].append(name)
            if not st["kind"]:
                st["kind"] = name
            if auto_space.is_settle_dialog(name):
                if not dlg:
                    dlg = obj
            else:
                st["others"].append(name)
        if not dlg:
            return st
        st["keep"] = True
        w = mem.q(dlg + DLG_WIDGET)
        st["widget"] = w
        if not w or probe.class_of(w) != "RUIGameResultWidget":
            return st
        f = mem.q(w + WIDGET_FOOTER)
        st["footer"] = f
        if not f or probe.class_of(f) != "RUIGameResultFooterWidget":
            return st
        b = mem.q(f + FOOTER_BTN_OK)
        st["btn"] = b
        if b and probe.class_of(b).endswith("Button"):
            st["ready"] = True
        return st
    except Exception:           # 读内存撞上半写对象：当这一拍没卡
        return st


class KeepAuto:
    """入户补键状态机。app 里：主 tick 调 observe(帧, 档位)，50ms 定时器调 poll()。"""

    def __init__(self, probe, injector=None, cfg_get=None, clock=time.perf_counter,
                 log=None, dry: bool = False):
        self.probe = probe
        self.injector = injector
        self._cfg_get = cfg_get or (lambda: {})
        self.clock = clock
        self._log = log or (lambda m: log_line(m))
        self.dry = bool(dry)
        self._pending: list[tuple[float, int]] = []   # (时刻, 档位) 刚消失的搏斗鱼
        self._prev: dict[int, tuple[str, int, int]] = {}   # set -> (fish_id, state, grade)
        self._card_up = False
        self._card_since: float | None = None
        self._card_grade: int = 0
        self._chosen: int | None = None
        self._n = 0
        self._last_press = 0.0
        self._done = False
        self._gift_switched = False
        self._inj_err_logged = False
        self.last_event = ""
        self.last_event_at = 0.0
        self.stats = {"cards": 0, "pressed": 0, "failed": 0, "space": 0, "back": 0}

    # ---------- 档位观察 ----------
    def observe(self, frames, grades):
        """主采样节拍调用：frames=FishFrame 列表，grades 与之对齐（0=未知）。"""
        now = self.clock()
        cur = {}
        for f, g in zip(frames, grades):
            try:
                cur[f.set_address] = (f.fish_id or "", int(f.state or 0), int(g or 0))
            except Exception:
                continue
        for addr, (fid, state, g) in self._prev.items():
            now_rec = cur.get(addr)
            if now_rec is None or now_rec[0] != fid:
                if state == 2:            # 搏斗中的鱼离场 = 被抄上来/脱钩，先记候选档位
                    self._pending.append((now, g))
        self._prev = cur
        self._pending = [(t, g) for t, g in self._pending if now - t <= GRADE_MEMORY_S][-8:]

    def _take_grade(self, now: float) -> int:
        self._pending = [(t, g) for t, g in self._pending if now - t <= GRADE_MEMORY_S]
        if not self._pending:
            return 0
        g = self._pending[-1][1]
        self._pending.clear()
        return int(g or 0)

    # ---------- 主轮询 ----------
    def _reset_card(self):
        self._card_up = False
        self._card_since = None
        self._chosen = None
        self._n = 0
        self._last_press = 0.0
        self._done = False
        self._gift_switched = False
        self._card_grade = 0

    def _event(self, msg: str):
        self.last_event = msg
        self.last_event_at = time.time()
        self._log(msg)

    def _cfg(self) -> dict:
        try:
            return self._cfg_get() or {}
        except Exception:
            return {}

    def poll(self):
        """一拍（50ms 档）。返回 (vk, ok) 当这一拍发了键，否则 None。"""
        now = self.clock()
        st = read_card_state(self.probe)
        if not st["keep"]:
            if self._card_up and self._n:
                self._event("卡片消失，结束（共补 %d 次）" % self._n)
            if self._card_up:
                self._reset_card()
            return None

        if not self._card_up:
            self._card_up = True
            self._card_since = now
            self._card_grade = self._take_grade(now)
            self._chosen = None
            self._n = 0
            self._done = False
            self._gift_switched = False
            self.stats["cards"] += 1
        if self._done or self._card_since is None:
            return None
        cfg = self._cfg()
        if not cfg.get("auto_space_enabled", True):
            return None
        # 按钮还没挂上（入场动画没完）不按键：此刻游戏不吃键，白按还会打乱节奏
        if not st["ready"]:
            return None
        # 首次发键要等 0.25s（卡片刚弹出那一帧游戏 UI 还没就绪）
        if self._chosen is None:
            if now - self._card_since < FIRST_DELAY_S:
                return None
            policy = auto_space.keep_policy_of(cfg)
            vk, keep, g, why = auto_space.choose_key(policy, self._card_grade)
            self._chosen = vk
            self._event("卡片出现：档=%d 策略=%s → %s" % (
                g, auto_space.policy_label(policy), "空格入护" if keep else "退格放生"))
        else:
            elapsed = now - self._card_since
            # 退格发满 3 次卡片还赖着（超 8s）→ 不是鱼卡，是只认空格的礼袋，改空格
            if (self._chosen == auto_space.VK_BACK and not self._gift_switched
                    and self._n >= BS_MAX_PRESS and elapsed >= BS_GIFT_SWITCH_S):
                self._chosen = auto_space.VK_SPACE
                self._gift_switched = True
                self._n = 0
                self._event("退格 %d 次卡片还赖着 → 这不是鱼卡，改空格入护" % BS_MAX_PRESS)
                # 重新计首拍间隔
                self._last_press = now - REPEAT_S
            if self._n >= MAX_PRESS_TOTAL:
                self._done = True
                self._event("补键 %d 次卡片仍不关，停手交给手动" % self._n)
                return None
            interval = REPEAT_S if elapsed < SLOW_AFTER_S else SLOW_REPEAT_S
            if now - self._last_press < interval:
                return None
        # ---- 发键 ----
        vk = int(self._chosen)
        self._n += 1
        self._last_press = now
        ok = False
        if self.dry:
            ok = True
        elif self.injector is None:
            if not self._inj_err_logged:
                self._inj_err_logged = True
                self._event("注入层未初始化，发不出键")
            self._done = True
            return None
        elif not getattr(self.injector, "available", True):
            if not self._inj_err_logged:
                self._inj_err_logged = True
                self._event("注入层不可用，发不出键：%s" % getattr(self.injector, "error", ""))
            self._done = True
            return None
        else:
            try:
                ok = bool(self.injector.press_key(vk, hold_ms=30))
            except Exception as e:
                ok = False
                self._event("注入层异常：%s" % e)
                self._done = True
                return None
        if ok:
            self.stats["pressed"] += 1
            if vk == auto_space.VK_SPACE:
                self.stats["space"] += 1
            else:
                self.stats["back"] += 1
            if self._n == 1 or self._n % 5 == 0:
                self._event("第 %d 次，%s（卡片档=%d）" % (
                    self._n, "空格入护" if vk == auto_space.VK_SPACE else "退格放生", self._card_grade))
        else:
            self.stats["failed"] += 1
            self._event("按键没发出去（第 %d 次，vk=0x%02X，%s）" % (
                self._n, vk, getattr(self.injector, "error", "")))
        return vk, ok


# ---------- 命令行自测 ----------
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="rf4next.keepauto")
    ap.add_argument("--watch", type=float, default=0, help="观察秒数（0=一直跑）")
    ap.add_argument("--dry", action="store_true", help="只判卡不发键")
    ap.add_argument("--policy", type=int, default=None, help="临时覆盖留鱼策略 0..5（只在本次进程内）")
    ap.add_argument("--log", default=LOG_PATH)
    args = ap.parse_args(argv)

    from . import target as target_mod
    from .fight import FightReader
    from .inject import OpInjector
    from .mem import ProcessMemory
    from .probe import FishStateProbe

    pids = target_mod.find_pids()
    if not pids:
        print("没找到 rf4_x64.exe")
        return 2
    t = target_mod.verify(pids[0])
    mem = ProcessMemory(t.pid)
    probe = FishStateProbe(t, mem=mem)
    fight = FightReader(mem, t.assembly_base)
    inj = OpInjector(t.pid)
    print("注入层:", "已绑定 hwnd=0x%X" % inj.hwnd if inj.available else ("不可用：" + inj.error))
    if args.policy is not None:
        from . import auto_space
        cfg_get = lambda: {"auto_space_enabled": True, "keep_policy": args.policy}
    else:
        cfg_get = lambda: {"auto_space_enabled": True, "keep_policy": 0}
    log = lambda m: (log_line(m, args.log), print(time.strftime("%H:%M:%S"), m, flush=True))
    ka = KeepAuto(probe, injector=None if args.dry else inj, cfg_get=cfg_get, log=log, dry=args.dry)
    t0 = time.time()
    last_obs = 0.0
    try:
        while not args.watch or time.time() - t0 < args.watch:
            now = time.time()
            if now - last_obs >= 0.25:
                last_obs = now
                frames, _state = probe.sample()
                grades = []
                for f in frames:
                    g = 0
                    if f.actor:
                        try:
                            fs = fight.read(f.set_address, f.actor)
                            if fs is not None and fs.weight_g:
                                from . import species as sp
                                r = sp.resolve_display(fs.species_id)
                                g = sp.grade_of(fs.species_id, fs.weight_g, r["name"])
                        except Exception:
                            g = 0
                    grades.append(g)
                ka.observe(frames, grades)
            ka.poll()
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    finally:
        print("统计:", ka.stats)
        inj.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
