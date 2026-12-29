"""Standalone audio scanner and parallel MP3 64k mono batch compressor.

Implements the exact approved audio workflow:
- Recursive ffprobe scan (standalone audio-only files; skips any file with a video stream).
- Auto-skips files already <= 72 kbps to avoid quality loss or bloat.
- Parallel encoding to MP3 64 kbps mono 44.1 kHz with metadata preserved (ID3v2.3),
  with no denoising, EQ, or loudness modification.
- Full decode integrity check, decoded duration match (+/- 2.5s), stream validation,
  and SHA-256 verified atomic replacement (or optional _backup_originals/ retention).
"""

import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

import psutil

import config
from engine import (
    BELOW_NORMAL_PRIORITY_CLASS,
    CREATE_NO_WINDOW,
    _acquire_lock,
    _is_other_run_locked,
    _release_lock,
    _safe_move,
    _safe_replace,
    _safe_unlink,
    get_drive_free_gb,
    set_prevent_sleep,
    sha256_file,
)
from planner import discover_media_files

AUDIO_EXTS = {".mp3", ".aac", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".wma"}
EXCLUDED_DIRS = {"_backup_originals", "_test_comparison", "_profile_samples"}
AUDIO_SKIP_MAX_KBPS = 72.0
AUDIO_TARGET_BITRATE = "64k"
AUDIO_TARGET_SR = 44100
AUDIO_TARGET_CH = 1
AUDIO_DUR_TOLERANCE_S = 2.5
HARD_ERR_KEYWORDS = ("error", "corrupt", "invalid", "truncated", "header missing", "failed")


def audio_state_path() -> Path:
    return config.PLAN_DIR / "audio_state.json"


def audio_report_path() -> Path:
    return config.PLAN_DIR / "audio_report.csv"


def default_audio_state() -> dict:
    return {"root_dir": "", "items": {}}


def load_audio_state(path: Optional[Path] = None, recover: bool = True) -> dict:
    p = path or audio_state_path()
    if not p.exists():
        return default_audio_state()
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
        st.setdefault("root_dir", "")
        st.setdefault("items", {})
        if recover and not _is_other_run_locked(config.LOCK_FILE):
            dirty = False
            for it in st["items"].values():
                if it.get("status") in ("ENCODING", "VERIFYING", "REPLACING"):
                    it["status"] = "PENDING"
                    it["note"] = "بازنشانی خودکار پس از قطع قبلی"
                    dirty = True
            if dirty:
                save_audio_state(st, p)
        return st
    except Exception:
        return default_audio_state()


def save_audio_state(state: dict, path: Optional[Path] = None) -> None:
    p = path or audio_state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.stem}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    _safe_replace(tmp, p)


def export_audio_csv(state: dict, path: Optional[Path] = None) -> Path:
    p = path or audio_report_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "rel", "path", "codec", "channels", "sample_rate", "bitrate_kbps",
        "duration_s", "status", "orig_mb", "est_mb", "actual_mb",
        "saved_mb", "saved_pct", "elapsed_s", "final_path", "note",
    ]
    tmp = p.with_name(f"{p.stem}.{threading.get_ident()}.tmp")
    items = sorted(state.get("items", {}).values(), key=lambda x: x.get("rel", ""))
    with tmp.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(items)
    _safe_replace(tmp, p)
    return p


