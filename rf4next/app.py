# -*- coding: utf-8 -*-
"""鱼显卡片窗口（复刻石头鱼显外观）+ 鱼种管理。

启动：
    python -m rf4next.app --demo          # 假数据演示（不开游戏也能看界面）
    python -m rf4next.app --live          # 连游戏读（需要 rf4_x64 在跑）
    python -m rf4next.app --demo --shot out.png   # 渲染一张图后退出（自检用）
"""
from __future__ import annotations

import argparse
import os
import sys
import time

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPlainTextEdit,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from . import auto_space, config, diansuo, hotkeys, keepauto, species

# ---------- 主题 ----------
BG = QColor(15, 17, 22, 200)
CARD_BG = QColor(23, 26, 33, 235)
CARD_BORDER = QColor(48, 54, 70)
TXT = QColor(232, 235, 242)
MUTED = QColor(140, 148, 166)
ACCENT = QColor(88, 166, 255)
GRADE_COLORS = {0: QColor(110, 118, 135), 1: QColor(130, 138, 155), 2: QColor(94, 200, 130),
                3: QColor(240, 196, 80), 4: QColor(120, 150, 255)}
RARITY_COLORS = {"常见": QColor(150, 156, 170), "罕见": QColor(90, 190, 255), "稀有": QColor(190, 130, 255),
                 "极其罕见": QColor(255, 120, 90), "超级罕见": QColor(255, 120, 90)}
CARD_W, CARD_H, GAP = 300, 98, 8


def format_wait_text(sec: float | None) -> str:
    if sec is None or sec < 0:
        return ""
    total = int(sec)
    if total >= 3600:
        return f"等待 {total // 3600}:{(total % 3600) // 60:02d}:{total % 60:02d}"
    return f"等待 {total // 60:02d}:{total % 60:02d}"


class RodCardData:
    __slots__ = ("rod", "species_key", "name", "weight_g", "grade", "rarity", "stamina", "line_out",
                 "capacity", "unknown", "state", "depth", "bait_depth", "distance", "speed", "load", "physique", "wait_sec")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))

    @property
    def grade_label(self):
        return species.grade_label(self.grade or 0)

    @property
    def weight_text(self):
        return species.weight_text(self.weight_g)


class DemoFeeder:
    """假数据：循环三个竿位的典型状态。"""
    PLAN = [
        [("1号竿", "common_carp", 6215, 0, 34, 12.4, 18.2, 0.31, 1.8, 4.2),
         ("2号竿", None, 0, 0, None, 0, 0, None, None, None),
         ("3号竿", "tench", 1120, 0, 41, 6.8, 40.0, -0.42, 2.6, 3.1)],
        [("1号竿", "common_carp", 6215, 0, 21, 15.1, 11.7, 0.12, 2.1, 4.2),
         ("2号竿", "perch", 320, 0, 60, 9.5, 25.0, 1.2, 2.3, 0.4),
         ("3号竿", "wjc_unknown_fish", 860, 0, 55, 5.2, 33.4, -0.05, 1.9, 3.0)],
    ]

    def __init__(self):
        self.tick = 0

    def frames(self) -> list[RodCardData]:
        t = self.tick % 8
        plan = self.PLAN[0] if t < 4 else self.PLAN[1]
        out = []
        for rod, key, gram, grade, stam, line_out, cap, depth, dist, spd in plan:
            if key is None:
                out.append(RodCardData(rod=rod, state="等待上钩", line_out=line_out, capacity=cap or 18.2,
                                       name=None, grade=0, unknown=False, stamina=None, load=1.72))
                continue
            r = species.resolve_display(key)
            out.append(RodCardData(rod=rod, species_key=key, name=r["name"], unknown=not r["known"],
                                   weight_g=gram, grade=grade if grade else species.grade_of(key, gram, r["name"]),
                                   rarity=r["rarity"], stamina=stam, line_out=line_out, capacity=cap,
                                   depth=depth, distance=dist, speed=spd, state="搏鱼中",
                                   load=round(0.4 + (stam or 0) / 100.0, 2)))
        return out


class CardWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.d: RodCardData | None = None
        self.header_mode = "capacity"      # capacity / base / line
        self.show_physique = True
        self.scale_f = 1.0
        self.setFixedSize(int(CARD_W * self.scale_f), int(CARD_H * self.scale_f))
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_data(self, d: RodCardData):
        self.d = d
        self.update()

    def paintEvent(self, ev):
        d = self.d
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.scale_f, self.scale_f)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0.5, 0.5, CARD_W - 1, CARD_H - 1), 10, 10)
        p.fillPath(path, CARD_BG)
        p.strokePath(path, QPen(CARD_BORDER, 1))
        # 左侧等级色条
        if d and d.grade:
            p.fillRect(QRectF(0, 8, 3, CARD_H - 16), GRADE_COLORS.get(d.grade, MUTED))
        f_rod = QFont("Microsoft YaHei UI", 8)
        p.setFont(f_rod)
        p.setPen(MUTED)
        p.drawText(QRectF(14, 8, 80, 16), Qt.AlignLeft | Qt.AlignVCenter, d.rod if d else "")
        if not d:
            p.end(); return
        # 状态
        state = d.state or ""
        p.setPen(ACCENT if state == "搏鱼中" else MUTED)
        p.drawText(QRectF(70, 8, 100, 16), Qt.AlignLeft | Qt.AlignVCenter, state)
        # 品级旗
        if d.rarity:
            p.setPen(RARITY_COLORS.get(d.rarity, MUTED))
            p.drawText(QRectF(CARD_W - 110, 8, 96, 16), Qt.AlignRight | Qt.AlignVCenter, d.rarity)
        # 鱼名 / 重量
        f_name = QFont("Microsoft YaHei UI", 12, QFont.Bold)
        p.setFont(f_name)
        p.setPen(TXT)
        if d.name:
            p.drawText(QRectF(14, 26, 170, 24), Qt.AlignLeft | Qt.AlignVCenter, d.name)
        else:
            p.setPen(MUTED)
            p.drawText(QRectF(14, 26, 170, 24), Qt.AlignLeft | Qt.AlignVCenter, "—")
        f_w = QFont("Microsoft YaHei UI", 10, QFont.Bold)
        p.setFont(f_w)
        if d.weight_g:
            p.setPen(TXT)
            p.drawText(QRectF(150, 26, 126, 24), Qt.AlignRight | Qt.AlignVCenter, d.weight_text)
        # 档位徽章 + 第二行
        x = 14
        if d.grade:
            badge = d.grade_label
            p.setFont(QFont("Microsoft YaHei UI", 8))
            bw = 62 if d.grade >= 3 else 46
            r = QRectF(x, 56, bw, 18)
            c = GRADE_COLORS.get(d.grade, MUTED)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c.red(), c.green(), c.blue(), 40))
            p.drawRoundedRect(r, 9, 9)
            p.setPen(c)
            p.drawText(r, Qt.AlignCenter, badge)
            p.setBrush(Qt.NoBrush)
            x += bw + 8
        seg = None
        if d.bait_depth is not None:
            seg = f"饵深 {d.bait_depth:.1f}m"
        elif self.header_mode == "capacity" and d.capacity:
            seg = f"容量 {d.capacity:.1f}m"
        elif self.header_mode == "line" and d.line_out is not None:
            seg = f"出线 {d.line_out:.1f}m"
        elif self.header_mode == "base" and d.weight_g:
            seg = f"基数 {d.weight_g}g"
        if d.unknown and d.species_key:
            seg = d.species_key
        if seg:
            p.setFont(QFont("Microsoft YaHei UI", 8))
            p.setPen(MUTED)
            p.drawText(QRectF(x, 56, max(60, CARD_W - x - 88), 18), Qt.AlignLeft | Qt.AlignVCenter, seg)
        # 第二行右侧：当前负荷（与拉力诊断「当前负荷」同源）
        if d.load is not None:
            p.setFont(QFont("Microsoft YaHei UI", 8))
            p.setPen(TXT)
            p.drawText(QRectF(CARD_W - 130, 56, 116, 18), Qt.AlignRight | Qt.AlignVCenter, f"负荷 {d.load:.2f}kgf")
        # 底行：鱼深/距离 左，耐力百分比文字 右
        p.setFont(QFont("Microsoft YaHei UI", 8))
        p.setPen(MUTED)
        left = ""
        if d.depth is not None:
            left = f"鱼深 {d.depth:.1f}m"
        if d.distance is not None:
            left += (f"  距离 {d.distance:.1f}m" if left else f"距离 {d.distance:.1f}m")
        if left:
            p.drawText(QRectF(14, 76, 150, 16), Qt.AlignLeft | Qt.AlignVCenter, left)
        elif d.wait_sec is not None:
            wt = format_wait_text(d.wait_sec)
            if wt:
                p.drawText(QRectF(14, 76, 170, 16), Qt.AlignLeft | Qt.AlignVCenter, wt)
        if d.stamina is not None:
            p.drawText(QRectF(CARD_W - 120, 75, 106, 16), Qt.AlignRight | Qt.AlignVCenter, f"耐力：{d.stamina}%")
        p.end()


def _raise_noactivate(w):
    """把窗口置顶显示但绝不激活它（不抢游戏前台焦点、不释放游戏鼠标锁）。"""
    import ctypes
    u32 = ctypes.windll.user32
    u32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    u32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    u32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    hwnd = ctypes.c_void_p(int(w.winId()))
    ex = u32.GetWindowLongW(hwnd, -20)
    u32.SetWindowLongW(hwnd, -20, ex | 0x08000000)          # WS_EX_NOACTIVATE
    # HWND_TOPMOST=-1, SWP_NOSIZE|SWP_NOMOVE|SWP_NOACTIVATE|SWP_SHOWWINDOW
    u32.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)


def _rel_pos_of(w) -> tuple[float, float] | None:
    """窗口左上角相对所在屏幕工作区(availableGeometry)的比例 (rx, ry)。"""
    if w.x() <= -30000 or w.y() <= -30000:
        return None
    scr = QGuiApplication.screenAt(w.geometry().center()) or QGuiApplication.primaryScreen()
    if scr is None:
        return None
    ag = scr.availableGeometry()
    if ag.width() <= 0 or ag.height() <= 0:
        return None
    rx = (w.x() - ag.x()) / float(ag.width())
    ry = (w.y() - ag.y()) / float(ag.height())
    return max(0.0, min(1.0, rx)), max(0.0, min(1.0, ry))


def _apply_rel_pos(w, rx_key: str, ry_key: str) -> bool:
    """按 config 里存的比例把窗口摆回对应位置（夹在可视工作区内），没存过返回 False。"""
    cfg = config.load()
    rx, ry = cfg.get(rx_key), cfg.get(ry_key)
    try:
        if rx is None or ry is None:
            return False
        rx, ry = float(rx), float(ry)
        if not (0.0 <= rx <= 1.0 and 0.0 <= ry <= 1.0):
            return False
    except (TypeError, ValueError):
        return False
    scr = QGuiApplication.primaryScreen()
    if scr is None:
        return False
    ag = scr.availableGeometry()
    x = int(round(ag.x() + rx * ag.width()))
    y = int(round(ag.y() + ry * ag.height()))
    # 只保证左上角留在工作区内（留 40px 余量），避免启动瞬间按默认宽度把贴边位置夹偏
    max_x = max(ag.x(), ag.right() - 40)
    max_y = max(ag.y(), ag.bottom() - 40)
    w.move(max(ag.x(), min(x, max_x)), max(ag.y(), min(y, max_y)))
    return True


