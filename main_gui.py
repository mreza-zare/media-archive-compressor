"""RTL Persian PyQt5 desktop GUI for Video Archive Compressor."""

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List

from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QObject
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import config
from engine import (
    VALID_PRESETS,
    CompressionEngine,
    RunOptions,
    build_queue,
    effective_preset,
    export_csv,
    get_drive_free_gb,
    item_status,
    load_plan,
    load_state,
    save_state,
)

STATUS_FA = {
    "PENDING": "در انتظار",
    "ENCODING": "در حال انکود",
    "VERIFYING": "بررسی سلامت",
    "REPLACING": "جایگزینی امن",
    "DONE": "تکمیل‌شده",
    "HOLD": "نیاز به بررسی",
    "FAILED": "خطا",
    "SKIPPED": "رد‌شده",
}

STATUS_COLOR = {
    "PENDING": "#64748b",
    "ENCODING": "#3b82f6",
    "VERIFYING": "#a855f7",
    "REPLACING": "#06b6d4",
    "DONE": "#16a34a",
    "HOLD": "#d97706",
    "FAILED": "#dc2626",
    "SKIPPED": "#475569",
}

PRESET_COLOR = {
    "WHITEBOARD_FAINT": "#d97706",
    "TALKING_HEAD": "#16a34a",
    "ROOM_MIXED": "#7c3aed",
    "SCREEN_SHARE": "#2563eb",
    "COPY_VIDEO": "#0d9488",
    "SKIP": "#475569",
}

STYLE = """
QMainWindow, QWidget {
    background-color: #0f172a;
    color: #e2e8f0;
    font-family: "Segoe UI", Tahoma, sans-serif;
    font-size: 9.5pt;
}
QFrame#card {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 10px;
}
QLabel#kpiTitle { color: #94a3b8; font-size: 8.5pt; }
QLabel#kpiValue { color: #f8fafc; font-size: 13pt; font-weight: 700; }
QLabel#sectionTitle { color: #f8fafc; font-size: 10pt; font-weight: 700; }
QPushButton {
    background-color: #334155; color: #f8fafc;
    border: 1px solid #475569; border-radius: 7px;
    padding: 7px 14px; font-weight: 600;
}
QPushButton:hover { background-color: #475569; }
QPushButton:disabled { background-color: #1e293b; color: #64748b; border-color: #334155; }
QPushButton#btnStart { background-color: #16a34a; border-color: #15803d; }
QPushButton#btnStart:hover { background-color: #15803d; }
QPushButton#btnPause { background-color: #d97706; border-color: #b45309; }
QPushButton#btnPause:hover { background-color: #b45309; }
QPushButton#btnStop { background-color: #475569; border-color: #64748b; }
QPushButton#btnCancel { background-color: #b91c1c; border-color: #991b1b; }
QPushButton#btnCancel:hover { background-color: #991b1b; }
QComboBox {
    background-color: #0f172a; color: #f8fafc;
    border: 1px solid #475569; border-radius: 6px; padding: 4px 8px;
}
QComboBox QAbstractItemView {
    background-color: #1e293b; color: #f8fafc; selection-background-color: #2563eb;
}
QProgressBar {
    background-color: #0f172a; border: 1px solid #334155; border-radius: 6px;
    text-align: center; color: #f8fafc; font-weight: 600; min-height: 20px;
}
QProgressBar::chunk { background-color: #2563eb; border-radius: 5px; }
QProgressBar#totalBar::chunk { background-color: #16a34a; }
QTableWidget {
    background-color: #1e293b; alternate-background-color: #162032;
    border: 1px solid #334155; border-radius: 8px;
    gridline-color: #293548; selection-background-color: #1d4ed8;
}
QHeaderView::section {
    background-color: #0f172a; color: #cbd5e1; border: 0;
    border-bottom: 1px solid #334155; border-left: 1px solid #293548;
    padding: 6px; font-weight: 700;
}
QPlainTextEdit {
    background-color: #020617; color: #cbd5e1;
    border: 1px solid #334155; border-radius: 8px;
    font-family: Consolas, "Courier New", monospace; font-size: 8.5pt;
}
QCheckBox { spacing: 6px; }
"""


