"""RTL Persian PyQt5 desktop GUI for Media Archive Compressor."""

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List

from PyQt5.QtCore import Qt, QSize, QTimer, pyqtSignal, QObject
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTabBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import threading
import config
from audio_engine import (
    AudioCompressionEngine,
    AudioRunOptions,
    audio_report_path,
    export_audio_csv,
    load_audio_state,
    scan_audio_folder,
    summarize_audio_state,
)
from engine import (
    DEFAULT_COOLDOWN_REST_MIN,
    DEFAULT_COOLDOWN_WORK_MIN,
    VALID_PRESETS,
    CompressionEngine,
    RunOptions,
    _safe_unlink,
    build_queue,
    cleanup_temp_files,
    compute_track_audio_action,
    effective_preset,
    export_csv,
    extract_audio_preview,
    get_drive_free_gb,
    item_status,
    load_plan,
    load_state,
    save_state,
)
from planner import analyze_video_library

STATUS_FA = {
    "PENDING": "در انتظار",
    "ENCODING": "در حال انکود",
    "VERIFYING": "بررسی سلامت",
    "REPLACING": "جایگزینی امن",
    "DONE": "تکمیل‌شده",
    "HOLD": "نیاز به بررسی",
    "FAILED": "خطا",
    "SKIPPED": "رد‌شده",
    "SKIPPED_ALREADY_LOW": "از قبل کم‌حجم (≤72k)",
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
    "SKIPPED_ALREADY_LOW": "#0d9488",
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
QLineEdit, QSpinBox {
    background-color: #0f172a; color: #f8fafc;
    border: 1px solid #475569; border-radius: 6px; padding: 5px 8px;
}
QTabWidget::pane { border: 0; top: 2px; }
QTabWidget::tab-bar { alignment: right; }
QTabBar::tab {
    background-color: #1e293b; color: #cbd5e1;
    border: 1px solid #334155; border-bottom: 0;
    border-top-left-radius: 8px; border-top-right-radius: 8px;
    padding: 8px 20px; margin-left: 6px;
}
QTabBar::tab:selected { background-color: #2563eb; color: #ffffff; border-color: #2563eb; }
"""


class WideTabBar(QTabBar):
    """Guarantees generous width/height so RTL Persian tab labels never clip on Windows."""

    def tabSizeHint(self, index: int) -> QSize:
        s = super().tabSizeHint(index)
        fm = self.fontMetrics()
        text_w = fm.horizontalAdvance(self.tabText(index))
        return QSize(max(s.width(), text_w + 56), max(s.height(), fm.height() + 20))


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
    choose_audio = pyqtSignal(object)


class PreviewBridge(QObject):
    ready = pyqtSignal(int, str, bool)


class MultiAudioDialog(QDialog):
    """Prompts the user to audition and keep/remove tracks on multi-audio videos (30s auto-default)."""

    def __init__(
        self,
        parent: QWidget,
        idx: int,
        video_name: str,
        src_path: Path,
        duration_s: float,
        audio_streams: List[dict],
        timeout_s: int = 30,
    ):
        super().__init__(parent)
        self.setWindowTitle(f"انتخاب ترک‌های صوتی — #{idx:03d}")
        self.setLayoutDirection(Qt.RightToLeft)
        self.setMinimumWidth(760)
        self.setModal(True)

        self.idx = idx
        self.src_path = src_path
        self.duration_s = duration_s
        self.audio_streams = audio_streams
        self.remaining_s = timeout_s
        self.timed_out = False
        self.selected_positions: List[int] = [0]
        self._preview_files: List[Path] = []
        self._play_buttons: Dict[int, QPushButton] = {}
        self._checks: Dict[int, QCheckBox] = {}
        self._preview_bridge = PreviewBridge()
        self._preview_bridge.ready.connect(self._on_preview_ready)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        lbl_head = QLabel(f"این ویدئو دارای {len(audio_streams)} ترک صوتی است:")
        lbl_head.setObjectName("sectionTitle")
        lbl_name = QLabel(video_name)
        lbl_name.setWordWrap(True)
        lbl_name.setLayoutDirection(Qt.LeftToRight)
        lbl_name.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lbl_name.setStyleSheet("color:#cbd5e1;")
        lay.addWidget(lbl_head)
        lay.addWidget(lbl_name)

        lbl_hint = QLabel(
            "می‌توانید نمونه ۲۰ ثانیه‌ای هر ترک را پخش و مقایسه کنید و ترک‌هایی که نمی‌خواهید را حذف کنید "
            "(حداقل یک ترک باید باقی بماند). ترک‌های باقی‌مانده طبق تنظیم استاندارد پردازش می‌شوند."
        )
        lbl_hint.setWordWrap(True)
        lbl_hint.setStyleSheet("color:#94a3b8; font-size:9pt;")
        lay.addWidget(lbl_hint)

        self.lbl_timer = QLabel("")
        self.lbl_timer.setStyleSheet("color:#fbbf24; font-weight:700;")
        lay.addWidget(self.lbl_timer)

        for i, s in enumerate(audio_streams):
            pos = int(s["pos"])
            card = QFrame()
            card.setObjectName("card")
            row = QHBoxLayout(card)
            row.setContentsMargins(14, 10, 14, 10)
            row.setSpacing(12)

            chk = QCheckBox(f"نگه داشتن و پردازش ترک {pos + 1}")
            chk.setChecked(pos == 0)
            chk.setStyleSheet("background: transparent;")
            chk.toggled.connect(lambda checked, p=pos: self._on_check_toggled(p, checked))
            self._checks[pos] = chk

            ch_txt = "mono" if s["channels"] == 1 else ("stereo" if s["channels"] == 2 else f"{s['channels']}ch")
            br_txt = f"{s['bitrate_kbps']:.0f} kbps" if s["bitrate_kbps"] else "unknown"
            sr_txt = f"{s['sample_rate']} Hz" if s["sample_rate"] else ""
            act = compute_track_audio_action(s)
            extra = " | ".join(x for x in (s.get("language", ""), s.get("title", "")) if x and x != "und")
            meta_txt = f"{s['codec'].upper()} | {ch_txt} | {br_txt} | {sr_txt} → {act}"
            if extra:
                meta_txt += f" ({extra})"
            lbl_meta = QLabel(meta_txt)
            lbl_meta.setLayoutDirection(Qt.LeftToRight)
            lbl_meta.setAlignment(Qt.AlignCenter)
            lbl_meta.setStyleSheet("background: transparent; color:#e2e8f0;")

            btn_play = QPushButton("▶ پخش نمونه")
            btn_play.clicked.connect(lambda _=False, p=pos: self._on_play_track(p))
            self._play_buttons[pos] = btn_play

            row.addWidget(chk)
            row.addWidget(lbl_meta, 1)
            row.addWidget(btn_play)
            lay.addWidget(card)

        self.lbl_warn = QLabel("")
        self.lbl_warn.setStyleSheet("color:#f87171;")
        lay.addWidget(self.lbl_warn)

        btn_row = QHBoxLayout()
        btn_default = QPushButton("اعمال پیش‌فرض (فقط ترک ۱)")
        btn_default.clicked.connect(self._apply_default)
        btn_ok = QPushButton("تأیید و ادامه پردازش")
        btn_ok.setObjectName("btnStart")
        btn_ok.clicked.connect(self._on_confirm)
        btn_row.addWidget(btn_default)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_ok)
        lay.addLayout(btn_row)

        self._sync_min_one_state()
        self._update_timer_label()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._timer.start(1000)

    def _update_timer_label(self):
        self.lbl_timer.setText(
            f"⏱ زمان باقی‌مانده تا اعمال خودکار پیش‌فرض (پردازش ترک ۱ و حذف سایر ترک‌ها): {self.remaining_s} ثانیه"
        )

    def _on_tick(self):
        self.remaining_s -= 1
        if self.remaining_s <= 0:
            self._timer.stop()
            self.timed_out = True
            self.selected_positions = [0]
            self.accept()
            return
        self._update_timer_label()

    def _checked_positions(self) -> List[int]:
        return sorted(pos for pos, chk in self._checks.items() if chk.isChecked())

    def _sync_min_one_state(self):
        checked = self._checked_positions()
        if len(checked) == 1:
            self.lbl_warn.setText("حداقل یک ترک صوتی باید باقی بماند.")
        else:
            self.lbl_warn.setText("")

    def _on_check_toggled(self, pos: int, checked: bool):
        if not checked and not self._checked_positions():
            chk = self._checks[pos]
            chk.blockSignals(True)
            chk.setChecked(True)
            chk.blockSignals(False)
            self.lbl_warn.setText("امکان حذف آخرین ترک باقی‌مانده وجود ندارد — حداقل ۱ ترک لازم است.")
            return
        self._sync_min_one_state()

    def _on_play_track(self, pos: int):
        btn = self._play_buttons[pos]
        btn.setEnabled(False)
        btn.setText("در حال آماده‌سازی...")
        out_mp3 = config.STAGING_DIR / f"preview_a{self.idx}_t{pos}.tmp.mp3"
        if out_mp3 not in self._preview_files:
            self._preview_files.append(out_mp3)

        def _worker():
            ok = extract_audio_preview(self.src_path, pos, self.duration_s, out_mp3)
            self._preview_bridge.ready.emit(pos, str(out_mp3), ok)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_preview_ready(self, pos: int, path_str: str, ok: bool):
        btn = self._play_buttons.get(pos)
        if btn:
            btn.setEnabled(True)
            btn.setText("▶ پخش نمونه")
        if ok:
            try:
                _open_path(Path(path_str))
            except Exception as e:
                self.lbl_warn.setText(f"خطا در باز کردن پخش‌کننده: {e}")
        else:
            self.lbl_warn.setText(f"استخراج نمونه صوتی ترک {pos + 1} ناموفق بود.")

    def _apply_default(self):
        self._timer.stop()
        self.timed_out = False
        self.selected_positions = [0]
        self.accept()

    def _on_confirm(self):
        checked = self._checked_positions()
        if not checked:
            self.lbl_warn.setText("حداقل یک ترک صوتی باید باقی بماند.")
            return
        self._timer.stop()
        self.timed_out = False
        self.selected_positions = checked
        self.accept()

    def reject(self):
        self._timer.stop()
        self.timed_out = False
        self.selected_positions = [0]
        super().reject()

    def closeEvent(self, event):
        self._timer.stop()
        self._cleanup_previews()
        super().closeEvent(event)

    def accept(self):
        self._timer.stop()
        self._cleanup_previews()
        super().accept()

    def _cleanup_previews(self):
        # Leave brief room if OS media player is still reading? Clean up best-effort via _safe_unlink
        for p in self._preview_files:
            _safe_unlink(p, retries=2)


class AudioBridge(QObject):
    log = pyqtSignal(str)
    item_update = pyqtSignal(str, dict)
    queue_state = pyqtSignal(str)
    finished = pyqtSignal(dict)
    scan_progress = pyqtSignal(int, int, str)
    scan_done = pyqtSignal(dict)
    scan_error = pyqtSignal(str)


class PlannerBridge(QObject):
    log = pyqtSignal(str)
    progress = pyqtSignal(int, int, str)
    done = pyqtSignal(dict)
    error = pyqtSignal(str)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Media Archive Compressor — فشرده‌ساز ایمن ویدئو")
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
        self.bridge.choose_audio.connect(self._on_choose_audio)

        self.engine = CompressionEngine(
            on_log=self.bridge.log.emit,
            on_item_update=self.bridge.item_update.emit,
            on_progress=self.bridge.progress.emit,
            on_queue_state=self.bridge.queue_state.emit,
            on_finished=self.bridge.finished.emit,
            on_choose_audio_tracks=self._request_audio_track_choice,
        )

        self.audio_state: dict = load_audio_state()
        self.audio_row_by_key: Dict[str, int] = {}
        self.audio_bridge = AudioBridge()
        self.audio_bridge.log.connect(self._audio_log)
        self.audio_bridge.item_update.connect(self._audio_on_item_update)
        self.audio_bridge.queue_state.connect(self._audio_on_queue_state)
        self.audio_bridge.finished.connect(self._audio_on_finished)
        self.audio_bridge.scan_progress.connect(self._audio_on_scan_progress)
        self.audio_bridge.scan_done.connect(self._audio_on_scan_done)
        self.audio_bridge.scan_error.connect(self._audio_on_scan_error)
        self.audio_engine = AudioCompressionEngine(
            on_log=self.audio_bridge.log.emit,
            on_item_update=self.audio_bridge.item_update.emit,
            on_queue_state=self.audio_bridge.queue_state.emit,
            on_finished=self.audio_bridge.finished.emit,
        )

        self._planner_running = False
        self._planner_stop_event = None
        self.planner_bridge = PlannerBridge()
        self.planner_bridge.log.connect(self._plan_log)
        self.planner_bridge.progress.connect(self._plan_on_progress)
        self.planner_bridge.done.connect(self._plan_on_done)
        self.planner_bridge.error.connect(self._plan_on_error)

        self._build_ui()
        self._populate_table()
        self._refresh_kpis()
        self._refresh_drives()
        self._audio_populate_table()
        self._audio_refresh_kpis()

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
        tabs = QTabWidget()
        tab_bar = WideTabBar()
        tab_bar.setExpanding(False)
        tab_bar.setDrawBase(False)
        tab_bar.setElideMode(Qt.ElideNone)
        tab_font = tab_bar.font()
        tab_font.setBold(True)
        tab_bar.setFont(tab_font)
        tabs.setTabBar(tab_bar)
        tabs.setUsesScrollButtons(False)
        self.setCentralWidget(tabs)
        video_tab = QWidget()
        tabs.addTab(video_tab, "فشرده‌سازی ویدئوها")
        root = QVBoxLayout(video_tab)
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

        cool_row = QHBoxLayout()
        cool_row.setSpacing(10)
        self.chk_cooldown = QCheckBox("استراحت دوره‌ای و خنک‌سازی")
        self.chk_cooldown.setChecked(True)
        self.chk_cooldown.setStyleSheet("background: transparent;")
        self.chk_cooldown.setToolTip(
            "برای کارهای طولانی (مثل libx265) هر x دقیقه ffmpeg موقتاً معلق (0% CPU) می‌شود تا CPU و هیت‌پایپ خنک شوند.\n"
            "پیش‌فرض پیشنهادی برای لپ‌تاپ: 45 دقیقه کار / 5 دقیقه استراحت (بهره‌وری 90%).\n"
            "تنظیم با HWiNFO64: زیر 85°C ← 60/5 یا خاموش | 85–92°C ← 45/5 | بالای 93°C یا Throttling ← 30/5 یا 25/5."
        )
        cool_row.addWidget(self.chk_cooldown)
        lbl_every = QLabel("هر")
        lbl_every.setStyleSheet("background: transparent; padding: 0 2px;")
        cool_row.addWidget(lbl_every)
        self.spn_cool_work = QSpinBox()
        self.spn_cool_work.setRange(5, 240)
        self.spn_cool_work.setValue(int(DEFAULT_COOLDOWN_WORK_MIN))
        self.spn_cool_work.setSuffix(" دقیقه کار سنگین")
        cool_row.addWidget(self.spn_cool_work)
        lbl_arrow = QLabel("←")
        lbl_arrow.setStyleSheet("background: transparent; padding: 0 2px;")
        cool_row.addWidget(lbl_arrow)
        self.spn_cool_rest = QSpinBox()
        self.spn_cool_rest.setRange(1, 60)
        self.spn_cool_rest.setValue(int(DEFAULT_COOLDOWN_REST_MIN))
        self.spn_cool_rest.setSuffix(" دقیقه استراحت")
        cool_row.addWidget(self.spn_cool_rest)
        self.chk_cooldown.toggled.connect(self.spn_cool_work.setEnabled)
        self.chk_cooldown.toggled.connect(self.spn_cool_rest.setEnabled)
        cool_row.addStretch(1)
        ctrl_lay.addLayout(cool_row)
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
        btn_cleanup = QPushButton("پاک‌سازی فایل‌های موقت")
        btn_cleanup.clicked.connect(self._on_cleanup_temp)
        util_row.addWidget(btn_toggle_log)
        util_row.addStretch(1)
        util_row.addWidget(btn_cleanup)
        util_row.addWidget(btn_open_html)
        util_row.addWidget(btn_open_csv)
        root.addLayout(util_row)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(135)
        root.addWidget(self.log_box)

        audio_tab = QWidget()
        tabs.addTab(audio_tab, "فشرده‌سازی صوتی (MP3 64k Mono)")
        self._build_audio_tab(audio_tab)

        planner_tab = QWidget()
        tabs.addTab(planner_tab, "اسکن و پلن‌ساز ویدئو")
        self._build_planner_tab(planner_tab)

    def _build_audio_tab(self, parent: QWidget):
        lay = QVBoxLayout(parent)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        scan_frame = QFrame()
        scan_frame.setObjectName("card")
        s_lay = QVBoxLayout(scan_frame)
        s_lay.setContentsMargins(12, 10, 12, 10)
        s_lay.setSpacing(6)
        srow = QHBoxLayout()
        srow.setSpacing(8)
        srow.addWidget(QLabel("پوشه فایل‌های صوتی:"))
        self.txt_audio_root = QLineEdit(self.audio_state.get("root_dir", ""))
        self.txt_audio_root.setPlaceholderText("مسیر پوشه را انتخاب کنید...")
        btn_browse = QPushButton("انتخاب پوشه...")
        btn_browse.clicked.connect(self._audio_browse)
        self.btn_audio_scan = QPushButton("🔍 اسکن و شناسایی فایل‌های صوتی")
        self.btn_audio_scan.clicked.connect(self._audio_start_scan)
        srow.addWidget(self.txt_audio_root, 1)
        srow.addWidget(btn_browse)
        srow.addWidget(self.btn_audio_scan)
        s_lay.addLayout(srow)
        self.chk_audio_shortcuts = QCheckBox("دنبال کردن شورتکات‌های ویندوز (.lnk)")
        self.chk_audio_shortcuts.setChecked(True)
        s_lay.addWidget(self.chk_audio_shortcuts)
        lay.addWidget(scan_frame)

        akpi = QHBoxLayout()
        akpi.setSpacing(10)
        ac1, self.lbl_akpi_done = self._make_kpi("پیشرفت صوتی", "0 / 0")
        ac2, self.lbl_akpi_skip = self._make_kpi("رد‌شده (≤72 kbps)", "0")
        ac3, self.lbl_akpi_saved = self._make_kpi("صرفه‌جویی واقعی / تخمینی", "0.00 GB")
        ac4, self.lbl_akpi_status = self._make_kpi("وضعیت صف صوتی", "آماده")
        for c in (ac1, ac2, ac3, ac4):
            akpi.addWidget(c, 1)
        lay.addLayout(akpi)

        self.audio_bar = QProgressBar()
        self.audio_bar.setObjectName("totalBar")
        self.audio_bar.setFormat("%p% تکمیل‌شده")
        lay.addWidget(self.audio_bar)

        actrl = QFrame()
        actrl.setObjectName("card")
        arow = QHBoxLayout(actrl)
        arow.setContentsMargins(12, 10, 12, 10)
        arow.setSpacing(8)
        self.btn_audio_start = QPushButton("▶ شروع فشرده‌سازی (MP3 64k Mono)")
        self.btn_audio_start.setObjectName("btnStart")
        self.btn_audio_start.clicked.connect(self._audio_start)
        self.btn_audio_pause = QPushButton("⏸ مکث فوری")
        self.btn_audio_pause.setObjectName("btnPause")
        self.btn_audio_pause.setEnabled(False)
        self.btn_audio_pause.clicked.connect(self._audio_pause)
        self.btn_audio_stop = QPushButton("⏹ توقف پس از فایل‌های جاری")
        self.btn_audio_stop.setObjectName("btnStop")
        self.btn_audio_stop.setEnabled(False)
        self.btn_audio_stop.clicked.connect(self._audio_stop)
        arow.addWidget(self.btn_audio_start)
        arow.addWidget(self.btn_audio_pause)
        arow.addWidget(self.btn_audio_stop)
        arow.addStretch(1)
        arow.addWidget(QLabel("تعداد موازی:"))
        self.spn_audio_workers = QSpinBox()
        self.spn_audio_workers.setRange(1, 8)
        self.spn_audio_workers.setValue(4)
        arow.addWidget(self.spn_audio_workers)
        self.cmb_audio_backup = QComboBox()
        self.cmb_audio_backup.addItem("حذف پس از تأیید و SHA-256", False)
        self.cmb_audio_backup.addItem("نگهداری در _backup_originals", True)
        arow.addWidget(self.cmb_audio_backup)
        self.chk_audio_no_sleep = QCheckBox("جلوگیری از Sleep")
        self.chk_audio_no_sleep.setChecked(True)
        arow.addWidget(self.chk_audio_no_sleep)
        lay.addWidget(actrl)

        self.audio_table = QTableWidget(0, 7)
        self.audio_table.setHorizontalHeaderLabels([
            "مسیر فایل", "وضعیت", "کدک / کانال / بیت‌ریت",
            "قبل (MB)", "تخمین / واقعی (MB)", "صرفه‌جویی", "یادداشت"
        ])
        self.audio_table.setAlternatingRowColors(True)
        self.audio_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.audio_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.audio_table.verticalHeader().setVisible(False)
        self.audio_table.verticalHeader().setDefaultSectionSize(30)
        ahh = self.audio_table.horizontalHeader()
        ahh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3, 4, 5):
            ahh.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        ahh.setSectionResizeMode(6, QHeaderView.Interactive)
        self.audio_table.setColumnWidth(6, 260)
        lay.addWidget(self.audio_table, 1)

        autil = QHBoxLayout()
        btn_audio_csv = QPushButton("باز کردن گزارش CSV صوتی")
        btn_audio_csv.clicked.connect(self._audio_open_csv)
        autil.addStretch(1)
        autil.addWidget(btn_audio_csv)
        lay.addLayout(autil)

        self.audio_log_box = QPlainTextEdit()
        self.audio_log_box.setReadOnly(True)
        self.audio_log_box.setMaximumHeight(120)
        lay.addWidget(self.audio_log_box)

    def _audio_log(self, text: str):
        self.audio_log_box.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {text}")

    def _audio_browse(self):
        d = QFileDialog.getExistingDirectory(self, "انتخاب پوشه فایل‌های صوتی", self.txt_audio_root.text())
        if d:
            self.txt_audio_root.setText(d)

    def _audio_start_scan(self):
        root = self.txt_audio_root.text().strip()
        if not root:
            QMessageBox.information(self, "مسیر خالی", "لطفاً ابتدا پوشه فایل‌های صوتی را انتخاب کنید.")
            return
        follow_sc = self.chk_audio_shortcuts.isChecked()
        self.btn_audio_scan.setEnabled(False)
        self.btn_audio_start.setEnabled(False)
        self._audio_log(f"در حال اسکن پوشه: {root} (شورتکات‌های .lnk: {follow_sc})")

        def worker():
            try:
                st = scan_audio_folder(
                    Path(root),
                    existing_state=self.audio_state,
                    on_progress=lambda i, n, rel: self.audio_bridge.scan_progress.emit(i, n, rel),
                    follow_shortcuts=follow_sc,
                )
                self.audio_bridge.scan_done.emit(st)
            except Exception as e:
                self.audio_bridge.scan_error.emit(str(e))

        threading.Thread(target=worker, daemon=True).start()

    def _audio_on_scan_progress(self, i: int, total: int, rel: str):
        self.lbl_akpi_status.setText(f"اسکن {i}/{total}")

    def _audio_on_scan_done(self, state: dict):
        self.audio_state = state
        self.btn_audio_scan.setEnabled(True)
        self.btn_audio_start.setEnabled(True)
        self._audio_populate_table()
        self._audio_refresh_kpis()
        self.lbl_akpi_status.setText("آماده")
        s = summarize_audio_state(state)
        self._audio_log(
            f"اسکن کامل شد: {s['total_files']} فایل صوتی | در انتظار: {s['counts'].get('PENDING', 0)} | "
            f"رد‌شده (≤72k): {s['counts'].get('SKIPPED_ALREADY_LOW', 0)} | "
            f"صرفه‌جویی تخمینی: {s['est_remaining_savings_gb']:.2f} GB"
        )

    def _audio_on_scan_error(self, msg: str):
        self.btn_audio_scan.setEnabled(True)
        self.btn_audio_start.setEnabled(True)
        self.lbl_akpi_status.setText("خطا در اسکن")
        self._audio_log(f"خطای اسکن: {msg}")
        QMessageBox.warning(self, "خطا در اسکن", msg)

    def _audio_populate_table(self):
        items = sorted(self.audio_state.get("items", {}).values(), key=lambda x: x.get("rel", ""))
        self.audio_table.setRowCount(len(items))
        self.audio_row_by_key.clear()
        for row, it in enumerate(items):
            key = it["key"]
            self.audio_row_by_key[key] = row
            for col in range(7):
                cell = QTableWidgetItem("")
                if col in (1, 2, 3, 4, 5):
                    cell.setTextAlignment(Qt.AlignCenter)
                self.audio_table.setItem(row, col, cell)
            self._audio_update_row(key, it)

    def _audio_update_row(self, key: str, it: dict):
        row = self.audio_row_by_key.get(key)
        if row is None:
            return
        st = it.get("status", "PENDING")
        self.audio_table.item(row, 0).setText(it.get("rel", ""))
        self.audio_table.item(row, 0).setToolTip(it.get("path", ""))
        c_st = self.audio_table.item(row, 1)
        c_st.setText(STATUS_FA.get(st, st))
        c_st.setBackground(QColor(STATUS_COLOR.get(st, "#475569")))
        c_st.setForeground(QColor("#ffffff"))
        self.audio_table.item(row, 2).setText(
            f"{it.get('codec','')} {it.get('channels',0)}ch {it.get('bitrate_kbps',0):.0f}k"
        )
        self.audio_table.item(row, 3).setText(f"{it.get('orig_mb', 0):.2f}")
        if st == "DONE" and "actual_mb" in it:
            self.audio_table.item(row, 4).setText(f"{it['actual_mb']:.2f} (واقعی)")
            self.audio_table.item(row, 5).setText(f"-{it.get('saved_pct', 0):.1f}% ({it.get('saved_mb', 0):.1f} MB)")
        else:
            self.audio_table.item(row, 4).setText(f"~{it.get('est_mb', 0):.2f}")
            self.audio_table.item(row, 5).setText(f"-{it.get('est_saved_pct', 0):.1f}%")
        self.audio_table.item(row, 6).setText(it.get("note", ""))

    def _audio_refresh_kpis(self):
        s = summarize_audio_state(self.audio_state)
        pending = s["counts"].get("PENDING", 0)
        done = s["counts"].get("DONE", 0)
        skipped = s["counts"].get("SKIPPED_ALREADY_LOW", 0)
        target = done + pending + s["counts"].get("ENCODING", 0) + s["counts"].get("VERIFYING", 0) + s["counts"].get("REPLACING", 0)
        self.lbl_akpi_done.setText(f"{done} / {target}")
        self.lbl_akpi_skip.setText(str(skipped))
        self.lbl_akpi_saved.setText(f"{s['actual_saved_gb']:.2f} / ~{s['est_remaining_savings_gb']:.2f} GB")
        self.audio_bar.setValue(int(done / target * 100) if target else 0)
        self.audio_bar.setFormat(f"{done} از {target} فایل (%p%)")

    def _audio_start(self):
        if self.audio_engine.is_running:
            if self.audio_engine.is_paused:
                self.audio_engine.toggle_pause()
            return
        pending = [it for it in self.audio_state.get("items", {}).values() if it.get("status") == "PENDING"]
        if not pending:
            QMessageBox.information(self, "صف خالی", "فایل صوتی در انتظاری وجود ندارد. ابتدا پوشه را اسکن کنید.")
            return
        backup = bool(self.cmb_audio_backup.currentData())
        ans = QMessageBox.question(
            self,
            "تأیید فشرده‌سازی صوتی",
            f"تعداد فایل در صف: {len(pending)}\n"
            f"تنظیم: MP3 64k Mono 44.1 kHz (با حفظ متادیتا)\n"
            f"کارگران موازی: {self.spn_audio_workers.value()}\n"
            f"نسخه قدیمی: {'نگهداری در _backup_originals' if backup else 'حذف پس از دیکود کامل و SHA-256'}\n\n"
            "شروع شود؟",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if ans != QMessageBox.Yes:
            return
        opts = AudioRunOptions(
            workers=self.spn_audio_workers.value(),
            keep_backup=backup,
            prevent_sleep=self.chk_audio_no_sleep.isChecked(),
        )
        if not self.audio_engine.start(self.audio_state, opts):
            QMessageBox.warning(self, "قفل اجرا", "یک پردازش دیگر (ویدئو یا صوتی / GUI یا MCP) در حال اجراست.")

    def _audio_pause(self):
        paused = self.audio_engine.toggle_pause()
        self.btn_audio_pause.setText("▶ ادامه" if paused else "⏸ مکث فوری")

    def _audio_stop(self):
        self.audio_engine.request_stop()
        self.btn_audio_stop.setEnabled(False)

    def _audio_on_item_update(self, key: str, entry: dict):
        self.audio_state["items"][key] = entry
        self._audio_update_row(key, entry)
        self._audio_refresh_kpis()
        self._refresh_drives()

    def _audio_on_queue_state(self, code: str):
        labels = {
            "IDLE": "آماده",
            "RUNNING": "در حال پردازش",
            "PAUSED": "مکث موقت",
            "STOPPING_AFTER_CURRENT": "توقف پس از فایل‌های جاری",
        }
        self.lbl_akpi_status.setText(labels.get(code, code))
        running = code != "IDLE"
        self.btn_audio_start.setEnabled(not running)
        self.btn_audio_scan.setEnabled(not running)
        self.btn_audio_pause.setEnabled(running)
        self.btn_audio_stop.setEnabled(running and code != "STOPPING_AFTER_CURRENT")
        if not running:
            self.btn_audio_pause.setText("⏸ مکث فوری")

    def _audio_on_finished(self, summary: dict):
        self._audio_refresh_kpis()
        self._refresh_drives()
        self._audio_log(
            f"■ پایان صف صوتی — تکمیل‌شده: {summary['done']} | HOLD: {summary['hold']} | "
            f"خطا: {summary['failed']} | آزادشده: {summary['freed_mb']/1024:.2f} GB"
        )
        try:
            export_audio_csv(self.audio_state)
        except Exception:
            pass

    def _audio_open_csv(self):
        try:
            export_audio_csv(self.audio_state)
        except Exception:
            pass
        self._open_file_in_os(audio_report_path())

    def _build_planner_tab(self, parent: QWidget):
        lay = QVBoxLayout(parent)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        top_card = QFrame()
        top_card.setObjectName("card")
        tlay = QVBoxLayout(top_card)
        tlay.setContentsMargins(12, 10, 12, 10)
        tlay.setSpacing(8)

        prow = QHBoxLayout()
        prow.setSpacing(8)
        prow.addWidget(QLabel("پوشه ویدئوها:"))
        self.txt_plan_root = QLineEdit("")
        self.txt_plan_root.setPlaceholderText("مسیر پوشه آرشیو ویدئویی را انتخاب کنید...")
        btn_pbrowse = QPushButton("انتخاب پوشه...")
        btn_pbrowse.clicked.connect(self._plan_browse)
        prow.addWidget(self.txt_plan_root, 1)
        prow.addWidget(btn_pbrowse)
        tlay.addLayout(prow)

        orow = QHBoxLayout()
        orow.setSpacing(10)
        self.chk_plan_shortcuts = QCheckBox("دنبال کردن شورتکات‌های ویندوز (.lnk)")
        self.chk_plan_shortcuts.setChecked(True)
        orow.addWidget(self.chk_plan_shortcuts)
        orow.addWidget(QLabel("تعداد موازی:"))
        self.spn_plan_workers = QSpinBox()
        self.spn_plan_workers.setRange(1, 4)
        self.spn_plan_workers.setValue(2)
        orow.addWidget(self.spn_plan_workers)
        orow.addStretch(1)
        self.btn_plan_start = QPushButton("▶ شروع تحلیل (3×5s + 6 فریم + کلیپ 15s)")
        self.btn_plan_start.setObjectName("btnStart")
        self.btn_plan_start.clicked.connect(self._plan_start)
        self.btn_plan_stop = QPushButton("⏹ توقف")
        self.btn_plan_stop.setObjectName("btnCancel")
        self.btn_plan_stop.setEnabled(False)
        self.btn_plan_stop.clicked.connect(self._plan_stop)
        orow.addWidget(self.btn_plan_start)
        orow.addWidget(self.btn_plan_stop)
        tlay.addLayout(orow)
        lay.addWidget(top_card)

        self.plan_bar = QProgressBar()
        self.plan_bar.setObjectName("totalBar")
        self.plan_bar.setFormat("آماده")
        lay.addWidget(self.plan_bar)

        self.lbl_plan_status = QLabel(
            "این بخش فقط آماده‌ساز داده برای فاز ۱ است (نمونه واقعی 3×5s، تصویر ۶ فریمی، کلیپ ۱۵ ثانیه‌ای و پیش‌نویس PENDING_REVIEW بدون هاردکد کردن نام پوشه). "
            "قضاوت نهایی هر ویدئو بر اساس ساختار و الگوی راهنمای ایجنت هوش مصنوعی (docs/planner-agent-guide.md) انجام می‌شود."
        )
        self.lbl_plan_status.setWordWrap(True)
        self.lbl_plan_status.setStyleSheet("color:#94a3b8;")
        lay.addWidget(self.lbl_plan_status)

        self.plan_log_box = QPlainTextEdit()
        self.plan_log_box.setReadOnly(True)
        lay.addWidget(self.plan_log_box, 1)

        putil = QHBoxLayout()
        btn_plan_cleanup = QPushButton("پاک‌سازی فایل‌های موقت")
        btn_plan_cleanup.clicked.connect(self._on_cleanup_temp)
        btn_plan_guide = QPushButton("باز کردن راهنمای ایجنت هوش مصنوعی")
        btn_plan_guide.clicked.connect(
            lambda: self._open_file_in_os(APP_DIR / "docs" / "planner-agent-guide.md")
        )
        btn_plan_html = QPushButton("باز کردن video_plan.html")
        btn_plan_html.clicked.connect(lambda: self._open_file_in_os(config.PLAN_DIR / "video_plan.html"))
        btn_plan_csv = QPushButton("باز کردن video_plan.csv")
        btn_plan_csv.clicked.connect(lambda: self._open_file_in_os(config.PLAN_DIR / "video_plan.csv"))
        putil.addWidget(btn_plan_cleanup)
        putil.addWidget(btn_plan_guide)
        putil.addStretch(1)
        putil.addWidget(btn_plan_html)
        putil.addWidget(btn_plan_csv)
        lay.addLayout(putil)

    def _plan_log(self, text: str):
        self.plan_log_box.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {text}")

    def _plan_browse(self):
        d = QFileDialog.getExistingDirectory(self, "انتخاب پوشه آرشیو ویدئوها", self.txt_plan_root.text())
        if d:
            self.txt_plan_root.setText(d)

    def _plan_start(self):
        if self._planner_running:
            return
        root = self.txt_plan_root.text().strip()
        if not root:
            QMessageBox.information(self, "مسیر خالی", "لطفاً ابتدا پوشه ویدئوها را انتخاب کنید.")
            return
        if not Path(root).exists():
            QMessageBox.warning(self, "مسیر نامعتبر", f"پوشه پیدا نشد:\n{root}")
            return
        if self.engine.is_running or self.audio_engine.is_running:
            QMessageBox.warning(self, "قفل اجرا", "یک صف ویدئو یا صوتی هم‌اکنون در حال اجراست.")
            return

        follow_sc = self.chk_plan_shortcuts.isChecked()
        workers = self.spn_plan_workers.value()
        ev = threading.Event()
        self._planner_stop_event = ev
        self._planner_running = True
        self.btn_plan_start.setEnabled(False)
        self.btn_plan_stop.setEnabled(True)
        self.plan_bar.setValue(0)
        self.plan_bar.setFormat("در حال کشف فایل‌ها...")
        self._plan_log(f"شروع تحلیل فاز ۱: {root} (follow_shortcuts={follow_sc}, workers={workers})")

        def worker():
            try:
                res = analyze_video_library(
                    Path(root),
                    follow_shortcuts=follow_sc,
                    workers=workers,
                    stop_event=ev,
                    on_progress=lambda i, n, nm: self.planner_bridge.progress.emit(i, n, nm),
                    on_log=self.planner_bridge.log.emit,
                    prevent_sleep=True,
                )
                self.planner_bridge.done.emit(res)
            except Exception as e:
                self.planner_bridge.error.emit(str(e))

        threading.Thread(target=worker, daemon=True).start()

    def _plan_stop(self):
        if self._planner_stop_event is not None:
            self._planner_stop_event.set()
            self.btn_plan_stop.setEnabled(False)
            self._plan_log("درخواست توقف ثبت شد — پس از اتمام تسک‌های جاری متوقف می‌شود.")

    def _plan_on_progress(self, done: int, total: int, name: str):
        pct = int(done / total * 100) if total else 0
        self.plan_bar.setValue(pct)
        self.plan_bar.setFormat(f"{done} از {total} (%p%) — {name[:48]}")

    def _plan_on_done(self, res: dict):
        self._planner_running = False
        self._planner_stop_event = None
        self.btn_plan_start.setEnabled(True)
        self.btn_plan_stop.setEnabled(False)
        if res.get("cancelled"):
            self.plan_bar.setFormat("متوقف شد (فایل پلن قبلی دست‌نخورده ماند)")
            self._plan_log(f"تحلیل متوقف شد پس از {res.get('analyzed', 0)}/{res.get('discovered', 0)} فایل.")
            return
        self.plan_bar.setValue(100)
        self.plan_bar.setFormat("تکمیل شد")
        self._plan_log(
            f"✅ پلن ساخته شد: {res['analyzed']} ویدئو ({res['errors']} خطا) | "
            f"{res['total_orig_gb']:.2f} → {res['total_est_gb']:.2f} GB "
            f"(صرفه‌جویی تخمینی {res['est_saved_gb']:.2f} GB) در {res['elapsed_s']:.1f}s"
        )
        self._reload_video_plan()

    def _plan_on_error(self, msg: str):
        self._planner_running = False
        self._planner_stop_event = None
        self.btn_plan_start.setEnabled(True)
        self.btn_plan_stop.setEnabled(False)
        self.plan_bar.setFormat("خطا")
        self._plan_log(f"✖ خطا در تحلیل: {msg}")
        QMessageBox.warning(self, "خطا در اسکن و پلن‌ساز", msg)

    def _reload_video_plan(self):
        if not config.PLAN_JSON.exists():
            return
        self.videos = load_plan()
        self.video_by_idx = {v["idx"]: v for v in self.videos}
        self.state = load_state()
        self.cmb_group_filter.blockSignals(True)
        self.cmb_group_filter.clear()
        self.cmb_group_filter.addItem("همه پوشه‌ها", "ALL")
        for g in sorted({v["group"] for v in self.videos}):
            self.cmb_group_filter.addItem(g, g)
        self.cmb_group_filter.blockSignals(False)
        self._populate_table()
        self._refresh_kpis()
        self._refresh_drives()
        self._append_log(f"پلن جدید بارگذاری شد: {len(self.videos)} ویدئو از {config.PLAN_JSON}")

    def _on_cleanup_temp(self):
        roots = []
        for raw in (self.txt_plan_root.text().strip(), self.txt_audio_root.text().strip()):
            if raw and raw not in roots:
                roots.append(raw)
        preview = cleanup_temp_files(scan_roots=roots or None, dry_run=True)
        if preview["skipped_locked"]:
            QMessageBox.information(
                self,
                "قفل فعال",
                "یک پردازش فعال (run.lock زنده) در جریان است، بنابراین فایل‌های موقت و قفل پاک‌سازی نشدند.",
            )
            return
        n_files = len(preview["files_found"])
        n_dirs = len(preview["dirs_found"])
        if n_files == 0 and n_dirs == 0:
            QMessageBox.information(self, "تمیز است", "هیچ فایل یا پوشه موقت قابل پاک‌سازی پیدا نشد.")
            return
        ans = QMessageBox.question(
            self,
            "تأیید پاک‌سازی فایل‌های موقت",
            f"موارد پیدا‌شده:\n"
            f"- فایل‌های موقت/قفل کهنه: {n_files}\n"
            f"- پوشه‌های نمونه (_test_comparison / _profile_samples / thumb_* خالی): {n_dirs}\n"
            f"- فضای آزادشونده: {preview['reclaimed_mb']:.2f} MB\n\n"
            "پوشه _backup_originals و فایل‌های اصلی هرگز لمس نمی‌شوند.\n"
            "حذف انجام شود؟",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if ans != QMessageBox.Yes:
            return
        res = cleanup_temp_files(scan_roots=roots or None, dry_run=False)
        msg = (
            f"پاک‌سازی انجام شد: {len(res['deleted_files'])} فایل و {len(res['deleted_dirs'])} پوشه حذف شد "
            f"(آزادشده: {res['reclaimed_mb']:.2f} MB)."
        )
        self._append_log(msg)
        self._plan_log(msg)
        QMessageBox.information(self, "پاک‌سازی کامل شد", msg)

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
        if self.engine.is_running:
            updated = self.engine.apply_override(idx, orig_p, new_preset)
            if updated is not None:
                self.state["items"][k] = updated
        else:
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
        cool_w = float(self.spn_cool_work.value()) if self.chk_cooldown.isChecked() else 0.0
        cool_r = float(self.spn_cool_rest.value()) if self.chk_cooldown.isChecked() else 0.0
        cool_txt = f"هر {cool_w:g} دقیقه ← {cool_r:g} دقیقه استراحت" if cool_w > 0 else "غیرفعال"
        ans = QMessageBox.question(
            self,
            "تأیید شروع صف",
            f"تعداد فایل در صف: {len(queue)}\n"
            f"صرفه‌جویی تخمینی: ~{est_g:.2f} GB\n"
            f"زمان تخمینی: ~{est_h:.1f} ساعت\n"
            f"حالت فایل قدیمی: {mode_txt}\n"
            f"خنک‌سازی دوره‌ای: {cool_txt}\n\n"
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
            cooldown_work_min=cool_w,
            cooldown_rest_min=cool_r,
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
            "COOLDOWN": "استراحت و خنک‌سازی",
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

    def _request_audio_track_choice(
        self, idx: int, video_name: str, src_path: Path, duration_s: float, audio_streams: List[dict]
    ):
        ev = threading.Event()
        req = {
            "idx": idx,
            "name": video_name,
            "src": src_path,
            "dur": duration_s,
            "streams": audio_streams,
            "event": ev,
            "result": ([0], True),
        }
        self.bridge.choose_audio.emit(req)
        ev.wait(timeout=40.0)
        return req["result"]

    def _on_choose_audio(self, req: dict):
        try:
            dlg = MultiAudioDialog(
                self,
                req["idx"],
                req["name"],
                req["src"],
                req["dur"],
                req["streams"],
                timeout_s=30,
            )
            dlg.exec_()
            req["result"] = (dlg.selected_positions, dlg.timed_out)
        except Exception:
            req["result"] = ([0], True)
        finally:
            req["event"].set()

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
            note = "بازنشانی دستی برای تلاش مجدد"
            self.state["items"].setdefault(k, {})["status"] = "PENDING"
            self.state["items"][k]["note"] = note
            if self.state["preset_overrides"].get(k) == "SKIP":
                self.state["preset_overrides"].pop(k, None)
                self.table.cellWidget(row, 4).setCurrentText(v["preset"])
            if self.engine.is_running:
                updated = self.engine.reset_pending(idx, v["preset"], note)
                if updated is not None:
                    self.state["items"][k] = updated
            else:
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
        if not self.engine.is_running and not self.audio_engine.is_running and not self._planner_running:
            event.accept()
            return
        if self._planner_running and not self.engine.is_running and not self.audio_engine.is_running:
            ans = QMessageBox.question(
                self,
                "تحلیل ویدئوها در حال اجراست",
                "تحلیل فاز ۱ متوقف و برنامه بسته شود؟ (فایل پلن قبلی دست‌نخورده می‌ماند)",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if ans == QMessageBox.Yes:
                self._plan_stop()
                event.accept()
            else:
                event.ignore()
            return
        if self.audio_engine.is_running and not self.engine.is_running:
            QMessageBox.information(self, "پردازش صوتی در حال اجراست", "برای ایمنی فایل‌ها، لطفاً اول «توقف پس از فایل‌های جاری» را بزنید.")
            event.ignore()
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