def _probe_audio(path: Path) -> Optional[dict]:
    cmd = [
        config.FFPROBE, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    kwargs = {"creationflags": CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        res = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, **kwargs,
        )
        if res.returncode != 0:
            return None
        data = json.loads(res.stdout)
    except Exception:
        return None

    streams = data.get("streams", [])
    has_video = any(
        s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0
        for s in streams
    )
    if has_video:
        return {"is_video": True}
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not a:
        return None

    fmt = data.get("format", {})
    dur = float(fmt.get("duration") or 0.0)
    size_b = path.stat().st_size if path.exists() else 0
    total_kbps = float(fmt.get("bit_rate") or 0) / 1000.0
    if total_kbps <= 0 and dur > 0:
        total_kbps = (size_b * 8.0) / dur / 1000.0
    a_kbps = float(a["bit_rate"]) / 1000.0 if a.get("bit_rate") else total_kbps

    return {
        "is_video": False,
        "duration_s": dur,
        "size_bytes": size_b,
        "codec": str(a.get("codec_name") or "").lower(),
        "channels": int(a.get("channels") or 0),
        "sample_rate": int(a.get("sample_rate") or 0),
        "bitrate_kbps": a_kbps if a_kbps > 0 else total_kbps,
    }


def _item_key(path: Path) -> str:
    return hashlib.sha1(str(path.resolve()).lower().encode("utf-8")).hexdigest()[:12]


def scan_audio_folder(
    root_dir: Path,
    existing_state: Optional[dict] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    follow_shortcuts: bool = True,
) -> dict:
    """Recursively scan root_dir (optionally following Windows .lnk) for standalone audio files."""
    root = Path(root_dir).resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Audio root directory not found: {root}")

    discovered = discover_media_files(root, AUDIO_EXTS, follow_shortcuts=follow_shortcuts)

    prev_items = (existing_state or {}).get("items", {})
    new_items: Dict[str, dict] = {}
    total = len(discovered)

    for i, item in enumerate(discovered, start=1):
        p = item["path"]
        if item["via_shortcut"]:
            rel = f"{item['group']}{os.sep}{p.name}"
        else:
            try:
                rel = str(p.relative_to(root))
            except ValueError:
                rel = f"{item['group']}{os.sep}{p.name}"
        if on_progress:
            on_progress(i, total, rel)
        key = _item_key(p)
        prev = prev_items.get(key)
        # Preserve DONE records if the same file already completed
        if prev and prev.get("status") == "DONE":
            new_items[key] = prev
            continue

        info = _probe_audio(p)
        if info is None or info.get("is_video"):
            continue

        orig_mb = info["size_bytes"] / 1048576.0
        br = info["bitrate_kbps"]
        dur = info["duration_s"]
        if 0 < br <= AUDIO_SKIP_MAX_KBPS:
            status = "SKIPPED_ALREADY_LOW"
            est_mb = orig_mb
            note = f"از قبل کم‌حجم ({br:.0f}k ≤ 72k) — رد شد"
        else:
            status = "PENDING"
            est_mb = min(orig_mb, (dur * 64000.0 / 8.0 / 1048576.0)) if dur > 0 else orig_mb
            note = ""

        est_saved_mb = max(0.0, orig_mb - est_mb)
        est_saved_pct = (est_saved_mb / orig_mb * 100.0) if orig_mb > 0 else 0.0

        new_items[key] = {
            "key": key,
            "rel": rel,
            "path": str(p),
            "codec": info["codec"],
            "channels": info["channels"],
            "sample_rate": info["sample_rate"],
            "bitrate_kbps": round(br, 1),
            "duration_s": round(dur, 2),
            "orig_mb": round(orig_mb, 2),
            "est_mb": round(est_mb, 2),
            "est_saved_mb": round(est_saved_mb, 2),
            "est_saved_pct": round(est_saved_pct, 1),
            "status": status,
            "note": note,
        }

    state = {"root_dir": str(root), "items": new_items}
    save_audio_state(state)
    try:
        export_audio_csv(state)
    except Exception:
        pass
    return state


def build_audio_command(src: Path, out_path: Path) -> List[str]:
    """Build the exact approved MP3 64k mono 44.1 kHz command (metadata kept, no filters)."""
    return [
        config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(src),
        "-vn",
        "-map_metadata", "0", "-id3v2_version", "3",
        "-c:a", "libmp3lame", "-b:a", AUDIO_TARGET_BITRATE,
        "-ar", str(AUDIO_TARGET_SR), "-ac", str(AUDIO_TARGET_CH),
        str(out_path),
    ]


def _decode_check_and_duration(path: Path, low_priority: bool = False) -> Tuple[int, float, List[str]]:
    cmd = [
        config.FFMPEG, "-hide_banner", "-v", "warning",
        "-stats", "-stats_period", "60",
        "-i", str(path), "-vn", "-f", "null", "-",
    ]
    kwargs = {}
    if sys.platform == "win32":
        cflags = CREATE_NO_WINDOW | (BELOW_NORMAL_PRIORITY_CLASS if low_priority else 0)
        kwargs["creationflags"] = cflags
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kwargs)
    matches = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr)
    dur = 0.0
    if matches:
        hh, mm, ss = matches[-1]
        dur = int(hh) * 3600 + int(mm) * 60 + float(ss)
    err_lines = [
        ln.strip() for ln in res.stderr.splitlines()
        if ln.strip()
        and "time=" not in ln
        and "Estimating duration" not in ln
        and "video:0KiB" not in ln
        and "size=" not in ln
        and "frame=" not in ln
    ]
    return res.returncode, dur, err_lines