class DiagDialog(QDialog):
    """手持钓竿拉力/承载诊断结果（只读文本，可复制）。"""

    def __init__(self, lines: list[str], parent=None):
        super().__init__(parent)
        # 独立顶层窗口 + 置顶：不挂在鱼显卡片窗口的 Tool 属性下面，游戏在前台时也压在最上面
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint | Qt.WindowTitleHint
                            | Qt.WindowCloseButtonHint | Qt.WindowSystemMenuHint
                            | Qt.WindowDoesNotAcceptFocus)
        self.setModal(False)
        self.setWindowTitle("手持钓竿拉力诊断")
        self.resize(600, 430)
        self.setStyleSheet("QDialog{background:#12151c;} QLabel{color:#e8ebf2; font: 10pt 'Microsoft YaHei UI';}"
                           "QPlainTextEdit{background:#171a21; color:#dfe4ee; border:1px solid #303646;"
                           " border-radius:6px; font: 10pt 'Consolas','Microsoft YaHei UI'; padding:6px;}"
                           "QPushButton{background:#232734; color:#dfe4ee; border:1px solid #303646;"
                           " border-radius:5px; padding:5px 14px; font: 9pt 'Microsoft YaHei UI';}"
                           "QPushButton:hover{background:#2c3242;}")
        lay = QVBoxLayout(self)
        title = QLabel("手持钓竿承载 / 拉力诊断（只读，不改游戏）")
        lay.addWidget(title)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setPlainText("\n".join(lines))
        lay.addWidget(self.view, 1)
        tip = QLabel("F9关闭窗口")
        tip.setStyleSheet("color:#8a91a6; font: 10pt 'Microsoft YaHei UI'; padding: 2px 0 0 0;")
        tip.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(tip)
        self._pos_save_timer = None
        # 开着期间每秒自动刷新一次（当前负荷/受力/余量实时跟着变，可当游戏内悬浮面板用）
        self._provider = None
        self._auto = QTimer(self)
        self._auto.setInterval(1000)
        self._auto.timeout.connect(self._tick_auto)
        self._auto.start()

    def moveEvent(self, e):
        super().moveEvent(e)
        if self.x() <= -30000 or self.y() <= -30000:
            return
        tm = getattr(self, "_pos_save_timer", None)
        if tm is None:
            tm = QTimer(self)
            tm.setSingleShot(True)
            tm.setInterval(300)
            tm.timeout.connect(self._save_diag_pos)
            self._pos_save_timer = tm
        tm.start()

    def _save_diag_pos(self):
        rp = _rel_pos_of(self)
        if rp is not None:
            config.update(diag_rx=rp[0], diag_ry=rp[1])

    def set_provider(self, fn):
        self._provider = fn

    def _tick_auto(self):
        if not self._provider or not self.isVisible():
            return
        try:
            lines = self._provider()
        except Exception as ex:
            lines = [f"诊断失败：{ex}"]
        self.refresh(lines)

    def refresh(self, lines: list[str]):
        bar = self.view.verticalScrollBar()
        pos = bar.value()
        self.view.setPlainText("\n".join(lines))
        bar.setValue(pos)


def demo_gear_lines() -> list[str]:
    """演示模式下的诊断报告（假数据，仅展示版式/算法输出）。"""
    from .gear import analyze, report_lines
    parts = [("鱼竿", 15.0), ("轮子", 12.0), ("主线", 9.0), ("鱼钩", 7.69)]
    extra = {
        "wear": {"鱼竿": 0.031, "轮子": 0.052, "主线": 0.02, "鱼钩": 0.0},
        "nominal": {"鱼竿": 15.48, "轮子": 12.66, "主线": 9.18, "鱼钩": 7.69},
        "gear_names": {"鱼竿": "Fjordmaster 70-030", "轮子": "Optima", "主线": "Super Braid",
                       "鱼钩": "Carp CL-1 S8"},
        "half_line": False,
    }
    d = analyze(parts, 9.81, 100.0, ff=0.8, guard=True, strength=85, extra=extra, load_kgf=3.2)
    return ["（演示数据，不是实机读数）"] + report_lines(d)


class SpeciesDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("鱼种管理")
        self.resize(760, 560)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.search = QLineEdit(); self.search.setPlaceholderText("搜鱼名或编号…")
        self.search.textChanged.connect(self.reload)
        top.addWidget(self.search)
        b_add = QPushButton("新增鱼种"); b_add.clicked.connect(lambda: self.edit(None))
        top.addWidget(b_add)
        b_ref = QPushButton("刷新"); b_ref.clicked.connect(self.reload)
        top.addWidget(b_ref)
        lay.addLayout(top)
        self.unk = QLabel(); self.unk.setStyleSheet("color:#8a91a6")
        lay.addWidget(self.unk)
        self.tbl = QTableWidget(0, 7)
        self.tbl.setHorizontalHeaderLabels(["鱼名", "编号(key)", "达标(g)", "上星(g)", "上蓝(g)", "品级", "来源"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.tbl.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tbl.cellDoubleClicked.connect(lambda r, c: self.edit(self.rows[r]))
        lay.addWidget(self.tbl, 1)
        btns = QHBoxLayout()
        b_edit = QPushButton("编辑选中"); b_edit.clicked.connect(self._edit_sel)
        b_del = QPushButton("删除选中(用户表)"); b_del.clicked.connect(self._del_sel)
        b_close = QPushButton("关闭"); b_close.clicked.connect(self.accept)
        btns.addWidget(b_edit); btns.addWidget(b_del); btns.addStretch(1); btns.addWidget(b_close)
        lay.addLayout(btns)
        self.rows = []
        self.reload()

    def reload(self):
        kw = self.search.text().strip().lower()
        items = sorted(species.merged().values(), key=lambda e: (e.get("source") != "user", e["name"]))
        rows = []
        for e in items:
            if kw and kw not in e["name"].lower() and kw not in str(e.get("key") or "").lower():
                continue
            rows.append(e)
        self.rows = rows
        self.tbl.setRowCount(len(rows))
        for i, e in enumerate(rows):
            for j, v in enumerate([e["name"], e.get("key") or "", e.get("zachet_g") or "", e.get("trophy_g") or "",
                                   e.get("rare_trophy_g") or "", e.get("rarity") or "",
                                   "用户" if e.get("source") == "user" else "内置"]):
                self.tbl.setItem(i, j, QTableWidgetItem(str(v)))
        unk = species.unknown_list()
        self.unk.setText("未收录鱼（抓到过但表里没有，双击下方或点“新增鱼种”手填）：" + ("、".join(unk) if unk else "暂无"))

    def _sel(self):
        r = self.tbl.currentRow()
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def _edit_sel(self):
        e = self._sel()
        if e:
            self.edit(dict(e))

    def _del_sel(self):
        e = self._sel()
        if e and e.get("source") == "user":
            species.delete_entry(e["name"]); self.reload()
        elif e:
            species.restore_builtin(e["name"]); self.reload()

    def edit(self, e):
        dlg = QDialog(self); dlg.setWindowTitle("编辑鱼种" if e else "新增鱼种")
        f = QFormLayout(dlg)
        ed = {}
        unk = species.unknown_list()
        if not e and unk:
            cb = QComboBox(); cb.addItem("（不选，手工填写）", ""); [cb.addItem(u, u) for u in unk]
            f.addRow("从陌生鱼里选", cb)
        else:
            cb = None
        for label, field in [("鱼名", "name"), ("编号 key", "key"), ("达标(g)", "zachet_g"), ("上星(g)", "trophy_g"),
                             ("上蓝(g)", "rare_trophy_g")]:
            ed[field] = QLineEdit("" if (not e or e.get(field) is None) else str(e.get(field)))
            f.addRow(label, ed[field])
        rar = QComboBox(); rar.addItems(list(species.RARITY_CHOICES))
        if e and e.get("rarity") in species.RARITY_CHOICES:
            rar.setCurrentText(e["rarity"])
        f.addRow("品级", rar)
        if cb is not None:
            def pick(k):
                if k:
                    ed["key"].setText(k); ed["name"].setText(k)
            cb.currentIndexChanged.connect(lambda i: pick(cb.itemData(i)))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept); bb.rejected.connect(dlg.reject)
        f.addRow(bb)
        if dlg.exec() == QDialog.Accepted:
            payload = {"name": ed["name"].text(), "key": ed["key"].text(), "zachet_g": ed["zachet_g"].text() or None,
                       "trophy_g": ed["trophy_g"].text() or None, "rare_trophy_g": ed["rare_trophy_g"].text() or None,
                       "rarity": rar.currentText()}
            if e:
                payload["old_name"] = e["name"]
            try:
                species.save_entry(payload)
            except ValueError as ex:
                QLabel(str(ex))
            self.reload()


class RadarWindow(QWidget):
    def __init__(self, horizontal=False, opacity=0.92, scale=1.0):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.horizontal = horizontal
        self.scale_f = scale
        self.opacity_v = opacity
        self.header_mode = "capacity"
        self.cfg = config.load()
        self._drag = None
        self._status_raw = "等待连接游戏"
        self._status_color = "#8a91a6"
        self._flash_msg = ""
        self._flash_t = 0.0
        self._flash_secs = 3.5
        self._hk = None
        self.root = QVBoxLayout(self)
        self.root.setContentsMargins(8, 8, 8, 8)
        self.root.setSpacing(6)
        self.status = QLabel("等待连接游戏")
        self.status.setStyleSheet("color:#8a91a6; font: 9pt 'Microsoft YaHei UI'; padding-left:4px;")
        self.root.addWidget(self.status)
        self.hk_hint = QLabel(self.hotkey_hint_text())
        self.hk_hint.setStyleSheet("color:#9fc4e8; font: 8.5pt 'Microsoft YaHei UI'; padding-left:4px;")
        self.hk_hint.setVisible(bool(self.cfg.get("show_hotkey_hint", True)))
        self.root.addWidget(self.hk_hint)
        self.cards_box = QHBoxLayout() if horizontal else QVBoxLayout()
        self.cards_box.setSpacing(GAP)
        self.root.addLayout(self.cards_box)
        self.cards: list[CardWidget] = []
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self._pos_save_timer = None

    def moveEvent(self, e):
        super().moveEvent(e)
        if self.x() <= -30000 or self.y() <= -30000:
            return
        tm = getattr(self, "_pos_save_timer", None)
        if tm is None:
            tm = QTimer(self)
            tm.setSingleShot(True)
            tm.setInterval(300)
            tm.timeout.connect(self._save_win_pos)
            self._pos_save_timer = tm
        tm.start()

    def _save_win_pos(self):
        rp = _rel_pos_of(self)
        if rp is not None:
            self.cfg = config.update(win_rx=rp[0], win_ry=rp[1])

    @staticmethod
    def hotkey_hint_text() -> str:
        return "快捷键：F5 点锁开关 ｜ F9 拉力诊断 ｜ 左键拖动 · 滚轮缩放"

    def _set_hotkey_hint_visible(self, on: bool):
        self.cfg = config.update(show_hotkey_hint=bool(on))
        if hasattr(self, "hk_hint"):
            self.hk_hint.setVisible(bool(on))
            self.adjustSize()

    def set_status(self, text, color="#8a91a6"):
        self._status_raw = text
        self._status_color = color
        self._render_status()

    def _render_status(self):
        base = self._status_raw.split(" · 留鱼：")[0]
        txt = base + self.keep_suffix() + self.diansuo_suffix()
        if self._flash_msg and (time.monotonic() - self._flash_t) < self._flash_secs:
            txt += f"   【{self._flash_msg}】"
        self.status.setText(txt)
        self.status.setStyleSheet(f"color:{self._status_color}; font: 9pt 'Microsoft YaHei UI'; padding-left:4px;")

    def flash(self, msg: str, secs: float = 3.5):
        self._flash_msg = msg
        self._flash_t = time.monotonic()
        self._flash_secs = secs
        self._render_status()

    # ---- 游戏内全局热键（鼠标被游戏锁住时也能按） ----
    def set_hotkeys_enabled(self, on: bool):
        self.cfg = config.update(global_hotkeys=bool(on))
        if on and self._hk is None:
            hk = hotkeys.GlobalHotkeys(self)
            hk.triggered.connect(self._on_hotkey)
            hk.start()
            self._hk = hk
            bad = f"（{ '、'.join(hk.failed) } 被占用，释放后自动补注册）" if hk.failed else ""
            self.flash(f"全局热键已开启{bad}", 5)
            # 启动瞬间若与其他实例抢键失败，每 5 秒自动补注册
            tm = getattr(self, "_hk_retry_tm", None)
            if tm is None:
                tm = QTimer(self); tm.setInterval(5000)
                tm.timeout.connect(lambda: self._hk.retry_failed() if self._hk is not None else None)
                self._hk_retry_tm = tm
            tm.start()
        elif not on and self._hk is not None:
            tm = getattr(self, "_hk_retry_tm", None)
            if tm is not None:
                tm.stop()
            self._hk.stop()
            self._hk = None
            self.flash("全局热键已关闭")
        self._refresh_status()

    def _on_hotkey(self, hid: int):
        if hid == 2:   # F5：手动开关点锁（手上无带轮竿时拒绝开启；鱼入库后自动关闭）
            on = not bool(self.cfg.get("diansuo_enabled", False))
            if self._set_diansuo_on(on):
                self.flash("F5 已开启点锁（鱼入库后复位并自动关闭）" if on else "F5 已关闭点锁", 4.5)
            return
        if hid != 1:   # 只响应 F9
            return
        dlg = getattr(self, "_diag_dlg", None)
        try:
            if dlg is not None and dlg.isVisible():
                dlg.close()
                self.flash("F9 已关闭拉力诊断窗")
                return
        except RuntimeError:
            pass
        self._open_diag()
        self.flash("F9 已打开拉力诊断窗（再按 F9 关）", 4.5)

    def set_frames(self, frames: list[RodCardData]):
        while len(self.cards) < len(frames):
            w = CardWidget(self); w.header_mode = self.header_mode; w.scale_f = self.scale_f
            w.setFixedSize(int(CARD_W * self.scale_f), int(CARD_H * self.scale_f))
            self.cards_box.addWidget(w); self.cards.append(w)
        for i, c in enumerate(self.cards):
            if i < len(frames):
                c.header_mode = self.header_mode
                c.set_data(frames[i]); c.show()
            else:
                c.hide()
        self.adjustSize()

    def _menu(self, pos: QPoint):
        m = self.build_menu()
        m.exec(self.mapToGlobal(pos))

    def build_menu(self) -> QMenu:
        """构建右键菜单（拆出来方便单测/截菜单图）。"""
        m = QMenu(self)
        m.addAction("横竖排列切换", self._toggle_dir)
        m.addAction("鱼种管理…", self._open_species)
        a_diag = QAction("诊断手持竿拉力…", self, self._open_diag)
        a_diag.setShortcut("F9")     # 菜单右侧直接显示 F9（全局按键由 hotkeys.py 负责）
        a_diag.setToolTip("快捷键 F9：游戏内按一下开、再按一下关")
        m.addAction(a_diag)
        a_hint = QAction("显示窗口底部快捷键提示条", self, checkable=True)
        a_hint.setChecked(bool(self.cfg.get("show_hotkey_hint", True)))
        a_hint.triggered.connect(self._set_hotkey_hint_visible)
        m.addAction(a_hint)
        m.addSeparator()
        policy = auto_space.keep_policy_of(self.cfg)
        sub_keep = m.addMenu("入户补键 · 留鱼策略")
        a_on = QAction("启用入户补键", self, checkable=True)
        a_on.setChecked(bool(self.cfg.get("auto_space_enabled", True)))
        a_on.triggered.connect(self._set_auto_space)
        sub_keep.addAction(a_on)
        sub_keep.addSeparator()
        grp = QActionGroup(self); grp.setExclusive(True)
        for i, label in enumerate(auto_space.KEEP_POLICY_NAMES):
            a = QAction(label, self, checkable=True)
            a.setChecked(i == policy)
            a.triggered.connect(lambda checked, idx=i: self._set_keep_policy(idx))
            grp.addAction(a); sub_keep.addAction(a)
        m.addSeparator()
        # ---- 点锁（T4）：默认关；开了之后中鱼才自动拨档，关掉/收鱼会复位 ----
        sub_ds = m.addMenu("点锁（自动调档）")
        a_ds = QAction("启用点锁", self, checkable=True)
        a_ds.setChecked(bool(self.cfg.get("diansuo_enabled", False)))
        a_ds.setShortcut("F5")     # 菜单右侧显示 F5，与诊断项的 F9 一致
        a_ds.setToolTip("快捷键 F5：游戏内按一下开、再按一下关")
        a_ds.triggered.connect(self._set_diansuo_on)
        sub_ds.addAction(a_ds)
        sub_ds.addSeparator()
        for title, key, vals, fmt in (
                ("解锁上限（线组最大拉力的%）", "diansuo_unlock_pct", (70, 80, 85, 90, 95), "%d%%"),
                ("档位上限（自动紧到最多几档）", "diansuo_gear_max", (10, 15, 20, 25, 29), "最多 %d 档")):
            sm = sub_ds.addMenu(title)
            grp = QActionGroup(self); grp.setExclusive(True)
            cur_v = self.cfg.get(key, diansuo.SETTINGS_DEFAULTS[key])
            try:
                cur_f = float(cur_v)
            except (TypeError, ValueError):
                cur_f = float(diansuo.SETTINGS_DEFAULTS[key])
            for v in vals:
                act = QAction(fmt % v, self, checkable=True)
                act.setChecked(abs(cur_f - v) < 0.5)
                act.triggered.connect(lambda checked, k=key, val=v: self._set_diansuo_param(k, val))
                grp.addAction(act); sm.addAction(act)
        m.addSeparator()
        m.addAction("退出", QApplication.quit)
        return m

    def _toggle_dir(self):
        self.horizontal = not self.horizontal
        lay = QHBoxLayout() if self.horizontal else QVBoxLayout()
        self._rebuild(lay)

    def _rebuild(self, lay):
        old = self.cards
        self.root.removeItem(self.cards_box)
        while self.cards_box.count():
            w = self.cards_box.takeAt(0).widget()
            if w: w.setParent(None)
        self.cards_box = lay; lay.setSpacing(GAP)
        for c in old:
            self.cards_box.addWidget(c)
        self.root.addLayout(self.cards_box)
        self.cards = old
        self.adjustSize()

    def _open_species(self):
        SpeciesDialog(self).exec()

    def _diag_lines(self) -> list[str]:
        gear_obj = getattr(self, "gear_diag", None)
        if gear_obj is not None:
            try:
                from .gear import report_lines
                d = gear_obj.probe(guard=True, strength=85)
                return report_lines(d)
            except Exception as ex:  # 读内存失败也要给人话，不弹栈
                return [f"诊断失败：{ex}"]
        if getattr(self, "demo_mode", False):
            return demo_gear_lines()
        return ["还没有连上游戏。", "先启动游戏、进到钓点、手持带轮的竿，再点「诊断手持竿拉力」。"]

    def _open_diag(self):
        lines = self._diag_lines()
        # 非模态、置顶、单实例：关掉诊断窗只关它自己，鱼显继续跑；开着时可以边看边钓
        dlg = getattr(self, "_diag_dlg", None)
        if dlg is not None:
            try:
                if dlg.isVisible():
                    dlg.refresh(lines)
                    _raise_noactivate(dlg)
                    return
            except RuntimeError:
                dlg = None
        # parent=None：独立顶层窗口，不跟随主窗口的隐藏/最小化，游戏里点别的窗口它也置顶显示
        dlg = DiagDialog(lines, None)
        dlg.set_provider(self._diag_lines)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)
        dlg.destroyed.connect(lambda *_: setattr(self, "_diag_dlg", None))
        self._diag_dlg = dlg
        _apply_rel_pos(dlg, "diag_rx", "diag_ry")
        dlg.show()
        _raise_noactivate(dlg)

    def _set_keep_policy(self, i: int):
        """切换留鱼策略并落盘；旧三勾选字段同步镜像，老配置/老逻辑读到同一套状态。"""
        fq, fs, fb = auto_space.keep_policy_flags(i)
        self.cfg = config.update(keep_policy=i, keep_only_qualified=fq, keep_only_star=fs, keep_only_blue=fb)
        self._refresh_status()

    def _set_auto_space(self, on: bool):
        self.cfg = config.update(auto_space_enabled=bool(on))
        self._refresh_status()

    def keep_suffix(self) -> str:
        p = auto_space.keep_policy_of(self.cfg)
        tag = "" if self.cfg.get("auto_space_enabled", True) else "（关）"
        return f" · 留鱼：{auto_space.KEEP_POLICY_NAMES[p]}{tag}"

    def diansuo_suffix(self) -> str:
        eng = getattr(self, "ds_engine", None)
        if eng is not None:
            st = eng.status_text()
        else:
            st = "点锁：关" if not self.cfg.get("diansuo_enabled", False) else "点锁：待连接"
        return " · " + st

    def _can_enable_diansuo(self):
        """只读检查当前手上是否握着带轮鱼竿钓组：没竿/空手/抄网/手竿无轮一律不许开启点锁。"""
        gd = getattr(self, "gear_diag", None)
        if gd is None:
            return False, "未连接游戏，点锁未开启"
        try:
            fisher, _ = gd.fsp.find_fisher()
            fset = gd.mem.q(fisher + 224) if fisher else 0
            if not fset or gd.class_of(fset) != "RodReelRigFishingSet":
                return False, "手上没有带轮鱼竿，点锁未开启"
            if not gd.mem.q(fset + 712):
                return False, "鱼竿没有轮子，点锁未开启"
            return True, ""
        except Exception:
            return False, "读不到手持鱼竿，点锁未开启"

    def _set_diansuo_on(self, on: bool) -> bool:
        on = bool(on)
        if on:
            ok, msg = self._can_enable_diansuo()
            if not ok:
                self.cfg = config.update(diansuo_enabled=False)
                self._refresh_status()
                self.flash(msg, 4.0)
                return False
        self.cfg = config.update(diansuo_enabled=on)
        self._refresh_status()
        return True

    def _auto_disable_diansuo(self):
        """引擎在鱼入库复位完/保护退出时回调：把点锁开关持久化关掉，下次由玩家手动按 F5 再开。"""
        if self.cfg.get("diansuo_enabled", False):
            self.cfg = config.update(diansuo_enabled=False)
            self._refresh_status()

    def _set_diansuo_param(self, key: str, value):
        if key not in ("diansuo_unlock_pct", "diansuo_gear_max", "diansuo_restore_gear"):
            return
        self.cfg = config.update(**{key: value})
        self._refresh_status()

    def _refresh_status(self):
        self._render_status()

    # 拖动 / 缩放 / 透明度
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if e.modifiers() & Qt.ShiftModifier:
            self.opacity_v = max(0.2, min(1.0, self.opacity_v + (0.05 if dy > 0 else -0.05)))
            self.setWindowOpacity(self.opacity_v)
        else:
            self.scale_f = max(0.6, min(1.6, self.scale_f + (0.05 if dy > 0 else -0.05)))
            for c in self.cards:
                c.scale_f = self.scale_f
                c.setFixedSize(int(CARD_W * self.scale_f), int(CARD_H * self.scale_f))
            self.adjustSize()


