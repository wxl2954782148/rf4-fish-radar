# -*- coding: utf-8 -*-
"""
点锁：双档回差自动调档（平时锁高档 H 耗鱼，拉力到设定 % 降档泄压，回落再锁回 H）+ 点锁前档位复位（T4 重做）。

控制口径（用户 2026-12-30 拍板）：
    1) 自动安全档 S：由平滑分母 den(N) 与轮子单档摩擦牛数 F_unit(N/档) 计算
       S = min(29, int(den × 0.95 ÷ F_unit))；点锁高档 H = S + 1（封顶受菜单「档位上限」限制）。
       · S=29 → H=30（30 锁死档），拉力到 unlock_pct（如90%）先降到 29 泄力，回落再锁回 30。
       · S=22 → H=23，平时挂 23 顶住耗鱼，拉力到 90% 降到 22 泄力，回落再升回 23。
    2) 超压保命：降到 S 后若拉力仍 ≥ unlock_pct，继续往下松 S-1、S-2…直到掉回回差下沿（最低 1 档）。
    3) 回差防抖动：降到 unlock_pct 松档，掉到 unlock_pct - 5（如85%）以下并持续 0.35s 才升回 H；
       松档节拍快（超时 0.25s 可补降、步间 ≥0.15s），紧档严格回读确认后再加下一格（步间 ≥0.15s）。
    4) 复位成点锁前档位：接手瞬间记录玩家原本档位 _pre_gear，鱼入户/鱼离开/关开关后逐步拨回该档。

安全守卫（不盲发；可自愈的先容错续跑，真失效才停手）：
    · 非 transient 的读数失败 → paused；游戏写一半的过渡帧（transient）作废本拍并冻结超时
    · 回读多走/手滚：同向多走接受实际档；反向变动视为玩家手滚，让位 0.5s 后以当前档继续
    · 切到别的手持竿但还在中鱼 → 回 watching 重新稳定识别，按新钓组自动重算 S/H
    · 连续 5 次拨档完全零响应 → paused（保护输入通道）；滚轮返回失败 → paused
"""
from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass
from statistics import median

FEEDBACK_TIMEOUT_S = 0.6
RELIEVE_TIMEOUT_S = 0.25        # 松档/泄压回读超时（松要快：超时立即重评估补降）
RELIEVE_STEP_INTERVAL_S = 0.15  # 相邻两次降档最小间隔（给线上拉力留出反应时间，防瞬间砸穿多档）
ENGAGE_SETTLE_S = 0.2           # watching 接手前最短稳定秒数
RESTORE_MAX_STEPS = 90          # 复位允许发出的最大滚轮步数
FISH_GONE_HOLD_S = 0.2          # 连续 0.2s 非搏斗判定鱼入库/鱼离开（快速触发复位，仍能滤掉单帧闪烁）
RESTORE_BATCH_MAX = 10          # 复位单次批量连发最大格数（防 UI 线程长时间阻塞）
RESTORE_BATCH_INTERVAL_S = 0.12 # 两批复位之间的回读间隔
MANUAL_WATCH_TIMEOUT_S = 2.0    # 手动开启后读不到钓组超过 2s 自动取消开启
RESTORE_RETRY_INTERVAL_S = 0.45 # 复位零响应/步间重试间隔
RESTORE_GIVEUP_S = 15.0         # 复位最长持续时间，超时保证关闭开关不卡死
MAX_UNCONFIRMED = 5             # active 连续多少次拨档完全零响应（档位纹丝不动）才判定输入失效停手
DEN_SMOOTH_N = 7                # 分母滚动中位数窗口拍数（50ms 节拍下约 0.35s，滤掉切竿毛刺）
S_SMOOTH_N = 5                  # 安全档 S 整数结果中位数窗口，防止 22/23 边界抖动
AUTO_SAFE_RATIO = 0.95          # 自动安全档余量系数：S = min(29, int(den*0.95/F_unit))
RELEASE_DELTA_PCT = 5.0         # 升回高档阈值比降档阈值低 5 个百分点（如 90% 降、85% 升）
MIN_LOW_HOLD_S = 0.35           # 掉到升回阈值以下需持续保持的秒数
MANUAL_YIELD_S = 0.5            # 检测到玩家手动拨轮时的让位秒数
MAX_FRICTION_STEP = 29          # 最大非锁死摩擦档；30 = 锁死，点锁绝不把 30 当目标档

