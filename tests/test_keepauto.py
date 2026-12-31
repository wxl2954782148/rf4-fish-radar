# -*- coding: utf-8 -*-
"""入户补键状态机纯逻辑测试（不连游戏）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rf4next import auto_space as A
from rf4next import keepauto as K
from rf4next.probe import FishFrame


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
        self.error = ""
    def press_key(self, vk, hold_ms=30):
        self.calls.append(vk)
        return self.ok


CARD = {"up": True, "keep": True, "ready": True, "kind": "RUIGameResultDialog",
        "kinds": ["RUIGameResultDialog"], "others": [], "widget": 1, "footer": 1, "btn": 1}
NONE = {"up": False, "keep": False, "ready": False, "kind": "", "kinds": [], "others": [],
        "widget": 0, "footer": 0, "btn": 0}


def run(ka, clock, card, seconds, step=0.05):
    K.read_card_state = lambda probe: card
    out = []
    for _ in range(int(round(seconds / step))):
        r = ka.poll()
        if r is not None:
            out.append((round(clock.t, 3), r[0], r[1]))
        clock.step(step)
    return out


def make(policy, grade=0, enabled=True, inj=None):
    clock = FakeClock()
    inj = inj or FakeInj()
    logs = []
    ka = K.KeepAuto(None, injector=inj, cfg_get=lambda: {"auto_space_enabled": enabled, "keep_policy": policy},
                    clock=clock, log=logs.append)
    ka._pending = [(clock.t, grade)] if grade else []
    return ka, clock, inj, logs


def test_space_first_press_and_repeat():
    ka, clock, inj, logs = make(A.KEEP_POLICY_ALL)
    presses = run(ka, clock, CARD, 1.0)
    ts = [p[0] for p in presses]
    assert all(vk == A.VK_SPACE for _, vk, _ in presses), presses
    # 第一下在 0.25s 之后（含 0.05s 步长误差），后续间隔约 0.3s
    assert 0.25 <= ts[0] - 100.0 < 0.36, ts
    assert len(ts) >= 2 and all(0.25 <= b - a < 0.4 for a, b in zip(ts, ts[1:])), ts
    # 卡片消失 → 停
    n = len(presses)
    run(ka, clock, NONE, 1.0)
    assert len(inj.calls) == n


def test_backspace_for_under_sized_and_switch_to_space_for_gift_bag():
    ka, clock, inj, logs = make(A.KEEP_POLICY_QUALIFIED, grade=1)
    presses = run(ka, clock, CARD, 9.5)
    vks = [vk for _, vk, _ in presses]
    assert vks[:3] == [A.VK_BACK] * 3, vks
    assert A.VK_SPACE in vks, vks
    assert any("礼袋" in m or "改空格" in m for m in logs), logs


def test_not_ready_no_press():
    ka, clock, inj, logs = make(A.KEEP_POLICY_ALL)
    card = dict(CARD, ready=False)
    run(ka, clock, card, 2.0)
    assert inj.calls == []


def test_disabled_no_press():
    ka, clock, inj, logs = make(A.KEEP_POLICY_ALL, enabled=False)
    run(ka, clock, CARD, 2.0)
    assert inj.calls == []


def test_grade_from_observe_uses_star_policy():
    ka, clock, inj, logs = make(A.KEEP_POLICY_STAR)
    f = FishFrame(held=True, set_address=0x1234, fish_id="aa", state=2, actor=1)
    ka.observe([f], [3])
    clock.step(0.4)
    ka.observe([], [])          # 鱼消失（上鱼）→ 记候选档位 3
    returns = run(ka, clock, CARD, 0.8)
    assert returns and all(vk == A.VK_SPACE for _, vk, _ in returns), returns


def test_grade_under_sized_release_with_star_policy():
    ka, clock, inj, logs = make(A.KEEP_POLICY_STAR)
    f = FishFrame(held=True, set_address=0x1234, fish_id="bb", state=2, actor=1)
    ka.observe([f], [1])
    clock.step(0.4)
    ka.observe([], [])
    returns = run(ka, clock, CARD, 0.8)
    assert returns and all(vk == A.VK_BACK for _, vk, _ in returns), returns


def test_injector_fail_logged_and_not_done_silently():
    inj = FakeInj(ok=False)
    ka, clock, inj, logs = make(A.KEEP_POLICY_ALL, inj=inj)
    run(ka, clock, CARD, 0.8)
    assert inj.calls and any("没发出去" in m for m in logs), logs


if __name__ == "__main__":
    test_space_first_press_and_repeat()
    test_backspace_for_under_sized_and_switch_to_space_for_gift_bag()
    test_not_ready_no_press()
    test_disabled_no_press()
    test_grade_from_observe_uses_star_policy()
    test_grade_under_sized_release_with_star_policy()
    test_injector_fail_logged_and_not_done_silently()
    print("keepauto tests OK")