def ensure_live_injector(st: dict, inj_factory=None, log=None, now: float | None = None, force: bool = False) -> bool:
    """注入器可用性自愈：游戏窗口尚未就绪导致初始绑定失败后，每 2s 自动重建并同步给补键/点锁。

    st 需含 "inj" / "keep" / "diansuo" / "pid" / "inj_next_try" 键。返回当前注入器是否可用。
    """
    now = time.time() if now is None else now
    cur = st.get("inj")
    if (not force) and cur is not None and getattr(cur, "available", False) and int(getattr(cur, "hwnd", 0) or 0):
        return True
    if now < float(st.get("inj_next_try") or 0.0):
        return False
    st["inj_next_try"] = now + 2.0
    if not st.get("pid"):
        return False
    if inj_factory is None:
        from .inject import OpInjector
        inj_factory = OpInjector
    try:
        new_inj = inj_factory(int(st["pid"]))
    except Exception as e:
        if log:
            log("注入层重建异常 · %s" % e)
        return False
    if not getattr(new_inj, "available", False):
        if log:
            log("注入层重试仍不可用 · %s" % (getattr(new_inj, "error", "") or ""))
        try:
            new_inj.close()
        except Exception:
            pass
        st["inj"] = None
        if st.get("keep") is not None:
            st["keep"].injector = None
        if st.get("diansuo") is not None:
            st["diansuo"].injector = None
        return False
    if cur is not None and cur is not new_inj:
        try:
            cur.close()
        except Exception:
            pass
    st["inj"] = new_inj
    if st.get("keep") is not None:
        st["keep"].injector = new_inj
    if st.get("diansuo") is not None:
        st["diansuo"].injector = new_inj
    if log:
        log("注入层已恢复绑定（hwnd=%s），入户补键/点锁已可用" % hex(int(getattr(new_inj, "hwnd", 0) or 0)))
    return True


