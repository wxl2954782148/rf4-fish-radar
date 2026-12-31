import math, struct, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rf4next.probe import decode_encoded_float
from rf4next.layout import load_profile

def test_layout_profile():
    p = load_profile()
    assert p["CacheRva"] == 0x7084250 and len(p["Types"]) == 19
    names = [t["Name"] for t in p["Types"]]
    for n in ("GameController", "Fisher", "FishingSet", "RodReelRigFishingSet", "BodyEnvironment", "Fish"):
        assert n in names, n

def test_encoded_float_roundtrip():
    # 构造：已知浮点 → 按原算法反推不现实，这里只验稳定解码与数值合理
    for raw in (b"\x00\x00\x80\x3f" + b"\x00\x00\x00\x00", ):
        v = decode_encoded_float(raw)
        assert math.isfinite(v)

if __name__ == "__main__":
    test_layout_profile(); test_encoded_float_roundtrip(); print("pure tests OK")

def test_keep_policy():
    from rf4next import auto_space as A
    # 六档决策表（列：g0 未知 / g1 不达标 / g2 达标 / g3 星 / g4 蓝）
    table = {
        "全保留":  [1,1,1,1,1],
        "只留达标": [1,0,1,1,1],
        "只留上星": [1,0,0,1,0],
        "只留上蓝": [1,0,0,0,1],
        "只留星蓝": [1,0,0,1,1],
        "全释放":  [0,0,0,0,0],
    }
    for p, name in enumerate(A.KEEP_POLICY_NAMES):
        got = [A.decide_keep(p, g)[0] for g in range(5)]
        assert got == [bool(x) for x in table[name]], (name, got)
        for g in range(5):
            vk, keep, _, _ = A.choose_key(p, g)
            assert vk == (A.VK_SPACE if keep else A.VK_BACK)
    # 旧三勾选字段兼容
    assert A.keep_policy_of({"keep_only_star": True, "keep_only_blue": True}) == A.KEEP_POLICY_STAR_BLUE
    assert A.keep_policy_of({"keep_policy": 2}) == 2
    assert A.keep_policy_of({"keep_policy": 99, "keep_only_qualified": True}) == 1
    assert A.keep_policy_of({}) == 0

if __name__ == "__main__":
    test_keep_policy(); print("keep_policy tests OK")


def test_gear_analyze_and_report():
    from rf4next import gear
    # 最弱环节 7.69：limit = 7.69*9.81/100 = 0.754389
    d = gear.analyze([("鱼竿", 15.0), ("轮子", 12.0), ("主线", 9.0), ("鱼钩", 7.69)], 9.81, 100.0,
                     ff=0.8, guard=True, strength=85)
    assert d["ok"] and d["weakest"][0] == "鱼钩"
    assert abs(d["limit"] - 7.69 * 9.81 / 100.0) < 1e-9
    assert abs(d["upper"] - min(0.92, d["limit"] * 0.95)) < 1e-9
    assert d["ceiling"] == max(1, int(min(29.0, d["limit"] * 0.95 * 30.0 / 0.8)))
    lines = gear.report_lines(d)
    assert any("鱼钩" in x and "最弱" in x for x in lines), lines
    assert any("有效上限" in x for x in lines)
    assert any("只能锁到" in x or "29 档以上" in x for x in lines)
    # 缺 ff → 算不出允许档位
    d2 = gear.analyze([("鱼竿", 15.0), ("轮子", 12.0), ("主线", 9.0), ("鱼钩", 7.69)], 9.81, 100.0)
    assert d2["ceiling"] is None and any("算不出允许档位" in x for x in gear.report_lines(d2))
    # 手竿（无渔轮，3 个部件也能算最弱环节）/ 没竿
    d3 = gear.analyze([("鱼竿", 25.06), ("主线", 24.6), ("鱼钩", 64.4)], 9.81, 24.6 * 9.81,
                      extra={"no_reel": True})
    assert d3["ok"] and d3["weakest"][0] == "主线" and abs(d3["limit"] - 1.0) < 1e-6
    l3 = gear.report_lines(d3)
    assert any("手竿" in x for x in l3) and not any("锁到" in x for x in l3), l3
    d3b = gear.analyze([("鱼竿", 15.0)], 9.81, 100.0, why="读不到主线")
    assert not d3b["ok"] and any("读不到主线" in x for x in gear.report_lines(d3b))
    d4 = {"ok": False, "nohand": True}
    assert gear.report_lines(d4)[0].startswith("手上没有拿杆子")
    # 显示名查表
    assert gear.gear_display("bclp_5013") == "Optima"
    assert gear.gear_display("不存在的key") == "不存在的key"

if __name__ == "__main__":
    test_gear_analyze_and_report(); print("gear tests OK")


def test_gear_ff_and_current_ratio():
    from rf4next import gear
    # 满档线性摩擦：step=28 力 915.287 N，den=1962 N → ff = 915.287*30/28/1962 ≈ 0.499829
    ff = gear._calc_ff_from_force(915.2873535, 28, 1962.0)
    assert ff is not None and abs(ff - 0.499829) < 1e-4, ff
    # 跨档不变：step=29 force=947.9762 → 同一个 ff
    ff29 = gear._calc_ff_from_force(947.9762, 29, 1962.0)
    assert ff29 is not None and abs(ff29 - ff) < 1e-4
    # 锁死 30 档 / FLT_MAX / 非法输入 → None（交给缓存或额定兜底）
    assert gear._calc_ff_from_force(gear.FLOAT_MAX, 30, 1962.0) is None
    assert gear._calc_ff_from_force(gear.FLOAT_MAX, 28, 1962.0) is None
    assert gear._calc_ff_from_force(None, 28, 1962.0) is None
    assert gear._calc_ff_from_force(900.0, 0, 1962.0) is None
    assert gear._calc_ff_from_force(900.0, 28, 0.0) is None
    # report_lines：点锁阈值按 strength/100；当前档当量 = ff*step/30，余量 = upper - now
    d = gear.analyze([("鱼竿", 200.0), ("轮子", 330.0), ("主线", 500.0), ("鱼钩", 499.0)],
                     9.81, 1962.0, ff=0.5, step=28, guard=True, strength=85)
    lines = gear.report_lines(d)
    assert any("满档摩擦当量" in x and "0.500000" in x for x in lines), lines
    assert any("点锁阈值" in x and "85%（0.85）" in x for x in lines), lines
    now = 0.5 * 28 / 30.0
    assert any(f"当前 28 档的摩擦当量   {now:.6f}" == x for x in lines), lines
    assert any(f"在有效上限内（余量 {d['upper'] - now:.6f}）" == x.strip() for x in lines), lines
    assert not any("算不出允许档位" in x for x in lines)
    # ff 缺失时仍打印点锁阈值，且提示算不出允许档位
    d0 = gear.analyze([("鱼竿", 200.0), ("轮子", 330.0), ("主线", 500.0), ("鱼钩", 499.0)],
                      9.81, 1962.0, step=28, guard=True, strength=85)
    l0 = gear.report_lines(d0)
    assert any("点锁阈值" in x for x in l0) and any("算不出允许档位" in x for x in l0)

if __name__ == "__main__":
    test_gear_ff_and_current_ratio(); print("gear ff tests OK")