# settings.json 里的点锁键（config.DEFAULTS 同步加了这些键）
SETTINGS_DEFAULTS = {
    "diansuo_enabled": False,        # 点锁总开关（默认关）
    "diansuo_unlock_pct": 85.0,      # 解锁上限：拉力到线组最大拉力的 % 就松
    "diansuo_gear_max": 29,          # 自动紧档的上限（最多拨到几档）
    "diansuo_restore_gear": 29,      # 停机复位档位
}


@dataclass
class DiansuoConfig:
    unlock_pct: float = 85.0     # 解锁上限（%）
    restore_gear: int = 29       # 停机强制复位档位
    gear_min: int = 1
    gear_max: int = 29
    dead_band: float = 0.06      # 目标区间死区（±6%）
    step_cooldown_s: float = 0.15
    enabled: bool = True


@dataclass
class DiansuoState:
    gear: int = 1
    last_change_at: float = -1e9
    last_reason: str = ""


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def config_from(settings: dict | None) -> DiansuoConfig:
    """settings.json dict → DiansuoConfig（非法值回落默认，越界夹紧）。"""
    s = settings or {}
    try:
        unlock = float(s.get("diansuo_unlock_pct", SETTINGS_DEFAULTS["diansuo_unlock_pct"]))
    except (TypeError, ValueError):
        unlock = SETTINGS_DEFAULTS["diansuo_unlock_pct"]
    try:
        gmax = int(s.get("diansuo_gear_max", SETTINGS_DEFAULTS["diansuo_gear_max"]))
    except (TypeError, ValueError):
        gmax = SETTINGS_DEFAULTS["diansuo_gear_max"]
    try:
        restore = int(s.get("diansuo_restore_gear", SETTINGS_DEFAULTS["diansuo_restore_gear"]))
    except (TypeError, ValueError):
        restore = SETTINGS_DEFAULTS["diansuo_restore_gear"]
    return DiansuoConfig(
        unlock_pct=_clamp(unlock, 10.0, 100.0),
        restore_gear=_clamp(restore, 1, 29),
        gear_min=1,
        gear_max=_clamp(gmax, 1, 29),
        enabled=bool(s.get("diansuo_enabled", False)),
    )


def target_load(line_max_kgf: float, cfg: DiansuoConfig) -> float:
    return max(0.0, line_max_kgf) * cfg.unlock_pct / 100.0


def decide(load_kgf: float | None, line_max_kgf: float | None, st: DiansuoState,
           cfg: DiansuoConfig, now: float) -> tuple[int, str]:
    """返回 (目标档位, 原因)。不直接改 st，由 tick() 提交。"""
    if not cfg.enabled:
        return st.gear, "disabled"
    if not line_max_kgf or line_max_kgf <= 0:
        return st.gear, "no-line-limit"
    tgt = target_load(line_max_kgf, cfg)
    if tgt <= 0:
        return st.gear, "no-target"
    if load_kgf is None or load_kgf < 0:
        return st.gear, "no-load"
    if now - st.last_change_at < cfg.step_cooldown_s:
        return st.gear, "cooldown"
    hi = tgt * (1.0 + cfg.dead_band)
    lo = tgt * (1.0 - cfg.dead_band)
    if load_kgf > hi:
        g = max(cfg.gear_min, st.gear - 1)
        return g, "over:松一档"
    if load_kgf < lo:
        g = min(cfg.gear_max, MAX_FRICTION_STEP, st.gear + 1)
        return g, "under:紧一档"
    return st.gear, "hold"


def tick(load_kgf: float | None, line_max_kgf: float | None, st: DiansuoState,
         cfg: DiansuoConfig, now: float) -> tuple[int, str]:
    g, why = decide(load_kgf, line_max_kgf, st, cfg, now)
    if g != st.gear:
        st.gear = g
        st.last_change_at = now
        st.last_reason = why
    return g, why


def on_stop(st: DiansuoState, cfg: DiansuoConfig) -> int:
    """停机强制复位档位（原版 restore_gear）。"""
    st.gear = cfg.restore_gear
    st.last_reason = "stop:复位"
    return st.gear