def run_live(win: RadarWindow):
    """连游戏读帧。游戏没开/没进图时定时重试（2 秒一次），不用重开鱼显。"""
    from . import target as target_mod
    from .fight import FightReader
    from .gear import GearDiag
    from .mem import ProcessMemory
    from .probe import FishStateProbe

    wait_since: dict[int, float] = {}
    st = {"probe": None, "fight": None, "gear": None, "keep": None, "inj": None, "diansuo": None,
          "frames": [], "next_try": 0.0, "pid": 0, "seen": []}
    win.gear_diag = None
    win.ds_engine = None
    from . import paths as _paths
    ds_log_path = os.path.join(_paths.USER_DATA, "diansuo.log")

    def connect() -> bool:
        pids = target_mod.find_pids()
        if not pids:
            win.set_status("等待游戏启动（rf4_x64.exe）…")
            return False
        try:
            t = target_mod.verify(pids[0])
        except Exception as e:
            win.set_status(f"进程校验失败：{e}", "#e07070")
            return False
        try:
            mem = ProcessMemory(t.pid)
            probe = FishStateProbe(t, mem=mem)
            st["probe"] = probe
            st["fight"] = FightReader(mem, t.assembly_base)
            st["gear"] = GearDiag(mem, t.assembly_base, probe)
            win.gear_diag = st["gear"]
            # 入户补键：op_c_api 注入器 + 补键状态机（注入器失败不影响看鱼）
            old_inj = st.get("inj")
            if old_inj is not None:
                try:
                    old_inj.close()
                except Exception:
                    pass
            st["inj"] = None
            st["inj_next_try"] = 0.0
            try:
                ensure_live_injector(st, force=True, log=lambda m: keepauto.log_line("入户补键：" + m))
            except Exception as e:
                keepauto.log_line(f"入户补键：注入层初始化失败 · {e}")
            st["keep"] = keepauto.KeepAuto(probe, injector=st["inj"], cfg_get=lambda: win.cfg)
            # 点锁（T4）：只读 LockReader + 决策引擎（发滚轮；默认关，开关在右键菜单）
            try:
                from .lockio import LockReader
                st["diansuo"] = diansuo.DiansuoEngine(
                    LockReader(probe), injector=st["inj"], cfg_get=lambda: win.cfg,
                    log=lambda m: keepauto.log_line("点锁 " + m, ds_log_path),
                    on_auto_off=win._auto_disable_diansuo)
                win.ds_engine = st["diansuo"]
            except Exception as e:
                st["diansuo"] = None
                keepauto.log_line(f"点锁初始化失败 · {e}", ds_log_path)
            st["pid"] = t.pid
            return True
        except Exception as e:
            win.set_status(f"连接失败：{e}", "#e07070")
            return False

    def tick():
        if st["probe"] is None:
            now = time.time()
            if now >= st["next_try"]:
                st["next_try"] = now + 2.0
                if not connect():
                    return
            else:
                return
        try:
            ensure_live_injector(st, log=lambda m: keepauto.log_line("注入自愈：" + m))
        except Exception:
            pass
        probe, fight = st["probe"], st["fight"]
        frames, state = probe.sample()
        st["frames"] = frames
        gear_d = st.get("gear")
        grav = 9.81
        if gear_d is not None:
            try:
                grav = gear_d.gravity() or 9.81
            except Exception:
                grav = 9.81

        def rod_load(fset):
            # 与拉力诊断「当前负荷」同源：set+208 受力对象 +16 load(N) / g
            if gear_d is None:
                return None
            try:
                fi = gear_d.force_input(fset)
                if fi and grav:
                    kg = float(fi["load"]) / float(grav)
                    if 0.0 <= kg < 100000.0:
                        return kg
            except Exception:
                pass
            return None

        cards = []
        _now = time.time()
        _cur_sets = {f.set_address for f in frames}
        for k in list(wait_since.keys()):
            if k not in _cur_sets:
                wait_since.pop(k, None)
        for i, f in enumerate(frames):
            _slot = probe.slot_of(f.set_address)
            _label = f"{_slot}号竿" if _slot else f"竿{_seen_rank(st, f.set_address)}"
            _load = rod_load(f.set_address)
            if f.actor == 0:
                _t0 = wait_since.setdefault(f.set_address, _now)
                cards.append(RodCardData(rod=_label, state="等待上钩", name=None, grade=0, unknown=False,
                                         line_out=f.line_out, bait_depth=f.bait_depth, load=_load,
                                         wait_sec=max(0.0, _now - _t0)))
                continue
            wait_since.pop(f.set_address, None)
            d = RodCardData(rod=_label, state="搏鱼中" if f.state == 2 else "已上鱼",
                            stamina=f.stamina_pct, line_out=f.line_out, depth=f.depth, bait_depth=f.bait_depth,
                            distance=f.distance, speed=f.speed, grade=0, load=_load)
            if f.actor:
                fs = fight.read(f.set_address, f.actor)
                if fs is not None:
                    r = species.resolve_display(fs.species_id)
                    d.species_key = fs.species_id; d.name = r["name"]; d.unknown = not r["known"]
                    d.rarity = r["rarity"]; d.weight_g = (fs.weight_g or 0) or None
                    d.grade = species.grade_of(fs.species_id, fs.weight_g, r["name"]) if fs.weight_g else 0
            cards.append(d)
        if st.get("keep") is not None:
            try:
                st["keep"].observe(frames, [c.grade for c in cards])
            except Exception:
                pass
        win.set_frames(cards)
        win.set_status((state if state != "ready" else f"已连接 · 鱼竿 {len(cards)} 根") + win.keep_suffix())

    tm = QTimer(win); tm.timeout.connect(tick); tm.start(400)
    # 入户补键独立 50ms 轮询（卡片只活 0.4~1.8 秒，跟着 400ms 主节拍会漏）
    def keep_tick():
        ka = st.get("keep")
        if ka is not None:
            try:
                ka.poll()
            except Exception:
                pass
    kt = QTimer(win); kt.timeout.connect(keep_tick); kt.start(50)
    # 点锁独立 50ms 轮询（泄压响应快；纯读内存开销很小，复用主采样帧判断搏斗状态）
    def ds_tick():
        eng = st.get("diansuo")
        if eng is None:
            return
        try:
            eng.tick(st.get("frames") or [])
        except Exception as e:
            keepauto.log_line("点锁 tick 异常：%s" % e, ds_log_path)
            try:
                eng._fault("内部异常")
            except Exception:
                pass
        win._refresh_status()
    dt = QTimer(win); dt.timeout.connect(ds_tick); dt.start(50)

    def _on_quit():
        eng = st.get("diansuo")
        if eng is not None:
            try:
                eng.shutdown()
            except Exception:
                pass
        inj = st.get("inj")
        if inj is not None:
            try:
                inj.close()
            except Exception:
                pass
    QApplication.instance().aboutToQuit.connect(_on_quit)
    _install_hotkey_learn(win, st)
    tick()
    return tm


