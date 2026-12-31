# -*- coding: utf-8 -*-
"""点锁测试：配置/纯函数 + inject.wheel + LockReader(25755) + 双档回差引擎（全模拟，不连游戏）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rf4next import diansuo as D
from rf4next.inject import OpInjector
from rf4next.lockio import LockSample


class FakeClock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t

    def step(self, dt):
        self.t += dt


class FakeInj:
    def __init__(self, ok=True):
        self.calls = []
        self.ok = ok
        self.available = True
        self.error = ""
        self.hwnd = 0

    def wheel(self, delta):
        self.calls.append(int(delta))
        if not self.ok:
            self.error = "fake-fail"
        return self.ok


def samp(gear, load, lmax=200.0, unit=32.688834, fighting=True, fish="f1", valid=True, err="",
         saddr=0x1000, reel=0x2000, transient=False):
    return LockSample(valid=valid, error=err, gear=gear, step_raw=(gear - 1 if gear else None),
                      load_kgf=load, line_max_kgf=lmax,
                      den_n=(lmax * 9.81 if lmax else None), unit_force=unit,
                      fighting=fighting, fish_id=fish if fighting else "",
                      set_addr=saddr, reel_addr=reel, transient=transient)


def cfg_on(unlock=90.0, gmax=29, restore=29):
    return lambda: {"diansuo_enabled": True, "diansuo_unlock_pct": unlock,
                    "diansuo_gear_max": gmax, "diansuo_restore_gear": restore}


# ---------------- 纯函数与配置 ----------------
def test_config_from_clamps():
    c = D.config_from({})
    assert c.enabled is False and c.unlock_pct == 85.0 and c.gear_max == 29 and c.restore_gear == 29
    c = D.config_from({"diansuo_enabled": True, "diansuo_unlock_pct": 150, "diansuo_gear_max": 99,
                       "diansuo_restore_gear": 0})
    assert c.enabled and c.unlock_pct == 100.0 and c.gear_max == 29 and c.restore_gear == 1


def test_decide_deadband():
    cfg = D.DiansuoConfig()
    st = D.DiansuoState(gear=10)
    assert D.decide(8.5, 10.0, st, cfg, 100.0) == (10, "hold")
    assert D.decide(9.2, 10.0, st, cfg, 100.0) == (9, "over:松一档")
    assert D.decide(7.5, 10.0, st, cfg, 100.0) == (11, "under:紧一档")
    st2 = D.DiansuoState(gear=29)
    assert D.decide(1.0, 10.0, st2, cfg, 100.0) == (29, "under:紧一档")


# ---------------- 物理过程模拟器 ----------------
class Sim:
    """50ms 一拍模拟：引擎读当前物理档发滚轮 → 物理档位移到下一拍被回读。"""

    def __init__(self, cfg=None, unit=32.688834, lmax=200.0, g=20, load=20.0):
        self.clock = FakeClock()
        self.inj = FakeInj()
        self.logs = []
        self.cfg_dict = {"diansuo_enabled": True, "diansuo_unlock_pct": 90.0,
                         "diansuo_gear_max": 29, "diansuo_restore_gear": 29}
        if cfg:
            self.cfg_dict.update(cfg)
        self.eng = D.DiansuoEngine(injector=self.inj, cfg_get=lambda: dict(self.cfg_dict),
                                   clock=self.clock, log=self.logs.append, dry=False,
                                   on_auto_off=self._on_auto_off)
        self._auto_off_count = 0
        self.g = g
        self.lmax = lmax
        self.unit = unit
        self.load = load
        self.fighting = True
        self.fish = "f1"
        self.saddr = 0x1000
        self.reel = 0x2000
        self.apply_wheels = True
        self._calls_seen = 0
        self.max_g_seen = g
        self.min_g_seen = g

    def _on_auto_off(self):
        self.cfg_dict["diansuo_enabled"] = False
        self._auto_off_count += 1

    def tick(self, dt=0.05, load=None, g=None, fighting=None, apply=None):
        if load is not None:
            self.load = load
        if g is not None:
            self.g = g
        if fighting is not None:
            self.fighting = fighting
        self.clock.step(dt)
        s = samp(self.g, self.load, lmax=self.lmax, unit=self.unit,
                 fighting=self.fighting, fish=self.fish, saddr=self.saddr, reel=self.reel)
        self.eng.tick(sample=s)
        do_apply = self.apply_wheels if apply is None else apply
        if do_apply:
            n_new = 0
            while self._calls_seen < len(self.inj.calls):
                self.g = max(1, min(30, self.g + self.inj.calls[self._calls_seen]))
                self._calls_seen += 1
                n_new += 1
            # 模拟批量发送的真实耗时（每格间隔 15ms 对应 inject.wheel）
            if n_new > 1:
                self.clock.step(0.015 * (n_new - 1))
        else:
            self._calls_seen = len(self.inj.calls)
        self.max_g_seen = max(self.max_g_seen, self.g)
        self.min_g_seen = min(self.min_g_seen, self.g)
        return self.eng.phase

    def engage(self, max_ticks=40):
        for _ in range(max_ticks):
            self.tick()
            if self.eng.phase == "active":
                return True
        raise AssertionError("未在限定拍数内接手：%s %s" % (self.eng.phase, self.logs))


# ---------------- 自动 S / H 与双档回差引擎 ----------------
def test_auto_S_and_H_from_diansuo_examples():
    eng = D.DiansuoEngine(cfg_get=cfg_on(gmax=29))
    eng._s_hist.clear(); eng._den_hist.clear()
    _, s22, h23 = eng._compute_targets(samp(23, 10, lmax=80.271882, unit=32.688834), eng._cfg())
    assert (s22, h23) == (22, 23), (s22, h23)

    eng._s_hist.clear(); eng._den_hist.clear()
    _, s29, h30 = eng._compute_targets(samp(30, 10, lmax=200.0, unit=32.688834), eng._cfg())
    assert (s29, h30) == (29, 30), (s29, h30)

    eng._s_hist.clear(); eng._den_hist.clear()
    _, s19, h20 = eng._compute_targets(samp(20, 10, lmax=205.0, unit=98.0665), eng._cfg())
    assert (s19, h20) == (19, 20), (s19, h20)

    eng._s_hist.clear(); eng._den_hist.clear()
    _, _, h_cap = eng._compute_targets(samp(23, 10, lmax=200.0, unit=32.688834),
                                       D.config_from({"diansuo_gear_max": 23}))
    assert h_cap <= 23, h_cap

    eng._s_hist.clear(); eng._den_hist.clear()
    _, _, h_noun = eng._compute_targets(samp(30, 10, lmax=200.0, unit=None), eng._cfg())
    assert h_noun <= 29, h_noun


def test_engine_30_lock_and_29_hysteresis_full_cycle():
    sim = Sim(lmax=200.0, unit=32.688834, g=20, load=40.0)  # S=29 H=30
    sim.engage()
    assert sim.eng._pre_gear == 20
    for _ in range(100):
        sim.tick(load=40.0)
    assert sim.g == 30 and sim.eng._ds_mode == "hold_high", (sim.g, sim.logs[-5:])
    for _ in range(20):
        sim.tick(load=40.0)
    assert sim.g == 30

    # 91% 触发降到 29；落在 87.5%（85~90 回差带内）→ 停住 29 不继续降也不回 30
    for _ in range(40):
        sim.tick(load=(182.0 if sim.g >= 30 else 175.0))
    assert sim.g == 29 and sim.eng._ds_mode == "relief", (sim.g, sim.logs[-6:])
    for _ in range(30):
        sim.tick(load=175.0)
    assert sim.g == 29

    # 掉到 80%（<85%）：0.30s 未满 0.35s 保持时间仍停 29；保持满后升回 30 锁死
    for _ in range(6):
        sim.tick(load=160.0)
    assert sim.g == 29, (sim.g, sim.logs[-4:])
    for _ in range(20):
        sim.tick(load=160.0)
    assert sim.g == 30 and sim.eng._ds_mode == "hold_high", (sim.g, sim.logs[-6:])


def test_engine_23_22_hysteresis_never_locks_30():
    lmax = 80.271882
    sim = Sim(lmax=lmax, unit=32.688834, g=23, load=20.0)   # S=22 H=23
    sim.engage()
    for _ in range(40):
        sim.tick(load=20.0)
    assert sim.g == 23 and sim.max_g_seen <= 23, (sim.g, sim.max_g_seen)

    for _ in range(40):
        sim.tick(load=(0.92 * lmax if sim.g >= 23 else 0.87 * lmax))
    assert sim.g == 22 and sim.max_g_seen <= 23, (sim.g, sim.logs[-6:])
    for _ in range(25):
        sim.tick(load=0.80 * lmax)
    assert sim.g == 23 and sim.eng._ds_mode == "hold_high", (sim.g, sim.logs[-6:])


def test_engine_overpressure_keeps_loosening_below_S_and_floor_1():
    lmax = 80.271882
    sim = Sim(lmax=lmax, unit=32.688834, g=23, load=20.0)
    sim.engage()
    for _ in range(100):
        sim.tick(load=(0.95 * lmax if sim.g > 18 else 0.70 * lmax))
    assert sim.g <= 18 and sim.min_g_seen < 22 and sim.eng.phase == "active", (sim.g, sim.logs[-6:])

    for _ in range(200):
        sim.tick(load=2.0 * lmax)
    assert sim.g == 1 and sim.min_g_seen == 1 and sim.eng.phase == "active", (sim.g, sim.logs[-6:])


def test_engine_restores_pre_engage_gear_not_fixed_29():
    sim = Sim(cfg={"diansuo_restore_gear": 29}, lmax=200.0, unit=32.688834, g=7, load=10.0)
    sim.engage()
    assert sim.eng._pre_gear == 7
    for _ in range(50):
        sim.tick(load=10.0)
    assert sim.g > 7
    for _ in range(300):
        sim.tick(fighting=False, load=0.0)
        if sim.eng.phase == "off":
            break
    assert sim.eng.phase == "off" and sim.g == 7, (sim.eng.phase, sim.g, sim.logs[-8:])
    assert sim.cfg_dict["diansuo_enabled"] is False and sim._auto_off_count >= 1
    assert any("回到点锁前 7 档" in m for m in sim.logs), sim.logs

    # 跨度 30→1：接手前 1 档，点锁顶上 30 后关点锁 → 完整走回 1 档不误报步数超限
    sim2 = Sim(lmax=200.0, unit=32.688834, g=1, load=5.0)
    sim2.engage()
    for _ in range(140):
        sim2.tick(load=5.0)
    assert sim2.g == 30, (sim2.g, sim2.logs[-4:])
    sim2.cfg_dict["diansuo_enabled"] = False
    for _ in range(300):
        sim2.tick(load=5.0)
        if sim2.eng.phase == "off":
            break
    assert sim2.eng.phase == "off" and sim2.g == 1, (sim2.eng.phase, sim2.g, sim2.logs[-6:])


def test_engine_manual_wheel_yield_and_resume():
    sim = Sim(lmax=200.0, unit=32.688834, g=15, load=10.0)
    sim.engage()
    for _ in range(80):
        sim.tick(load=10.0)
        if sim.eng.pending is None and sim.g == 30:
            break
    assert sim.eng.pending is None and sim.g == 30
    n_calls = len(sim.inj.calls)
    for i in range(8):
        sim.g = 30 - min(12, i * 3)
        sim.tick(load=10.0, apply=False)
    assert len(sim.inj.calls) == n_calls and sim.eng.phase == "active", (sim.inj.calls, n_calls, sim.logs[-5:])
    for _ in range(30):
        sim.tick(load=10.0)
    assert len(sim.inj.calls) > n_calls and sim.g > 18 and sim.eng.phase == "active"


def test_engine_overpressure_aborts_pending_tighten_and_fast_relief_retry():
    sim = Sim(lmax=200.0, unit=32.688834, g=10, load=10.0)
    sim.engage()
    for _ in range(10):
        sim.tick(load=10.0, apply=False)
        if sim.eng.pending is not None and sim.eng.pending["delta"] > 0:
            break
    assert sim.eng.pending is not None and sim.eng.pending["delta"] > 0
    # 紧档还没落地时拉力飙到 92.5% → 撤紧档立刻改发松档
    sim.tick(load=185.0, apply=False)
    assert sim.inj.calls[-1] == -1 and sim.eng.pending is not None and sim.eng.pending["delta"] == -1
    # 松档也 0 响应：约 0.25s 超时重评估补松，不停手
    n_loose_before = sum(1 for c in sim.inj.calls if c < 0)
    for _ in range(8):
        sim.tick(load=185.0, apply=False)
    n_loose_after = sum(1 for c in sim.inj.calls if c < 0)
    assert n_loose_after > n_loose_before and sim.eng.phase == "active", (n_loose_before, n_loose_after, sim.logs[-5:])
    for _ in range(80):
        sim.tick(load=185.0, apply=False)
        if sim.eng.phase == "paused":
            break
    assert sim.eng.phase == "paused" and any("零响应" in m for m in sim.logs)


def test_engine_multi_rod_switch_recomputes_high_target_and_transient_guard():
    # 竿 1 手动开着，玩家切到竿 2：自动关闭、不继续拨新竿的摩擦
    sim = Sim(lmax=80.271882, unit=32.688834, g=23, load=10.0)
    sim.engage()
    sim.saddr, sim.reel = 0x9000, 0x9001
    sim.lmax, sim.unit = 200.0, 32.688834
    for _ in range(20):
        sim.tick(load=5.0)
    assert sim.eng.phase == "off" and sim.cfg_dict["diansuo_enabled"] is False, (sim.eng.phase, sim.logs[-5:])
    assert sim.g == 23   # 新竿的档位没被点锁乱动

    # 用户下次手动按 F5 开启：立即在竿 2 上接手，按新钓组重算 S=29/H=30
    sim.cfg_dict["diansuo_enabled"] = True
    sim.tick(load=5.0)
    assert sim.eng.phase == "active" and sim.eng._pre_gear == 23
    for _ in range(100):
        sim.tick(load=5.0)
    assert sim.g == 30, (sim.g, sim.logs[-6:])

    sim._manual_hold_until = 0.0
    for _ in range(5):
        sim.eng.clock.step(0.05)
        sim.eng.tick(sample=LockSample(valid=False, transient=True, error="过渡"))
    assert sim.eng.phase == "active"
    sim.eng.tick(sample=LockSample(valid=False, error="布局不符"))
    assert sim.eng.phase == "paused"


def test_manual_mode_watching_immediate_and_timeout_auto_off():
    clock = FakeClock()
    state = {"diansuo_enabled": True, "diansuo_unlock_pct": 90.0, "diansuo_gear_max": 29}
    eng = D.DiansuoEngine(cfg_get=lambda: dict(state), clock=clock,
                         on_auto_off=lambda: state.__setitem__("diansuo_enabled", False))
    # 手动开启当拍读到钓组就立即接手（哪怕 fighting 暂时 False，玩家中鱼瞬间提前按 F5 也能开）
    eng.tick(sample=samp(18, 2.0, fighting=False))
    assert eng.phase == "active" and eng._pre_gear == 18

    # 手动开启但一直读不到钓组：2 秒后自动取消并把开关关掉
    state2 = {"diansuo_enabled": True, "diansuo_unlock_pct": 90.0, "diansuo_gear_max": 29}
    eng2 = D.DiansuoEngine(cfg_get=lambda: dict(state2), clock=FakeClock(),
                          on_auto_off=lambda: state2.__setitem__("diansuo_enabled", False))
    eng2.clock = FakeClock()
    for _ in range(45):   # 45 * 0.05 = 2.25s
        eng2.clock.step(0.05)
        eng2.tick(sample=LockSample(valid=False, error="读不到"))
    assert eng2.phase == "off" and state2["diansuo_enabled"] is False, (eng2.phase, state2, eng2.logs if hasattr(eng2,'logs') else eng2.last_event)


def test_manual_on_fish_leave_auto_close_never_reopens_until_next_F5():
    sim = Sim(lmax=200.0, unit=32.688834, g=12, load=10.0)
    sim.engage()
    for _ in range(30):
        sim.tick(load=10.0)
    assert sim.g > 12

    # 鱼短暂状态闪烁（0.15s 内又恢复搏斗，低于 0.2s 宽限）不应误判鱼离开
    for _ in range(3):
        sim.tick(load=10.0, fighting=False)
    assert sim.eng.phase == "active"
    sim.tick(load=10.0, fighting=True)
    assert sim.eng.phase == "active" and sim.eng._fish_gone_since is None

    # 真鱼入库/鱼离开：超过 0.2s 宽限 → 复位到点锁前 12 档并自动关闭开关
    for _ in range(300):
        sim.tick(load=0.0, fighting=False)
        if sim.eng.phase == "off":
            break
    assert sim.eng.phase == "off" and sim.g == 12 and sim.cfg_dict["diansuo_enabled"] is False, (sim.eng.phase, sim.g, sim.logs[-6:])

    # 自动关闭后，下一条鱼又上钩（fighting=True）点锁也绝不自动开
    for _ in range(50):
        sim.tick(load=15.0, fighting=True)
    assert sim.eng.phase == "off" and sim.cfg_dict["diansuo_enabled"] is False

    # 玩家下次自己按 F5：立即在新档位（比如 15 档）接手，并记 15 为新的复位目标
    sim.g = 15
    sim.cfg_dict["diansuo_enabled"] = True
    sim.tick(load=15.0, fighting=True)
    assert sim.eng.phase == "active" and sim.eng._pre_gear == 15


def test_engine_stopping_does_not_touch_other_rod():
    sim = Sim(cfg={"diansuo_restore_gear": 14}, g=10, load=10.0)
    sim.engage()
    sim.eng.tick(sample=samp(10, 0.0, fighting=False, saddr=sim.saddr, reel=sim.reel))
    if sim.eng.phase != "stopping":
        sim.eng._begin_stop("测试", sim.eng._cfg())
    n = len(sim.inj.calls)
    sim.eng.tick(sample=samp(5, 0.0, fighting=False, saddr=0x9999, reel=0x8888))
    assert sim.eng.phase == "off" and len(sim.inj.calls) == n and sim.cfg_dict["diansuo_enabled"] is False


def test_F5_refuses_enable_without_spinner_rod_offscreen():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from rf4next import app as A, config as real_config
    app = QApplication.instance() or QApplication([])
    win = A.RadarWindow()

    fake_store = {"diansuo_enabled": False}
    orig_update = A.config.update
    def fake_update(**kw):
        fake_store.update(kw)
        win.cfg = dict(win.cfg, **kw)
        return dict(win.cfg)
    A.config.update = fake_update
    try:
        class FakeMem:
            def __init__(self, fset, reel): self.fset, self.reel = fset, reel
            def q(self, a):
                if a == 0x10000 + 224: return self.fset
                if a and a == self.fset + 712: return self.reel
                return 0
        class FakeFsp:
            def find_fisher(self): return 0x10000, "ok"
        class FakeGD:
            def __init__(self, cls_name, has_fset=True, has_reel=True):
                self.fset = 0x55500 if has_fset else 0
                self._cls = cls_name
                self.fsp = FakeFsp()
                self.mem = FakeMem(self.fset, 0x77700 if has_reel else 0)
            def class_of(self, o): return self._cls

        for label, gd in [
            ("未连接游戏", None),
            ("空手", FakeGD("", has_fset=False)),
            ("拿抄网", FakeGD("SomeNetClass")),
            ("手竿无轮", FakeGD("RodRigFishingSet", has_reel=False)),
        ]:
            win.gear_diag = gd
            win.cfg = dict(win.cfg, diansuo_enabled=False)
            fake_store["diansuo_enabled"] = False
            win._on_hotkey(2)   # 模拟按 F5
            assert win.cfg["diansuo_enabled"] is False and fake_store["diansuo_enabled"] is False, (label, win.cfg, win._flash_msg)
            assert "未开启" in win._flash_msg, (label, win._flash_msg)

        # 手持带轮鱼竿：F5 可以开启，再按 F5 可以关闭
        win.gear_diag = FakeGD("RodReelRigFishingSet", has_fset=True, has_reel=True)
        win.cfg = dict(win.cfg, diansuo_enabled=False)
        win._on_hotkey(2)
        assert win.cfg["diansuo_enabled"] is True and fake_store["diansuo_enabled"] is True
        win._on_hotkey(2)
        assert win.cfg["diansuo_enabled"] is False and fake_store["diansuo_enabled"] is False
    finally:
        A.config.update = orig_update


# ---------------- inject.wheel 失败路径 ----------------
class _FakeWheelLib:
    def __init__(self, ret=1, has_up=True, has_down=True):
        self.ret = ret
        self.calls = []
        if has_up:
            self.OpWheelUp = self._up
        if has_down:
            self.OpWheelDown = self._down

    def _up(self, h):
        self.calls.append(("up", h))
        return self.ret

    def _down(self, h):
        self.calls.append(("down", h))
        return self.ret

    def OpIsBind(self, h):
        return 1

    def OpGetBindWindow(self, h):
        return 0x1234


def _fake_inj(lib):
    inj = object.__new__(OpInjector)
    inj.pid = 1
    inj.dll_path = "fake.dll"
    inj.hwnd = 0x1234
    inj.error = ""
    inj._lib = lib
    inj._h = 0xABCD
    inj._bound = True
    inj._last_activate = 0.0
    inj._activate = lambda: None
    return inj


def test_inject_wheel_sends_up_down_and_multi():
    lib = _FakeWheelLib(ret=1)
    inj = _fake_inj(lib)
    assert inj.wheel(1) is True and lib.calls == [("up", 0xABCD)]
    assert inj.wheel(-1) is True and lib.calls[-1] == ("down", 0xABCD)
    lib.calls.clear()
    assert inj.wheel(2) is True and lib.calls == [("up", 0xABCD), ("up", 0xABCD)]


def test_inject_wheel_failure_paths():
    inj = _fake_inj(_FakeWheelLib(ret=0))
    assert inj.wheel(1) is False and "未生效" in inj.error
    inj2 = _fake_inj(_FakeWheelLib(has_up=False, has_down=False))
    assert inj2.wheel(1) is False and inj2.wheel(-1) is False
    assert inj.wheel(0) is False and inj.wheel(31) is False


# ---------------- LockReader 25755 偏移、单位力与一致性 ----------------
class _FakeLockMem:
    def __init__(self):
        self.qmap = {}
        self.i32map = {}
        self.fmap = {}
        self.race_once = False
        self._step_calls = 0

    def q(self, a):
        return self.qmap.get(a, 0)

    def i32(self, a):
        if self.race_once and a == 0x40000 + 216:
            self._step_calls += 1
            return 28 if self._step_calls == 1 else 27
        return self.i32map.get(a, 0)

    def f32(self, a):
        return self.fmap.get(a, 0.0)


def _make_lock_reader(raw=28, force=947.976, den_n=1962.0, load_n=49.05, max_kgf=100.0,
                      f_off_override=None):
    from rf4next import lockio as L
    lm = _FakeLockMem()
    fisher, held, reel, data, fobj = 0x10000, 0x20000, 0x30000, 0x40000, 0x50000
    rlp, comp = 0x60000, 0x60080
    lm.qmap[fisher + 224] = held
    lm.qmap[held + L.SET_REEL] = reel
    lm.qmap[reel + L.REEL_DATA] = data
    lm.qmap[held + L.SET_LOAD] = fobj
    lm.qmap[data + L.OFF_RD_RLP] = rlp
    lm.qmap[rlp + L.F_RLP_BRAKE_COMP[1]] = comp
    lm.i32map[data + L.DATA_STEP] = raw
    lm.fmap[data + L.DATA_FORCE] = force
    lm.fmap[held + L.SET_LINE_MAX] = den_n
    lm.fmap[fobj + L.OBJ_LOAD_N] = load_n
    lm.fmap[comp + L.OFF_BRAKE_MAX_KGF] = max_kgf

    k_held, k_reel, k_data, k_load, k_rlp, k_comp = (0x71001, 0x71002, 0x71003, 0x71004, 0x71005, 0x71006)
    lm.qmap[held] = k_held
    lm.qmap[reel] = k_reel
    lm.qmap[data] = k_data
    lm.qmap[fobj] = k_load
    lm.qmap[rlp] = k_rlp
    lm.qmap[comp] = k_comp

    cls_of = {held: L.SET_CLASS, reel: L.REEL_CLASS, data: L.REEL_DATA_CLASS, fobj: L.LOAD_CLASS,
              rlp: L.REEL_PAYLOAD_CLASS, k_held: L.SET_CLASS, k_reel: L.REEL_CLASS,
              k_data: L.REEL_DATA_CLASS, k_load: L.LOAD_CLASS, k_rlp: L.REEL_PAYLOAD_CLASS,
              comp: "CompClass", k_comp: "CompClass"}
    fm = {
        k_reel: {L.F_REEL_DATA[0]: (L.F_REEL_DATA[1], L.F_REEL_DATA[2])},
        k_data: {
            L.F_DATA_STEP[0]: (216, 8),
            (f_off_override or L.F_DATA_FORCE[0]): ((200 if f_off_override else 232), 12),
            L.F_RD_RLP[0]: (80, 18),
        },
        k_held: {L.F_SET_LOAD[0]: (536, 18), L.F_SET_LINE_MAX[0]: (600, 12)},
        k_load: {L.F_LOAD_N[0]: (28, 12)},
        k_rlp: {L.F_RLP_BRAKE_COMP[0]: (192, 18)},
        k_comp: {L.F_BRAKE_MAX_KGF[0]: (128, 12)},
    }

    class FakeProbe:
        mem = lm
        def find_fisher(self): return fisher, "ok"
        def class_of(self, o): return cls_of.get(o, "")

    lr = object.__new__(L.LockReader)
    lr.probe = FakeProbe()
    lr.mem = lm
    lr._ins = None
    lr._fields_cache = {}
    lr._checked = set()
    lr._unit_by_reel = {}
    lr._field_map = lambda klass: fm.get(klass, {})
    return L, lr, lm


def test_lock_reader_display_step_den_and_unit_force_live_and_rated():
    FLT_MAX = 3.4028234663852886e38
    _, lr, lm = _make_lock_reader(raw=27, force=915.287, den_n=1962.0)
    s = lr.read()
    assert s.valid and s.gear == 28 and abs(s.unit_force - 915.287 / 28) < 1e-6
    assert abs(s.line_max_kgf - 200.0) < 1e-6 and s.den_n == 1962.0

    # 非锁档缓存后拨到 30 锁死：从缓存拿单档力
    lm.i32map[0x40000 + 216] = 29
    lm.fmap[0x40000 + 232] = FLT_MAX
    s_lock = lr.read()
    assert s_lock.valid and s_lock.gear == 30 and abs(s_lock.unit_force - 915.287 / 28) < 1e-5

    # 冷启动全新 LockReader 直接在 30 锁死档：走额定 max_kgf=100 → unit ≈ 32.68883
    _, lr3, _ = _make_lock_reader(raw=29, force=FLT_MAX, max_kgf=100.0)
    s_cold = lr3.read()
    assert s_cold.valid and s_cold.gear == 30 and abs(s_cold.unit_force - 32.688833) < 1e-4, s_cold.as_dict()

    # 1 档合法（raw=0）
    _, lr4, _ = _make_lock_reader(raw=0, force=32.69)
    s1 = lr4.read()
    assert s1.valid and s1.gear == 1


def test_lock_reader_incoherent_race_and_layout_mismatch():
    FLT_MAX = 3.4028234663852886e38
    for raw, fr in ((29, 900.0), (28, FLT_MAX)):
        _, lr, _ = _make_lock_reader(raw=raw, force=fr)
        s = lr.read()
        assert not s.valid and s.transient is True, s.as_dict()
    _, lr, lm = _make_lock_reader(raw=28, force=947.976)
    lm.race_once = True
    s = lr.read()
    assert not s.valid and s.transient is True
    from rf4next.lockio import F_DATA_FORCE
    _, lr, _ = _make_lock_reader(f_off_override=F_DATA_FORCE[0] + "X")
    s = lr.read()
    assert not s.valid and s.transient is False


def test_batch_restore_is_near_instant_for_wide_span():
    # 从 29 档一把回到点锁前 5 档（差 24 格）：应在 0.6 秒内（12 拍以内）完成，而不是几秒
    sim = Sim(lmax=200.0, unit=32.688834, g=5, load=10.0)
    sim.engage()                       # _pre_gear = 5
    sim.g = 29                         # 模拟搏斗后被拨到了 29
    t_start = sim.clock()
    sim.tick(load=0.0, fighting=False)
    for _ in range(50):
        sim.tick(load=0.0, fighting=False)
        if sim.eng.phase == "off":
            break
    elapsed = sim.clock() - t_start
    assert sim.eng.phase == "off" and sim.g == 5, (sim.eng.phase, sim.g, sim.logs[-6:])
    assert elapsed < 0.8, elapsed
    assert len(sim.inj.calls) <= 4 and any(abs(c) >= 5 for c in sim.inj.calls), ("应少量几批搞定而非逐格", sim.inj.calls)


def test_op_injector_batch_wheel_sends_all_notches():
    lib = _FakeWheelLib(ret=1)
    inj = _fake_inj(lib)
    assert inj.wheel(-20) is True
    assert len(lib.calls) == 20 and all(c[0] == "down" for c in lib.calls)


if __name__ == "__main__":
    for _n, _f in list(globals().items()):
        if _n.startswith("test_") and callable(_f):
            _f()
    print("diansuo tests OK (%d)" % sum(1 for n in globals() if n.startswith("test_")))