class DiansuoEngine:
    """点锁引擎（双档回差 + 钓组强度自动高档）：
    - 自动安全档 S：由平滑后的分母 den（N）与单档摩擦牛数 F_unit 计算
        S = min(29, int(den * 0.95 / F_unit))，高档 H = min(S + 1, 高档封顶)。
        S=29 时 H=30（锁死档，仅当档位上限菜单为 29 时允许）；S=22 时 H=23（23↔22）。
    - hold_high：平时把摩擦锁在 H 顶住耗鱼；实时拉力/平滑分母 ≥ unlock_pct（默认90）→ 切 relief。
    - relief：先降到 S；若仍 ≥ unlock_pct 继续往下松（S-1、S-2…最低到 1 档保命）；
      拉力掉到 unlock_pct - 5（默认85）以下持续 MIN_LOW_HOLD_S 秒 → 回 hold_high 逐格升回 H。
    - 复位目标：接手瞬间玩家原本档位 _pre_gear（鱼入户/关开关/鱼离开后逐步拨回该档，不再固定某档）。
    - 松要快、紧要稳：紧档严格回读确认再发下一格；松档超时窗口更短（0.25s）且允许重评估补降。
    - 玩家手滚让位：检测到手滚改变档位时不跟手对着拨，让位 MANUAL_YIELD_S 秒后再从实际档接管。
    - 多竿切手持：切到别的钓组但还在中鱼 → 回 watching 重识别新钓组后自动按新钓组 S/H 接手。
    """

    def __init__(self, reader=None, injector=None, cfg_get=None, clock=time.perf_counter,
                 log=None, dry: bool = False, feedback_timeout_s: float = FEEDBACK_TIMEOUT_S, on_auto_off=None):
        self.reader = reader
        self.injector = injector
        self._cfg_get = cfg_get or (lambda: {})
        self.clock = clock
        self._log = log or (lambda m: None)
        self.dry = bool(dry)
        self.feedback_timeout_s = float(feedback_timeout_s)
        self.state = DiansuoState()
        self.phase = "off"
        self.pending: dict | None = None
        self.binding = ""
        self.fish_id = ""
        self.line_max_ref: float | None = None
        self._cand = None
        self._cand_since = 0.0
        self._dry_gear: int | None = None
        self._restore_target = 29
        self._restore_binding = ""
        self.restore_steps = 0
        self._restore_miss = 0
        self._unconfirmed = 0
        # ---- 双档回差控制器专用状态 ----
        self._pre_gear: int | None = None
        self._pre_binding = ""
        self._ds_mode = "hold_high"          # hold_high / relief
        self._low_since: float | None = None
        self._den_hist = deque(maxlen=DEN_SMOOTH_N)
        self._s_hist = deque(maxlen=S_SMOOTH_N)
        self._prev_load_pct: float | None = None
        self._last_seen_gear: int | None = None
        self._manual_hold_until = 0.0
        self._last_relieve_at = -1e9
        self._stop_by_disable = False
        self._on_auto_off = on_auto_off
        self._close_when_done = False
        self._fish_gone_since: float | None = None
        self._stop_started_at = 0.0
        self._fixed_S: int | None = None
        self._fixed_H: int | None = None
        self._den_base_kgf: float | None = None
        self._watch_deadline = 0.0
        self._dead = False
        self.last_sample = None
        self.last_event = ""
        self.last_event_at = 0.0
        self.stats = {"engaged": 0, "steps": 0, "send_failed": 0, "faults": 0,
                      "restores": 0, "restore_steps": 0}

    # ---------- 基础 ----------
    def _cfg(self) -> DiansuoConfig:
        try:
            return config_from(self._cfg_get() or {})
        except Exception:
            return DiansuoConfig(enabled=False)

    def _event(self, msg: str):
        self.last_event = msg
        self.last_event_at = time.time()
        self._log(msg)

    def _wheel(self, delta: int) -> bool:
        if self.dry:
            return True
        inj = self.injector
        if inj is None:
            return False
        if not getattr(inj, "available", True):
            return False
        try:
            return bool(inj.wheel(int(delta)))
        except Exception:
            return False

    def _inj_err(self) -> str:
        return str(getattr(self.injector, "error", "") or "注入层不可用")

    def _input_ready(self) -> bool:
        """真发滚轮前确认游戏窗口没最小化且在前台（最小化/后台实测滚轮会被 Unity 丢掉）。"""
        if self.dry:
            return True
        try:
            import ctypes
            hwnd = int(getattr(self.injector, "hwnd", 0) or 0)
            if not hwnd:
                return True     # 测试桩无窗口句柄时不做窗口态检查
            u = ctypes.windll.user32
            if u.IsIconic(hwnd):
                return False
            if int(u.GetForegroundWindow() or 0) != hwnd:
                return False
        except Exception:
            pass
        return True

    def _win_hint(self) -> str:
        try:
            import ctypes
            hwnd = int(getattr(self.injector, "hwnd", 0) or 0)
            if not hwnd:
                return ""
            u = ctypes.windll.user32
            if u.IsIconic(hwnd):
                return "，游戏窗口最小化"
            if int(u.GetForegroundWindow() or 0) != hwnd:
                return "，游戏不在前台"
        except Exception:
            pass
        return ""

    def _auto_off(self):
        cb = self._on_auto_off
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _fault(self, reason: str):
        self.pending = None
        self.phase = "paused"
        self.stats["faults"] += 1
        self._event("停手：" + reason)
        self._auto_off()

    def _reset_mode_trackers(self):
        self._ds_mode = "hold_high"
        self._low_since = None
        self._prev_load_pct = None
        self._den_hist.clear()
        self._s_hist.clear()

    def _begin_stop(self, reason: str, cfg: DiansuoConfig, close_when_done: bool = True):
        self.pending = None
        self._close_when_done = close_when_done
        self._stop_started_at = self.clock()
        # 用户要求：复位成点锁前的档位（接手时记下的档位），而不是固定某个档
        pre = self._pre_gear if (self._pre_gear is not None and 1 <= int(self._pre_gear) <= 30) else None
        self._restore_target = int(pre) if pre is not None else _clamp(int(cfg.restore_gear), 1, MAX_FRICTION_STEP)
        self._restore_binding = self.binding
        self.restore_steps = 0
        self._restore_miss = 0
        self._phase_reset_common()
        self.phase = "stopping"
        self._stop_by_disable = not cfg.enabled
        self.stats["restores"] += 1
        self._event("停机复位（%s）→ 回到点锁前 %d 档" % (reason, self._restore_target))

    def _phase_reset_common(self):
        self._unconfirmed = 0
        self._low_since = None
        self._manual_hold_until = 0.0

    def _cur_gear(self, sample) -> int | None:
        if self.dry and self._dry_gear is not None:
            return int(self._dry_gear)
        return int(sample.gear) if (sample is not None and sample.gear is not None) else None

    def shutdown(self):
        self.pending = None
        self.phase = "off"
        self._dead = True

    # ---------- 自动 S / H 计算（分母中位数平滑） ----------
    def _compute_targets(self, s, cfg: DiansuoConfig) -> tuple[float, int, int]:
        """返回 (平滑后的分母kgf, 安全档S, 点锁高档H)。全程只用当前样本内存数据，O(1)。"""
        gmax = _clamp(int(cfg.gear_max), 1, MAX_FRICTION_STEP)
        den_n = float(s.den_n) if (s.den_n and math.isfinite(s.den_n) and s.den_n > 0) else 0.0
        if den_n <= 0 and s.line_max_kgf and s.line_max_kgf > 0:
            den_n = float(s.line_max_kgf) * 9.81
        if den_n > 0:
            self._den_hist.append(den_n)
        den_med_n = float(median(self._den_hist)) if self._den_hist else den_n

        unit = float(s.unit_force) if (s.unit_force and math.isfinite(s.unit_force) and s.unit_force > 0) else None
        unit_ok = unit is not None and den_med_n > 0
        if unit_ok:
            s_raw = max(1, min(MAX_FRICTION_STEP, int((den_med_n * AUTO_SAFE_RATIO) / unit)))
        else:
            s_raw = gmax          # 单档力缺失时退保守非锁档，绝不盲目上 30 锁死
        self._s_hist.append(s_raw)
        s_med = max(1, min(MAX_FRICTION_STEP, int(round(median(self._s_hist)))))

        S_eff = _clamp(s_med, 1, gmax)
        # 高档 H = S + 1；只有当分母/单档力可信、算出 S=29 且菜单档位上限为 29 时，H 才允许到 30 锁死
        if gmax >= MAX_FRICTION_STEP and unit_ok and s_med >= MAX_FRICTION_STEP:
            h_cap = 30
        else:
            h_cap = min(gmax, MAX_FRICTION_STEP)
        H = max(1, min(S_eff + 1, h_cap))
        den_kgf = (den_med_n / 9.81) if den_med_n > 0 else float(s.line_max_kgf or 0.0)
        return den_kgf, S_eff, H

    # ---------- 主轮询（app 50ms 定时器驱动） ----------
    def tick(self, frames=None, sample=None) -> str:
        if self._dead:
            return "off"
        now = self.clock()
        cfg = self._cfg()
        if sample is None and self.reader is not None:
            try:
                sample = self.reader.read(frames)
            except Exception as e:
                from .lockio import LockSample
                sample = LockSample(valid=False, error=str(e))
        self.last_sample = sample

        if not cfg.enabled and self.phase == "active":
            self._begin_stop("点锁已关", cfg)

        if self.phase == "off":
            if not cfg.enabled:
                return self.phase
            self.phase = "watching"
            self._cand = None
            self._watch_deadline = now + MANUAL_WATCH_TIMEOUT_S
            self._event("点锁手动开启（阈值 %d%%）→ 读取当前手持钓组" % int(cfg.unlock_pct))

        if self.phase == "paused":
            self._unconfirmed = 0
            if not cfg.enabled:
                self.pending = None
                self.phase = "off"
                self._event("点锁已停手 → 关闭（重新打开开关可恢复）")
            return self.phase

        if self.phase == "watching":
            if not cfg.enabled:
                self.phase = "off"
                return self.phase
            s = sample
            ok = (s is not None and s.valid and s.gear is not None
                  and s.load_kgf is not None and s.line_max_kgf and s.line_max_kgf > 0)
            if not ok:
                if now >= self._watch_deadline:
                    self.phase = "off"
                    self._event("手动开启后 2 秒未读到钓组 → 取消开启并关闭点锁")
                    self._auto_off()
                return self.phase
            self.phase = "active"
            self.binding = s.binding
            self.fish_id = s.fish_id
            self.line_max_ref = float(s.line_max_kgf)
            self._pre_gear = int(s.gear)          # 按下开启那一刻的档位（鱼入库后复位回它）
            self._pre_binding = s.binding
            self._dry_gear = int(s.gear)
            self.state = DiansuoState(gear=int(s.gear), last_change_at=-1e9, last_reason="")
            self.pending = None
            self._cand = None
            self._unconfirmed = 0
            self._manual_hold_until = 0.0
            self._fish_gone_since = None
            self._last_seen_gear = int(s.gear)
            self._reset_mode_trackers()
            den_kgf, S_eff, H = self._compute_targets(s, cfg)
            # 一场开启周期内冻结 S/H 与拉力百分比的分母基准，避免分母波动导致 H 忽高忽低
            self._fixed_S, self._fixed_H, self._den_base_kgf = S_eff, H, den_kgf
            self.stats["engaged"] += 1
            self._event("手动开启点锁：从 %d 档接手（S=%d H=%d · 鱼走后回 %d 档自动关闭）"
                        % (s.gear, S_eff, H, self._pre_gear))
            return self.phase

        if self.phase == "active":
            if not cfg.enabled:
                self._begin_stop("点锁已关", cfg)
                return self.phase
            s = sample
            if s is not None and not s.valid and getattr(s, "transient", False):
                if self.pending is not None:
                    self.pending["deadline"] = now + self.pending.get("timeout_s", self.feedback_timeout_s)
                return self.phase
            if (s is None or not s.valid or s.gear is None or s.load_kgf is None
                    or s.line_max_kgf is None):
                err = s.error if s is not None and s.error else "字段缺失"
                self._fault(f"读不到档位/拉力（{err}），不盲发")
                return self.phase
            if s.binding != self.binding:
                self._begin_stop("切换手持竿", cfg, close_when_done=True)
                return self.phase
            if not s.fighting:
                if self._fish_gone_since is None:
                    self._fish_gone_since = now
                if now - self._fish_gone_since >= FISH_GONE_HOLD_S:
                    self._begin_stop("鱼已入库/鱼离开", cfg, close_when_done=True)
                    return self.phase
            else:
                self._fish_gone_since = None

            if not self._input_ready() or (s.rmb_down and not self.dry):
                if self.pending is not None:
                    self.pending["deadline"] = now + self.pending.get("timeout_s", self.feedback_timeout_s)
                return self.phase

            if self._fixed_S is not None and self._fixed_H is not None:
                S_eff, H = self._fixed_S, self._fixed_H
            else:
                _, S_eff, H = self._compute_targets(s, cfg)
                self._fixed_S, self._fixed_H = S_eff, H
            den_kgf = self._den_base_kgf if (self._den_base_kgf and self._den_base_kgf > 0) else float(s.line_max_kgf or 0.0)
            release_pct = max(5.0, float(cfg.unlock_pct) - RELEASE_DELTA_PCT)
            load_pct = (float(s.load_kgf) / den_kgf * 100.0) if den_kgf > 0 else 0.0
            load_trig_pct = max(load_pct, self._prev_load_pct) if self._prev_load_pct is not None else load_pct
            self._prev_load_pct = load_pct

            # ---- 回差状态机切换 ----
            if self._ds_mode == "hold_high":
                if load_trig_pct >= float(cfg.unlock_pct):
                    self._ds_mode = "relief"
                    self._low_since = None
                    self._event("拉力 %.1f%% 达到阈值 %.0f%% → 转泄压（目标先降到 %d 档）"
                                % (load_pct, float(cfg.unlock_pct), S_eff))
            if self._ds_mode == "relief":
                if load_pct < release_pct:
                    if self._low_since is None:
                        self._low_since = now
                    if now - self._low_since >= MIN_LOW_HOLD_S:
                        self._ds_mode = "hold_high"
                        self._low_since = None
                        self._event("拉力回落至 %.1f%%（<%.0f%%）持续满 %.2fs → 回高档 %d"
                                    % (load_pct, release_pct, MIN_LOW_HOLD_S, H))
                else:
                    self._low_since = None

            # ---- pending 回读处理（松快紧稳 + 手滚让位） ----
            had_pending = self.pending is not None
            if had_pending and not self.dry:
                p = self.pending
                # 正在等紧档落地时拉力突然飙到阈值：紧档立刻作废，优先泄压（不跟一个会炸线的紧档死磕）
                if p["delta"] > 0 and load_trig_pct >= float(cfg.unlock_pct):
                    self.pending = None
                    self._last_seen_gear = int(s.gear)
                    self._event("超压取消未落地紧档 %d→%d，优先泄压" % (p["from"], p["to"]))
                    had_pending = False
                elif s.gear == p["to"]:
                    self.stats["steps"] += 1
                    self._unconfirmed = 0
                    self._event("确认 %d → %d 档（%s）" % (p["from"], s.gear, p["why"]))
                    self.pending = None
                    self._last_seen_gear = int(s.gear)
                elif s.gear != p["from"]:
                    moved = int(s.gear) - int(p["from"])
                    if (moved > 0 and p["delta"] > 0) or (moved < 0 and p["delta"] < 0):
                        self.stats["steps"] += 1
                        self._unconfirmed = 0
                        self._event("档位变动 %d → %d（期望 %d，按实际档继续）" % (p["from"], s.gear, p["to"]))
                        self.pending = None
                        self._last_seen_gear = int(s.gear)
                    else:
                        # 我们要紧它却松/要松它却紧：典型玩家手动介入 → 让位不抢轮
                        self.pending = None
                        self._manual_hold_until = now + MANUAL_YIELD_S
                        self._last_seen_gear = int(s.gear)
                        self._event("手动调档介入（期望 %d 实际 %d）→ 让位 %.1fs" % (p["to"], s.gear, MANUAL_YIELD_S))
                        return self.phase
                elif now >= p["deadline"]:
                    self._unconfirmed += 1
                    self.pending = None
                    if self._unconfirmed >= MAX_UNCONFIRMED:
                        self._fault("连续 %d 次拨档零响应（卡 %d 档；LMB=%s%s），输入失效停手"
                                    % (self._unconfirmed, s.gear, s.lmb_down, self._win_hint()))
                        return self.phase
                    self._event("拨档未生效（%d→%d 仍 %d，受力 %.0f%%）→ 按当前状态重判（%d/%d）"
                                % (p["from"], p["to"], s.gear, load_pct, self._unconfirmed, MAX_UNCONFIRMED))
                    if p["delta"] > 0:
                        self.state.last_change_at = now   # 紧档失败遵守冷却再试，防连刷
                else:
                    self._last_seen_gear = int(s.gear)
                    return self.phase

            # 无 pending 时检查外部手动拨档（手滚让位）
            gear_now = int(self._cur_gear(s)) if self._cur_gear(s) is not None else int(s.gear)
            if not had_pending and not self.dry:
                if self._last_seen_gear is not None and int(s.gear) != int(self._last_seen_gear):
                    prev_hold = self._manual_hold_until
                    self._manual_hold_until = now + MANUAL_YIELD_S
                    if now >= prev_hold:
                        self._event("检测到手动调档至 %d 档，让位 %.1fs 后以当前档继续" % (s.gear, MANUAL_YIELD_S))
            self._last_seen_gear = gear_now if self.dry else int(s.gear)
            if not self.dry and now < self._manual_hold_until:
                return self.phase

            # ---- 计算本拍目标档（始终逐格 ±1） ----
            target_g, why, cooldown_s = gear_now, "", 0.0
            if self._ds_mode == "hold_high":
                if gear_now > H:
                    target_g = gear_now - 1
                    why = "高于高档:退一档"
                    cooldown_s = RELIEVE_STEP_INTERVAL_S
                elif gear_now < H:
                    if load_pct < float(cfg.unlock_pct):
                        target_g = gear_now + 1
                        why = "回高档:紧一档"
                        cooldown_s = cfg.step_cooldown_s
            else:  # relief
                if gear_now > S_eff:
                    target_g = gear_now - 1
                    why = "泄压回安全档"
                    cooldown_s = RELIEVE_STEP_INTERVAL_S
                elif load_trig_pct >= float(cfg.unlock_pct) and gear_now > 1:
                    target_g = max(1, gear_now - 1)
                    why = "超压续降保命"
                    cooldown_s = RELIEVE_STEP_INTERVAL_S

            ref_ts = self._last_relieve_at if (target_g < gear_now) else self.state.last_change_at
            if cooldown_s > 0 and now - ref_ts < cooldown_s - 1e-9:
                target_g = gear_now          # 冷却期内不动（松档只看上次降档时间，不被紧档冷却卡住）

            if target_g != gear_now:
                delta = 1 if target_g > gear_now else -1   # 严格每拍最多一格
                g = gear_now + delta
                # 硬性防锁死：非 hold_high 或 H<30 时目标绝不为 30
                if g == 30 and not (self._ds_mode == "hold_high" and H == 30):
                    g = gear_now
                if g != gear_now:
                    if not self._wheel(delta):
                        self.stats["send_failed"] += 1
                        self._fault("滚轮没发出去（%s）" % self._inj_err())
                        return self.phase
                    self.state.gear = g
                    self.state.last_change_at = now
                    if delta < 0:
                        self._last_relieve_at = now
                    self.state.last_reason = why
                    if self.dry:
                        self._dry_gear = g
                        self._last_seen_gear = g
                        self.stats["steps"] += 1
                        self._event("[dry] 拨档 %d → %d（%s；受力 %.2fkgf / %.1f%%）"
                                    % (gear_now, g, why, s.load_kgf, load_pct))
                    else:
                        timeout_s = RELIEVE_TIMEOUT_S if delta < 0 else self.feedback_timeout_s
                        self.pending = {"from": gear_now, "to": g, "delta": delta, "why": why,
                                        "timeout_s": timeout_s, "deadline": now + timeout_s}
                        self._event("拨档 %d → %d（%s；受力 %.2fkgf / %.1f%% · S=%d H=%d）"
                                    % (gear_now, g, why, s.load_kgf, load_pct, S_eff, H))
            else:
                self.state.gear = gear_now
                self.state.last_reason = self._ds_mode + ":" + why
            return self.phase

        if self.phase == "stopping":
            if self._stop_by_disable and cfg.enabled:
                # 用户在复位途中又按 F5 重开：当作一次新的手动开启
                self.pending = None
                self.phase = "watching"
                self._watch_deadline = now + MANUAL_WATCH_TIMEOUT_S
                self._event("复位途中重新手动开启点锁")
                return self.phase
            s = sample
            if s is not None and not s.valid and getattr(s, "transient", False):
                # 过渡帧本拍作废、不读脏档位发批量轮，延后一点点再读
                return self.phase
            if s is None or not s.valid or (s.gear is None and not (self.dry and self._dry_gear)):
                # 读不到档位不盲发批量轮；等短暂恢复或走下方时限兜底关闭
                if now - self._stop_started_at > RESTORE_GIVEUP_S:
                    self.phase = "off"
                    self._event("复位超时且读不到档位 → 关闭点锁")
                    self._auto_off()
                return self.phase
            if self._restore_binding and s.binding != self._restore_binding:
                self.pending = None
                self.phase = "off"
                self._event("已切到别的竿 → 不动当前竿档位，关闭点锁")
                self._auto_off()
                return self.phase
            if not self._input_ready() or (s.rmb_down and not self.dry):
                self._stop_started_at = now     # 后台冻结期间不计入复位超时，也不盲发
                return self.phase

            gear_now = self._cur_gear(s)
            if gear_now is None:
                return self.phase
            target = self._restore_target
            if gear_now == target:
                self.phase = "off"
                self._event("复位完成：已瞬间回到点锁前 %d 档，点锁已关闭" % target)
                self._auto_off()
                return self.phase

            # 批量一把梭：还差多少档就按差值连发（单次最多 RESTORE_BATCH_MAX 格），每 0.12s 回读一次补差
            if self.restore_steps > 0 and (now - self.state.last_change_at) < RESTORE_BATCH_INTERVAL_S - 1e-9:
                return self.phase
            if now - self._stop_started_at > RESTORE_GIVEUP_S or self.restore_steps >= 60:
                self.phase = "off"
                self._event("批量复位达到时限（当前 %d 档，目标 %d）→ 关闭点锁" % (gear_now, target))
                self._auto_off()
                return self.phase

            diff = int(target) - int(gear_now)
            chunk = max(-RESTORE_BATCH_MAX, min(RESTORE_BATCH_MAX, diff))
            if chunk == 0:
                return self.phase
            if not self._wheel(chunk):
                self.stats["send_failed"] += 1
                self.state.last_change_at = now
                self._event("复位批量滚轮未发出（%s），稍后重试" % self._inj_err())
                return self.phase
            self.restore_steps += 1
            self.state.last_change_at = now
            if self.dry:
                self._dry_gear = gear_now + chunk
            self._event("快速复位：%d 档一把拨 %+d 格 → 目标 %d 档（差 %+d）" % (gear_now, chunk, target, diff))
            return self.phase

        return self.phase


    # ---------- 状态文本（状态栏用） ----------
    def status_text(self) -> str:
        ph = self.phase
        s = self.last_sample
        if ph == "off":
            return "点锁：关"
        if ph == "watching":
            return "点锁：待命中"
        if ph == "paused":
            return "点锁：已停手（重开开关恢复）"
        if ph == "stopping":
            return f"点锁：复位中 → {self._restore_target} 档"
        if ph == "active":
            g = f"{self._cur_gear(s)}档" if s is not None else "?档"
            load = f"{s.load_kgf:.2f}" if (s is not None and s.load_kgf is not None) else "—"
            lm = f"{s.line_max_kgf:.1f}" if (s is not None and s.line_max_kgf is not None) else "—"
            return f"点锁：控制中 {g} 受力 {load}/{lm}kgf"
        return "点锁：?"