def _seen_rank(st: dict, set_addr: int) -> int:
    seen = st["seen"]
    if set_addr not in seen:
        seen.append(set_addr)
    return seen.index(set_addr) + 1


def _install_hotkey_learn(win, st: dict):
    """数字键 1..9 学习竿号：按下后等手持钓组真的切过去（最多 1.5 秒），把新钓组记成该号竿。

    只读：GetAsyncKeyState 取按键状态 + 读内存里的 Fisher+224，不往游戏发任何键。
    """
    import ctypes
    from ctypes import wintypes
    import time as _time
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    state = {"down": set(), "pend": []}      # pend: [{"slot": k, "old": set_addr, "deadline": t}]

    def fg_pid() -> int:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return 0
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def poll():
        probe = st.get("probe")
        if probe is None or not st.get("pid"):
            return
        now = _time.monotonic()
        if fg_pid() == st["pid"]:
            for slot in range(1, 10):
                vk = 0x30 + slot
                if user32.GetAsyncKeyState(vk) & 0x8000:
                    if slot not in state["down"]:
                        state["down"].add(slot)
                        state["pend"].append({"slot": slot, "old": probe.held_set(), "deadline": now + 1.5})
                else:
                    state["down"].discard(slot)
        else:
            state["down"].clear()
        if not state["pend"]:
            return
        held = probe.held_set()
        keep = []
        for p in state["pend"]:
            if held and held != p["old"]:
                # 手持真的换了 → 这个新钓组就是按下的那个号
                probe.note_slot_key(p["slot"], held)
                continue
            if now >= p["deadline"]:
                # 没等到切换（可能本来就拿着这根）→ 记到当前手持上（记住原值避免错绑）
                if held and p["old"]:
                    probe.note_slot_key(p["slot"], p["old"])
                continue
            keep.append(p)
        state["pend"] = keep

    kt = QTimer(win); kt.timeout.connect(poll); kt.start(60)
    return kt