def summarize_audio_state(state: dict) -> dict:
    items = list(state.get("items", {}).values())
    counts: Dict[str, int] = {}
    orig_mb = 0.0
    est_saved_mb = 0.0
    actual_saved_mb = 0.0
    for it in items:
        st = it.get("status", "PENDING")
        counts[st] = counts.get(st, 0) + 1
        orig_mb += float(it.get("orig_mb") or 0.0)
        if st == "DONE":
            actual_saved_mb += float(it.get("saved_mb") or 0.0)
        elif st == "PENDING":
            est_saved_mb += float(it.get("est_saved_mb") or 0.0)
    return {
        "root_dir": state.get("root_dir", ""),
        "total_files": len(items),
        "counts": counts,
        "total_orig_gb": round(orig_mb / 1024.0, 2),
        "actual_saved_gb": round(actual_saved_mb / 1024.0, 2),
        "est_remaining_savings_gb": round(est_saved_mb / 1024.0, 2),
    }


@dataclass
class AudioRunOptions:
    workers: int = 4
    keep_backup: bool = False
    low_priority: bool = False
    prevent_sleep: bool = True


class AudioCompressionEngine:
    """Runs parallel MP3 64k mono compression with full decode + duration + SHA-256 verification."""

    def __init__(
        self,
        on_log: Callable[[str], None],
        on_item_update: Callable[[str, dict], None],
        on_queue_state: Callable[[str], None],
        on_finished: Callable[[dict], None],
    ):
        self.on_log = on_log
        self.on_item_update = on_item_update
        self.on_queue_state = on_queue_state
        self.on_finished = on_finished

        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._active_ps: Set[psutil.Process] = set()
        self._running = False
        self._paused = False
        self._stop_requested = False

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._paused

    def start(self, state: dict, opts: AudioRunOptions) -> bool:
        if self._running:
            return False
        pending = [it for it in state.get("items", {}).values() if it.get("status") == "PENDING"]
        if not pending:
            return False
        if not _acquire_lock(config.LOCK_FILE):
            self.on_log("⚠ یک پردازش دیگر (ویدئو یا صوتی / GUI یا MCP) هم‌اکنون در حال اجراست.")
            return False
        self._running = True
        self._paused = False
        self._stop_requested = False
        self._active_ps.clear()
        self._thread = threading.Thread(target=self._run_loop, args=(state, opts), daemon=True)
        self._thread.start()
        return True

    def toggle_pause(self) -> bool:
        with self._lock:
            if not self._running:
                return False
            self._paused = not self._paused
            for ps in list(self._active_ps):
                try:
                    if self._paused:
                        ps.suspend()
                    else:
                        ps.resume()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    self._active_ps.discard(ps)
            self.on_queue_state("PAUSED" if self._paused else "RUNNING")
            self.on_log("⏸ پردازش صوتی متوقف موقت (Suspend) شد." if self._paused else "▶ پردازش صوتی ادامه یافت.")
            return self._paused

    def request_stop(self) -> None:
        self._stop_requested = True
        if self._paused:
            self.toggle_pause()
        self.on_queue_state("STOPPING_AFTER_CURRENT")
        self.on_log("⏹ پس از اتمام فایل‌های در حال تبدیل، صف صوتی متوقف می‌شود.")

    def _run_encode_proc(self, cmd: List[str], low_priority: bool) -> Tuple[int, str]:
        kwargs = {}
        if sys.platform == "win32":
            cflags = CREATE_NO_WINDOW | (BELOW_NORMAL_PRIORITY_CLASS if low_priority else 0)
            kwargs["creationflags"] = cflags
        proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", **kwargs,
        )
        ps = None
        with self._lock:
            try:
                ps = psutil.Process(proc.pid)
                self._active_ps.add(ps)
                if self._paused:
                    ps.suspend()
            except psutil.NoSuchProcess:
                ps = None
        try:
            _, stderr = proc.communicate()
            return proc.returncode, stderr or ""
        finally:
            if ps is not None:
                with self._lock:
                    self._active_ps.discard(ps)

    def _process_one(self, item: dict, state: dict, opts: AudioRunOptions) -> Tuple[str, float]:
        key = item["key"]
        src = Path(item["path"])
        if not src.exists():
            self._update(state, key, status="FAILED", note="فایل منبع پیدا نشد")
            return "FAILED", 0.0

        orig_bytes = src.stat().st_size
        orig_mb = orig_bytes / 1048576.0
        staging = config.STAGING_DIR
        staging.mkdir(parents=True, exist_ok=True)
        staged_tmp = staging / f"audio_{key}.tmp.mp3"
        _safe_unlink(staged_tmp)

        free_s = get_drive_free_gb(str(staging))
        if free_s is not None and free_s < (orig_mb + 150.0) / 1024.0:
            self._update(state, key, status="HOLD", note=f"فضای درایو موقت کم است ({free_s:.2f} GB)")
            return "HOLD", 0.0

        t0 = time.time()
        self._update(state, key, status="ENCODING", note="در حال تبدیل به MP3 64k مونو...")
        cmd = build_audio_command(src, staged_tmp)
        rc, err = self._run_encode_proc(cmd, opts.low_priority)
        if rc != 0 or not staged_tmp.exists() or staged_tmp.stat().st_size == 0:
            _safe_unlink(staged_tmp)
            self._update(state, key, status="FAILED", note=f"خطای ffmpeg ({rc}): {err.strip()[:160]}")
            return "FAILED", 0.0

        new_bytes = staged_tmp.stat().st_size
        new_mb = new_bytes / 1048576.0
        if new_bytes >= orig_bytes:
            _safe_unlink(staged_tmp)
            self._update(state, key, status="HOLD", actual_mb=round(new_mb, 2), note="حجم جدید کوچک‌تر نشد")
            return "HOLD", 0.0

        self._update(state, key, status="VERIFYING", note="بررسی فرمت، دیکود کامل و مدت‌زمان...")
        info_new = _probe_audio(staged_tmp)
        if (
            not info_new
            or info_new.get("is_video")
            or info_new["codec"] != "mp3"
            or info_new["channels"] != AUDIO_TARGET_CH
            or info_new["sample_rate"] != AUDIO_TARGET_SR
        ):
            _safe_unlink(staged_tmp)
            self._update(state, key, status="HOLD", note=f"عدم تطابق فرمت خروجی: {info_new}")
            return "HOLD", 0.0

        rc_new, dur_new, errs_new = _decode_check_and_duration(staged_tmp, opts.low_priority)
        hard_errs = [e for e in errs_new if any(k in e.lower() for k in HARD_ERR_KEYWORDS)]
        if rc_new != 0 or dur_new <= 0 or hard_errs:
            _safe_unlink(staged_tmp)
            self._update(state, key, status="HOLD", note=f"خطا در دیکود کامل: {hard_errs[:2]}")
            return "HOLD", 0.0

        rc_orig, dur_orig, _ = _decode_check_and_duration(src, opts.low_priority)
        if dur_orig > 0 and abs(dur_new - dur_orig) > AUDIO_DUR_TOLERANCE_S:
            _safe_unlink(staged_tmp)
            self._update(
                state, key, status="HOLD",
                note=f"عدم تطابق مدت‌زمان (orig={dur_orig:.2f}s, new={dur_new:.2f}s)",
            )
            return "HOLD", 0.0

        # SHA-256 verified atomic replacement onto original folder (with Windows lock retry)
        self._update(state, key, status="REPLACING", note="تطبیق SHA-256 و جایگزینی امن...")
        final_path = src.with_suffix(".mp3")
        tmp_on_target = final_path.with_name(final_path.stem + ".compressed.tmp.mp3")

        free_t = get_drive_free_gb(str(src.parent))
        if free_t is not None and free_t < (new_mb + 100.0) / 1024.0:
            _safe_unlink(staged_tmp)
            self._update(state, key, status="HOLD", note=f"فضای درایو مقصد کم است ({free_t:.2f} GB)")
            return "HOLD", 0.0

        try:
            h_src = sha256_file(staged_tmp)
            shutil.copyfile(staged_tmp, tmp_on_target)
            h_dst = sha256_file(tmp_on_target)
            if h_src != h_dst:
                _safe_unlink(tmp_on_target)
                raise RuntimeError("عدم تطابق SHA-256")

            if opts.keep_backup:
                bdir = src.parent / "_backup_originals"
                bdir.mkdir(parents=True, exist_ok=True)
                bpath = bdir / src.name
                if bpath.exists():
                    bpath = bdir / f"{src.stem}_{int(time.time())}{src.suffix}"
                _safe_move(src, bpath)
                _safe_replace(tmp_on_target, final_path)
            else:
                if final_path == src:
                    _safe_replace(tmp_on_target, final_path)
                else:
                    if final_path.exists():
                        _safe_unlink(tmp_on_target)
                        raise RuntimeError(f"فایل مقصد از قبل وجود دارد: {final_path}")
                    _safe_replace(tmp_on_target, final_path)
                    if not final_path.exists() or final_path.stat().st_size != new_bytes:
                        raise RuntimeError("خطا در بررسی نهایی پس از تغییر نام")
                    if not _safe_unlink(src):
                        self.on_log(f"  ⚠ فایل قدیمی موقتاً قفل بود و حذف نشد: {src.name}")

            _safe_unlink(staged_tmp)
        except Exception as e:
            _safe_unlink(tmp_on_target)
            _safe_unlink(staged_tmp)
            self._update(state, key, status="FAILED", note=f"خطای جایگزینی: {e}")
            return "FAILED", 0.0

        saved_mb = orig_mb - new_mb
        saved_pct = (saved_mb / orig_mb * 100.0) if orig_mb > 0 else 0.0
        elapsed_s = time.time() - t0
        diff_s = dur_new - dur_orig if dur_orig > 0 else 0.0
        note = f"تأیید کامل (diff={diff_s:+.2f}s، SHA-256 OK)"
        if opts.keep_backup:
            note += " | نسخه قبلی در _backup_originals"
        self._update(
            state, key, status="DONE",
            actual_mb=round(new_mb, 2),
            saved_mb=round(saved_mb, 2),
            saved_pct=round(saved_pct, 1),
            elapsed_s=round(elapsed_s, 1),
            final_path=str(final_path),
            note=note,
        )
        self.on_log(
            f"  ✅ {item['rel']}: {orig_mb:.2f} → {new_mb:.2f} MB "
            f"(-{saved_pct:.1f}%، diff={diff_s:+.2f}s)"
        )
        return "DONE", saved_mb

    def _update(self, state: dict, key: str, **fields) -> None:
        with self._lock:
            entry = state["items"].get(key, {})
            entry.update(fields)
            entry["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            state["items"][key] = entry
            try:
                save_audio_state(state)
            except OSError as e:
                self.on_log(f"  ⚠ خطای ذخیره audio_state.json: {e}")
            try:
                export_audio_csv(state)
            except Exception:
                pass
            snapshot = dict(entry)
        self.on_item_update(key, snapshot)

    def _run_loop(self, state: dict, opts: AudioRunOptions) -> None:
        if opts.prevent_sleep:
            set_prevent_sleep(True)
        self.on_queue_state("RUNNING")
        pending = sorted(
            [it for it in state.get("items", {}).values() if it.get("status") == "PENDING"],
            key=lambda x: x.get("rel", ""),
        )
        workers = max(1, min(8, int(opts.workers)))
        summary = {"done": 0, "hold": 0, "failed": 0, "freed_mb": 0.0, "stopped": False}
        self.on_log(f"شروع تبدیل موازی {len(pending)} فایل صوتی (MP3 64k Mono، {workers} کارگر)...")

        try:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                it_iter = iter(pending)
                in_flight = {}
                # Submit initial wave
                for _ in range(min(workers, len(pending))):
                    nxt = next(it_iter, None)
                    if nxt:
                        in_flight[ex.submit(self._process_one, nxt, state, opts)] = nxt

                while in_flight:
                    done_futs = []
                    for fut in list(in_flight):
                        if fut.done():
                            done_futs.append(fut)
                    if not done_futs:
                        time.sleep(0.2)
                        continue
                    for fut in done_futs:
                        in_flight.pop(fut)
                        try:
                            status, freed = fut.result()
                        except Exception as e:
                            status, freed = "FAILED", 0.0
                            self.on_log(f"  ✖ خطای غیرمنتظره: {e}")
                        if status == "DONE":
                            summary["done"] += 1
                            summary["freed_mb"] += freed
                        elif status == "HOLD":
                            summary["hold"] += 1
                        else:
                            summary["failed"] += 1

                        if not self._stop_requested:
                            nxt = next(it_iter, None)
                            if nxt:
                                in_flight[ex.submit(self._process_one, nxt, state, opts)] = nxt
                        else:
                            summary["stopped"] = True
        finally:
            try:
                if config.STAGING_DIR.exists() and not any(config.STAGING_DIR.iterdir()):
                    config.STAGING_DIR.rmdir()
            except OSError:
                pass
            if opts.prevent_sleep:
                set_prevent_sleep(False)
            _release_lock(config.LOCK_FILE)
            with self._lock:
                self._running = False
                self._paused = False
                self._active_ps.clear()
            self.on_queue_state("IDLE")
            self.on_finished(summary)