# ---------- 命令行自测（默认 dry：只读不发滚轮；--live 才真发） ----------
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="rf4next.diansuo")
    ap.add_argument("--watch", type=float, default=0, help="观察秒数（0=一直跑）")
    ap.add_argument("--live", action="store_true", help="真的发滚轮（默认只读 dry）")
    ap.add_argument("--unlock", type=float, default=None, help="临时覆盖解锁上限%%")
    ap.add_argument("--gear-max", type=int, default=None)
    ap.add_argument("--restore", type=int, default=None)
    ap.add_argument("--log", default="")
    args = ap.parse_args(argv)

    from . import config
    from .inject import OpInjector
    from .lockio import LockReader
    from .probe import FishStateProbe
    from . import target as target_mod

    pids = target_mod.find_pids()
    if not pids:
        print("没找到 rf4_x64.exe")
        return 2
    t = target_mod.verify(pids[0])
    probe = FishStateProbe(t)
    reader = LockReader(probe)
    inj = None
    if args.live:
        inj = OpInjector(t.pid)
        print("注入层:", "已绑定 hwnd=0x%X" % inj.hwnd if inj.available else ("不可用：" + inj.error))
    over = dict(config.load(), diansuo_enabled=True)
    if args.unlock is not None:
        over["diansuo_unlock_pct"] = args.unlock
    if args.gear_max is not None:
        over["diansuo_gear_max"] = args.gear_max
    if args.restore is not None:
        over["diansuo_restore_gear"] = args.restore
    logf = args.log

    def log(m):
        if logf:
            try:
                with open(logf, "a", encoding="utf-8") as f:
                    f.write(time.strftime("%m-%d %H:%M:%S ") + m + "\n")
            except OSError:
                pass
        print(time.strftime("%H:%M:%S"), m, flush=True)

    eng = DiansuoEngine(reader, injector=inj, cfg_get=lambda: over,
                        log=log, dry=not args.live)
    t0 = time.time()
    last_print = 0.0
    try:
        while not args.watch or time.time() - t0 < args.watch:
            frames, _st = probe.sample()
            eng.tick(frames)
            if time.time() - last_print >= 1.0:
                last_print = time.time()
                s = eng.last_sample
                print(f"[{time.strftime('%H:%M:%S')}] {eng.status_text()} | {s.as_dict() if s else ''}",
                      flush=True)
            time.sleep(0.12)
    except KeyboardInterrupt:
        pass
    finally:
        print("统计:", eng.stats)
        if inj is not None:
            inj.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