def _ensure_fonts():
    """无桌面会话（offscreen/服务）里 Qt 可能一个字体都没有，手动挂微软雅黑兜底。"""
    from PySide6.QtGui import QFontDatabase
    if "Microsoft YaHei UI" in QFontDatabase.families():
        return
    for f in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simsun.ttc"):
        if os.path.exists(f):
            QFontDatabase.addApplicationFont(f)


def _setup_tray(app, win, ico_path: str = ""):
    """右下角系统托盘图标：左键单击显隐主窗口，右键弹出与卡片完全一致的右键菜单。"""
    from PySide6.QtWidgets import QSystemTrayIcon
    from PySide6.QtGui import QIcon, QCursor
    if not QSystemTrayIcon.isSystemTrayAvailable():
        return None
    icon = QIcon(ico_path) if ico_path and os.path.isfile(ico_path) else app.windowIcon()
    tray = QSystemTrayIcon(icon, app)
    tray.setToolTip("RF4鱼显雷达")

    def _toggle_win():
        if win.isVisible():
            win.hide()
        else:
            win.show()
            win.raise_()

    def _on_activated(reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            _toggle_win()
        elif reason == QSystemTrayIcon.ActivationReason.Context:
            m = win.build_menu()
            tray._active_menu = m       # 防模态 exec 期间被 Python GC 回收
            try:
                m.exec(QCursor.pos())
            finally:
                tray._active_menu = None

    tray.activated.connect(_on_activated)
    tray.show()
    win.tray_icon = tray                # 挂到窗口属性防 GC，并便于状态查询
    app.aboutToQuit.connect(tray.hide)  # 退出时先撤托盘图标，避免右下角残留僵尸图标
    return tray


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rf4next.app")
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--shot", default="", help="截图保存路径后退出")
    ap.add_argument("--horizontal", action="store_true")
    args = ap.parse_args(argv)
    if args.shot:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication(sys.argv)
    from PySide6.QtGui import QIcon
    from . import paths as _paths
    _ico = os.path.join(_paths.RF_DATA, "app.ico")
    if os.path.isfile(_ico):
        app.setWindowIcon(QIcon(_ico))
    # 鱼显卡片是 Qt.Tool 窗口，不计入「最后一个窗口」；不关这个开关的话，关掉诊断/鱼种管理
    # 这类普通窗口后 Qt 会以为没窗口了 → 直接退出整个鱼显。退出只由右键「退出」触发。
    app.setQuitOnLastWindowClosed(False)
    _ensure_fonts()
    win = RadarWindow(horizontal=args.horizontal)
    win.resize(340, 420)
    if not _apply_rel_pos(win, "win_rx", "win_ry"):
        # 从未存过位置时不放正中间挡视野，默认靠屏幕右上
        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            ag = scr.availableGeometry()
            win.move(ag.right() - win.width() - 40, ag.top() + 60)
    win.show()
    _setup_tray(app, win, _ico)
    feeder = DemoFeeder()
    if args.demo or args.shot:
        win.demo_mode = True

        def tick_demo():
            win.set_frames(feeder.frames())
            feeder.tick += 1
            win.set_status(f"演示模式 · 已连接 · 鱼竿 3 根" + win.keep_suffix())
        tick_demo()
        tm = QTimer(win); tm.timeout.connect(tick_demo); tm.start(1200)
    elif args.live:
        run_live(win)
    if not args.shot:
        win.set_hotkeys_enabled(True)
        win._flash_msg = ""   # 启动时不闪提示，保持状态栏干净
        win._render_status()
        app.aboutToQuit.connect(lambda: win._hk.stop() if win._hk is not None else None)
    if args.shot:
        def save():
            win.grab().save(args.shot)
            app.quit()
        QTimer.singleShot(300, save)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