def fmt_time(sec: float) -> str:
    sec = max(0, int(sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def _open_path(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(str(path))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


class Bridge(QObject):
    log = pyqtSignal(str)
    item_update = pyqtSignal(int, str, dict)
    progress = pyqtSignal(int, str, float, float, float, float, float)
    queue_state = pyqtSignal(str)
    finished = pyqtSignal(dict)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Video Archive Compressor — فشرده‌ساز ایمن ویدئو")
        self.setLayoutDirection(Qt.RightToLeft)
        self.resize(1340, 860)
        self.setMinimumSize(1120, 700)

        self.videos: List[dict] = load_plan() if config.PLAN_JSON.exists() else []
        self.video_by_idx: Dict[int, dict] = {v["idx"]: v for v in self.videos}
        self.state: dict = load_state()
        self.row_by_idx: Dict[int, int] = {}
        self.active_idx: int = -1

        self.bridge = Bridge()
        self.bridge.log.connect(self._append_log)
        self.bridge.item_update.connect(self._on_item_update)
        self.bridge.progress.connect(self._on_progress)
        self.bridge.queue_state.connect(self._on_queue_state)
        self.bridge.finished.connect(self._on_finished)

        self.engine = CompressionEngine(
            on_log=self.bridge.log.emit,
            on_item_update=self.bridge.item_update.emit,
            on_progress=self.bridge.progress.emit,
            on_queue_state=self.bridge.queue_state.emit,
            on_finished=self.bridge.finished.emit,
        )

        self._build_ui()
        self._populate_table()
        self._refresh_kpis()
        self._refresh_drives()

        self.drive_timer = QTimer(self)
        self.drive_timer.timeout.connect(self._refresh_drives)
        self.drive_timer.start(8000)

        if self.videos:
            self._append_log(f"آماده: {len(self.videos)} ویدئو از {config.PLAN_JSON} بارگذاری شد.")
        else:
            self._append_log(f"هشدار: فایل برنامه پیدا نشد: {config.PLAN_JSON}")

    def _make_kpi(self, title: str, value: str):
        f = QFrame()
        f.setObjectName("card")
        lay = QVBoxLayout(f)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(3)
        lbl_t = QLabel(title)
        lbl_t.setObjectName("kpiTitle")
        lbl_v = QLabel(value)
        lbl_v.setObjectName("kpiValue")
        lay.addWidget(lbl_t)
        lay.addWidget(lbl_v)
        return f, lbl_v

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(10)
        c1, self.lbl_kpi_done = self._make_kpi("پیشرفت کل", "0 / 0")
        c2, self.lbl_kpi_saved = self._make_kpi("صرفه‌جویی واقعی تا الان", "0.00 GB")
        c3, self.lbl_kpi_eta = self._make_kpi("زمان تخمینی باقی‌مانده", "—")
        c4, self.lbl_kpi_drives = self._make_kpi("فضای آزاد درایوها", "—")
        c5, self.lbl_kpi_status = self._make_kpi("وضعیت صف", "آماده")
        for c in (c1, c2, c3, c4, c5):
            kpi_row.addWidget(c, 1)
        root.addLayout(kpi_row)

        self.total_bar = QProgressBar()
        self.total_bar.setObjectName("totalBar")
        self.total_bar.setFormat("%p% تکمیل‌شده")
        root.addWidget(self.total_bar)

        ctrl_frame = QFrame()
        ctrl_frame.setObjectName("card")
        ctrl_lay = QVBoxLayout(ctrl_frame)
        ctrl_lay.setContentsMargins(12, 10, 12, 10)
        ctrl_lay.setSpacing(8)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_start = QPushButton("▶ شروع / ادامه")
        self.btn_start.setObjectName("btnStart")
        self.btn_start.clicked.connect(self._on_start)

        self.btn_pause = QPushButton("⏸ مکث فوری")
        self.btn_pause.setObjectName("btnPause")
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self._on_pause)

        self.btn_stop = QPushButton("⏹ توقف پس از فایل جاری")
        self.btn_stop.setObjectName("btnStop")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._on_stop_after_current)

        self.btn_cancel = QPushButton("✖ لغو فوری فایل جاری")
        self.btn_cancel.setObjectName("btnCancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._on_cancel_current)

        btn_row.addWidget(self.btn_start)
        btn_row.addWidget(self.btn_pause)
        btn_row.addWidget(self.btn_stop)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addStretch(1)

        self.chk_low_cpu = QCheckBox("حالت آرام (اولویت CPU پایین)")
        self.chk_no_sleep = QCheckBox("جلوگیری از Sleep سیستم")
        self.chk_no_sleep.setChecked(True)
        btn_row.addWidget(self.chk_low_cpu)
        btn_row.addWidget(self.chk_no_sleep)
        ctrl_lay.addLayout(btn_row)

        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)
        opt_row.addWidget(QLabel("محدوده اجرا:"))
        self.cmb_scope = QComboBox()
        self.cmb_scope.addItem("فاز ۲: فقط COPY_VIDEO (تصویر دست‌نخورده)", "PHASE2")
        self.cmb_scope.addItem("فاز ۳: کل فایل‌های باقی‌مانده", "ALL_PENDING")
        self.cmb_scope.addItem("فقط پوشه فیلترشده", "GROUP")
        self.cmb_scope.addItem("فقط ردیف‌های انتخاب‌شده در جدول", "SELECTED")
        opt_row.addWidget(self.cmb_scope)

        opt_row.addWidget(QLabel("ترتیب:"))
        self.cmb_order = QComboBox()
        self.cmb_order.addItem("اول سریع‌ها (COPY_VIDEO)", "FAST_FIRST")
        self.cmb_order.addItem("بیشترین صرفه‌جویی اول", "SAVINGS_FIRST")
        self.cmb_order.addItem("به ترتیب لیست", "INDEX")
        opt_row.addWidget(self.cmb_order)

        opt_row.addWidget(QLabel("نسخه قدیمی:"))
        self.cmb_backup = QComboBox()
        self.cmb_backup.addItem("حذف خودکار پس از تأیید کامل و SHA-256", False)
        self.cmb_backup.addItem("نگهداری در پوشه _backup_originals", True)
        opt_row.addWidget(self.cmb_backup)
        opt_row.addStretch(1)
        ctrl_lay.addLayout(opt_row)
        root.addWidget(ctrl_frame)

        act_frame = QFrame()
        act_frame.setObjectName("card")
        act_lay = QVBoxLayout(act_frame)
        act_lay.setContentsMargins(12, 8, 12, 8)
        act_lay.setSpacing(5)
        top_act = QHBoxLayout()
        self.lbl_active_name = QLabel("فایل جاری: —")
        self.lbl_active_name.setObjectName("sectionTitle")
        self.lbl_active_stats = QLabel("")
        self.lbl_active_stats.setStyleSheet("color:#94a3b8;")
        top_act.addWidget(self.lbl_active_name, 1)
        top_act.addWidget(self.lbl_active_stats)
        act_lay.addLayout(top_act)
        self.cur_bar = QProgressBar()
        self.cur_bar.setFormat("آماده")
        act_lay.addWidget(self.cur_bar)
        root.addWidget(act_frame)

        filt_row = QHBoxLayout()
        filt_row.setSpacing(8)
        filt_row.addWidget(QLabel("فیلتر پوشه:"))
        self.cmb_group_filter = QComboBox()
        self.cmb_group_filter.addItem("همه پوشه‌ها", "ALL")
        for g in sorted({v["group"] for v in self.videos}):
            self.cmb_group_filter.addItem(g, g)
        self.cmb_group_filter.currentIndexChanged.connect(self._apply_filters)
        filt_row.addWidget(self.cmb_group_filter, 1)

        filt_row.addWidget(QLabel("پروفایل:"))
        self.cmb_preset_filter = QComboBox()
        self.cmb_preset_filter.addItem("همه پروفایل‌ها", "ALL")
        for p in VALID_PRESETS:
            self.cmb_preset_filter.addItem(p, p)
        self.cmb_preset_filter.currentIndexChanged.connect(self._apply_filters)
        filt_row.addWidget(self.cmb_preset_filter)

        filt_row.addWidget(QLabel("وضعیت:"))
        self.cmb_status_filter = QComboBox()
        self.cmb_status_filter.addItem("همه وضعیت‌ها", "ALL")
        for code, fa in STATUS_FA.items():
            self.cmb_status_filter.addItem(fa, code)
        self.cmb_status_filter.currentIndexChanged.connect(self._apply_filters)
        filt_row.addWidget(self.cmb_status_filter)

        btn_reset_filt = QPushButton("پاک کردن فیلتر")
        btn_reset_filt.clicked.connect(self._reset_filters)
        filt_row.addWidget(btn_reset_filt)
        root.addLayout(filt_row)

        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels([
            "#", "نام فایل", "پوشه", "وضعیت", "پروفایل (قابل ویرایش)",
            "قبل (MB)", "تخمین / واقعی (MB)", "صرفه‌جویی", "زمان تخمینی / واقعی"
        ])
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._on_context_menu)
        self.table.cellDoubleClicked.connect(self._on_double_click)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)

        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.Interactive)
        self.table.setColumnWidth(2, 230)
        for col in (3, 4, 5, 6, 7, 8):
            hh.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        root.addWidget(self.table, 1)

        util_row = QHBoxLayout()
        btn_toggle_log = QPushButton("نمایش / پنهان کردن گزارش لحظه‌ای")
        btn_toggle_log.clicked.connect(lambda: self.log_box.setVisible(not self.log_box.isVisible()))
        btn_open_html = QPushButton("باز کردن گالری تصویری (video_plan.html)")
        btn_open_html.clicked.connect(lambda: self._open_file_in_os(config.PLAN_DIR / "video_plan.html"))
        btn_open_csv = QPushButton("باز کردن گزارش CSV")
        btn_open_csv.clicked.connect(self._open_csv)
        util_row.addWidget(btn_toggle_log)
        util_row.addStretch(1)
        util_row.addWidget(btn_open_html)
        util_row.addWidget(btn_open_csv)
        root.addLayout(util_row)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(135)
        root.addWidget(self.log_box)

    def _populate_table(self):
        self.table.setRowCount(len(self.videos))
        self.row_by_idx.clear()
        for row, v in enumerate(self.videos):
            idx = v["idx"]
            self.row_by_idx[idx] = row
            it_id = QTableWidgetItem(f"{idx:03d}")
            it_id.setData(Qt.UserRole, idx)
            it_id.setTextAlignment(Qt.AlignCenter)

            it_name = QTableWidgetItem(v["name"])
            it_name.setToolTip(f"{v['path']}\n\n{v.get('reason_fa','')}\nAudio: {v.get('audio_note','')}")
            it_grp = QTableWidgetItem(v["group"])
            it_status = QTableWidgetItem("")
            it_status.setTextAlignment(Qt.AlignCenter)

            cmb = QComboBox()
            cmb.setMinimumWidth(148)
            cmb.addItems(VALID_PRESETS)
            cur_p = effective_preset(v, self.state)
            cmb.setCurrentText(cur_p)
            cmb.setStyleSheet(f"QComboBox {{ border: 1px solid {PRESET_COLOR.get(cur_p, '#475569')}; }}")
            cmb.currentTextChanged.connect(lambda val, i=idx, c=cmb: self._on_preset_changed(i, val, c))

            for col_idx, it in ((0, it_id), (1, it_name), (2, it_grp), (3, it_status)):
                self.table.setItem(row, col_idx, it)
            self.table.setCellWidget(row, 4, cmb)
            for col_idx, txt in ((5, f"{v['orig_mb']:.1f}"), (6, ""), (7, ""), (8, "")):
                cell = QTableWidgetItem(txt)
                cell.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row, col_idx, cell)
            self._update_row_cells(idx)
        self._apply_filters()

    def _update_row_cells(self, idx: int):
        row = self.row_by_idx.get(idx)
        if row is None:
            return
        v = self.video_by_idx[idx]
        entry = self.state["items"].get(str(idx), {})
        status = item_status(v, self.state)
        it_st = self.table.item(row, 3)
        it_st.setText(STATUS_FA.get(status, status))
        it_st.setBackground(QColor(STATUS_COLOR.get(status, "#475569")))
        it_st.setForeground(QColor("#ffffff"))
        if entry.get("note"):
            it_st.setToolTip(entry["note"])

        if status == "DONE" and "actual_mb" in entry:
            self.table.item(row, 6).setText(f"{entry['actual_mb']:.1f} (واقعی)")
            self.table.item(row, 7).setText(f"-{entry.get('saved_pct', 0):.1f}% ({entry.get('saved_mb', 0):.0f} MB)")
            self.table.item(row, 8).setText(f"{entry.get('elapsed_s', 0)/60:.1f} دقیقه")
        else:
            self.table.item(row, 6).setText(f"~{v['est_mb']:.1f}")
            self.table.item(row, 7).setText(f"-{v['est_saved_pct']:.1f}%")
            self.table.item(row, 8).setText(f"~{v['est_encode_min']:.0f} دقیقه")

        cmb = self.table.cellWidget(row, 4)
        if cmb:
            cmb.setEnabled(status not in ("DONE", "ENCODING", "VERIFYING", "REPLACING"))

    def _on_preset_changed(self, idx: int, new_preset: str, cmb: QComboBox):
        k = str(idx)
        orig_p = self.video_by_idx[idx]["preset"]
        if new_preset == orig_p:
            self.state["preset_overrides"].pop(k, None)
        else:
            self.state["preset_overrides"][k] = new_preset
        if new_preset == "SKIP" and self.state["items"].get(k, {}).get("status") != "DONE":
            self.state["items"].setdefault(k, {})["status"] = "SKIPPED"
        elif self.state["items"].get(k, {}).get("status") == "SKIPPED":
            self.state["items"][k]["status"] = "PENDING"
        cmb.setStyleSheet(f"QComboBox {{ border: 1px solid {PRESET_COLOR.get(new_preset, '#475569')}; }}")
        save_state(self.state)
        self._update_row_cells(idx)
        self._refresh_kpis()
        self._append_log(f"پروفایل #{idx:03d} به {new_preset} تغییر کرد.")

    def _apply_filters(self):
        fg = self.cmb_group_filter.currentData()
        fp = self.cmb_preset_filter.currentData()
        fs = self.cmb_status_filter.currentData()
        for row, v in enumerate(self.videos):
            p = effective_preset(v, self.state)
            st = item_status(v, self.state)
            show = (fg == "ALL" or v["group"] == fg) and (fp == "ALL" or p == fp) and (fs == "ALL" or st == fs)
            self.table.setRowHidden(row, not show)

    def _reset_filters(self):
        self.cmb_group_filter.setCurrentIndex(0)
        self.cmb_preset_filter.setCurrentIndex(0)
        self.cmb_status_filter.setCurrentIndex(0)

    def _refresh_kpis(self):
        total = len(self.videos)
        done = 0
        saved_mb = 0.0
        rem_min = 0.0
        for v in self.videos:
            st = item_status(v, self.state)
            entry = self.state["items"].get(str(v["idx"]), {})
            if st == "DONE":
                done += 1
                saved_mb += float(entry.get("saved_mb", 0.0))
            elif st in ("PENDING", "ENCODING", "VERIFYING", "REPLACING"):
                if effective_preset(v, self.state) != "SKIP":
                    rem_min += float(v.get("est_encode_min", 0.0))
        self.lbl_kpi_done.setText(f"{done} / {total}")
        self.lbl_kpi_saved.setText(f"{saved_mb/1024:.2f} GB")
        self.lbl_kpi_eta.setText(f"~{rem_min/60:.1f} ساعت" if rem_min > 0 else ("تکمیل" if total else "—"))
        self.total_bar.setValue(int(done / total * 100) if total else 0)
        self.total_bar.setFormat(f"{done} از {total} فایل (%p%)")

    def _refresh_drives(self):
        targets = []
        seen = set()
        for p in [str(config.STAGING_DIR)] + [str(v.get("drive") or Path(v["path"]).drive) for v in self.videos]:
            key = p[:2].upper() if len(p) >= 2 and p[1] == ":" else p
            if key and key not in seen:
                seen.add(key)
                targets.append((key, p))
        parts = []
        for label, target in sorted(targets):
            gb = get_drive_free_gb(target)
            if gb is not None:
                parts.append(f"{label} {gb:.1f}G")
        self.lbl_kpi_drives.setText(" | ".join(parts) if parts else "—")

    def _on_start(self):
        if self.engine.is_running:
            if self.engine.is_paused:
                self.engine.toggle_pause()
            return
        scope = self.cmb_scope.currentData()
        order = self.cmb_order.currentData()
        fg = self.cmb_group_filter.currentData()
        sel_indices = [
            self.table.item(r.row(), 0).data(Qt.UserRole)
            for r in self.table.selectionModel().selectedRows()
        ]
        queue = build_queue(self.videos, self.state, scope=scope, order=order, group=fg, indices=sel_indices)
        if not queue:
            QMessageBox.information(self, "صف خالی", "هیچ فایل در انتظاری با فیلتر/محدوده انتخاب‌شده وجود ندارد.")
            return
        est_h = sum(float(v["est_encode_min"]) for v in queue) / 60.0
        est_g = sum(float(v["est_saved_mb"]) for v in queue) / 1024.0
        backup = bool(self.cmb_backup.currentData())
        mode_txt = "نگهداری نسخه قدیمی در _backup_originals" if backup else "حذف خودکار نسخه قدیمی پس از تأیید کامل و SHA-256"
        ans = QMessageBox.question(
            self,
            "تأیید شروع صف",
            f"تعداد فایل در صف: {len(queue)}\n"
            f"صرفه‌جویی تخمینی: ~{est_g:.2f} GB\n"
            f"زمان تخمینی: ~{est_h:.1f} ساعت\n"
            f"حالت فایل قدیمی: {mode_txt}\n\n"
            "شروع شود؟",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if ans != QMessageBox.Yes:
            return
        opts = RunOptions(
            keep_backup=backup,
            low_priority=self.chk_low_cpu.isChecked(),
            prevent_sleep=self.chk_no_sleep.isChecked(),
        )
        if not self.engine.start(queue, self.state, self.videos, opts):
            QMessageBox.warning(self, "قفل اجرا", "یک پردازش دیگر (GUI یا MCP) هم‌اکنون در حال اجراست.")

    def _on_pause(self):
        paused = self.engine.toggle_pause()
        self.btn_pause.setText("▶ ادامه" if paused else "⏸ مکث فوری")

    def _on_stop_after_current(self):
        self.engine.request_stop_after_current()
        self.btn_stop.setEnabled(False)

    def _on_cancel_current(self):
        ans = QMessageBox.warning(
            self,
            "لغو فوری فایل جاری",
            "فایل جاری متوقف و فایل موقتش پاک می‌شود (نسخه اصلی کاملاً سالم می‌ماند).\nمطمئنید؟",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans == QMessageBox.Yes:
            self.engine.request_cancel_current()

    def _on_queue_state(self, code: str):
        labels = {
            "IDLE": "آماده",
            "RUNNING": "در حال پردازش",
            "PAUSED": "مکث موقت",
            "STOPPING_AFTER_CURRENT": "توقف پس از فایل جاری",
        }
        self.lbl_kpi_status.setText(labels.get(code, code))
        running = code != "IDLE"
        self.btn_start.setEnabled(not running)
        self.btn_pause.setEnabled(running)
        self.btn_stop.setEnabled(running and code != "STOPPING_AFTER_CURRENT")
        self.btn_cancel.setEnabled(running)
        if not running:
            self.btn_pause.setText("⏸ مکث فوری")
            self.lbl_active_name.setText("فایل جاری: —")
            self.lbl_active_stats.setText("")
            self.cur_bar.setValue(0)
            self.cur_bar.setFormat("آماده")

    def _on_item_update(self, idx: int, status: str, entry: dict):
        self.state["items"][str(idx)] = entry
        self._update_row_cells(idx)
        self._refresh_kpis()
        self._refresh_drives()
        self._apply_filters()

    def _on_progress(self, idx: int, stage: str, pct: float, spd: float, elapsed: float, eta: float, cur_mb: float):
        v = self.video_by_idx.get(idx)
        if not v:
            return
        if self.active_idx != idx:
            self.active_idx = idx
            row = self.row_by_idx.get(idx)
            if row is not None:
                self.table.scrollToItem(self.table.item(row, 0))
        self.lbl_active_name.setText(f"#{idx:03d} — {v['name']} ({effective_preset(v, self.state)})")
        if pct > 0 and spd > 0:
            self.cur_bar.setValue(int(pct))
            self.cur_bar.setFormat(f"{stage} — {pct:.1f}%")
            self.lbl_active_stats.setText(
                f"سرعت: {spd:.1f}× | سپری‌شده: {fmt_time(elapsed)} | باقی‌مانده: {fmt_time(eta)} | "
                f"خروجی تا الان: {cur_mb:.1f} / {v['orig_mb']:.1f} MB"
            )
        else:
            self.cur_bar.setFormat(f"{stage} — سپری‌شده: {fmt_time(elapsed)}")
            self.lbl_active_stats.setText(f"اصل: {v['orig_mb']:.1f} MB")

    def _on_finished(self, summary: dict):
        self._refresh_kpis()
        self._refresh_drives()
        self._append_log(
            f"■ توقف صف — تکمیل‌شده: {summary['done']} | HOLD: {summary['hold']} | "
            f"خطا: {summary['failed']} | آزادشده: {summary['freed_mb']/1024:.2f} GB"
        )
        try:
            export_csv(self.videos, self.state)
        except Exception:
            pass

    def _append_log(self, text: str):
        self.log_box.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {text}")

    def _on_double_click(self, row: int, col: int):
        idx = self.table.item(row, 0).data(Qt.UserRole)
        v = self.video_by_idx[idx]
        if v.get("clip"):
            self._open_file_in_os(config.PLAN_DIR / v["clip"])

    def _on_context_menu(self, pos):
        item = self.table.itemAt(pos)
        if not item:
            return
        row = item.row()
        idx = self.table.item(row, 0).data(Qt.UserRole)
        v = self.video_by_idx[idx]
        menu = QMenu(self)
        act_clip = menu.addAction("▶ پخش کلیپ پیش‌نمایش")
        act_thumb = menu.addAction("🖼 مشاهده تصویر بندانگشتی")
        act_dir = menu.addAction("📂 باز کردن پوشه فایل")
        menu.addSeparator()
        act_retry = menu.addAction("↻ بازنشانی وضعیت به «در انتظار»")
        act_skip = menu.addAction("⏭ رد کردن (SKIP)")

        chosen = menu.exec_(self.table.viewport().mapToGlobal(pos))
        if chosen == act_clip and v.get("clip"):
            self._open_file_in_os(config.PLAN_DIR / v["clip"])
        elif chosen == act_thumb and v.get("thumb"):
            self._open_file_in_os(config.PLAN_DIR / v["thumb"])
        elif chosen == act_dir:
            target = Path(v["path"])
            if sys.platform == "win32" and target.exists():
                subprocess.Popen(["explorer", "/select,", str(target)])
            elif target.parent.exists():
                _open_path(target.parent)
        elif chosen == act_retry and item_status(v, self.state) not in ("ENCODING", "VERIFYING", "REPLACING"):
            k = str(idx)
            self.state["items"].setdefault(k, {})["status"] = "PENDING"
            self.state["items"][k]["note"] = "بازنشانی دستی برای تلاش مجدد"
            if self.state["preset_overrides"].get(k) == "SKIP":
                self.state["preset_overrides"].pop(k, None)
                self.table.cellWidget(row, 4).setCurrentText(v["preset"])
            save_state(self.state)
            self._update_row_cells(idx)
            self._refresh_kpis()
        elif chosen == act_skip and item_status(v, self.state) not in ("DONE", "ENCODING", "VERIFYING", "REPLACING"):
            self.table.cellWidget(row, 4).setCurrentText("SKIP")

    def _open_file_in_os(self, path: Path):
        if path.exists():
            _open_path(path)
        else:
            QMessageBox.warning(self, "یافت نشد", f"فایل پیدا نشد:\n{path}")

    def _open_csv(self):
        try:
            export_csv(self.videos, self.state)
        except Exception:
            pass
        self._open_file_in_os(config.REPORT_CSV)

    def closeEvent(self, event):
        if not self.engine.is_running:
            event.accept()
            return
        box = QMessageBox(self)
        box.setWindowTitle("پردازش در حال اجراست")
        box.setText("الان یک فایل در حال پردازش است. چه کار کنیم؟")
        b_cancel = box.addButton("لغو فوری و خروج (فایل اصلی سالم می‌ماند)", QMessageBox.DestructiveRole)
        b_stop = box.addButton("توقف پس از فایل جاری (پنجره باز بماند)", QMessageBox.ActionRole)
        box.addButton("ادامه پردازش", QMessageBox.RejectRole)
        box.exec_()
        if box.clickedButton() == b_cancel:
            self.engine.request_cancel_current()
            time.sleep(0.5)
            event.accept()
        elif box.clickedButton() == b_stop:
            self.engine.request_stop_after_current()
            event.ignore()
        else:
            event.ignore()


def main():
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    app.setLayoutDirection(Qt.RightToLeft)
    win = MainWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
