"""Safe video archive compression engine with 6-gate verification & OS-level pause/resume."""

import copy
import csv
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import psutil

import config
import cooldown_sync

FFMPEG = config.FFMPEG
FFPROBE = config.FFPROBE
PLAN_DIR = config.PLAN_DIR
PLAN_JSON = config.PLAN_JSON
STATE_JSON = config.STATE_JSON
REPORT_CSV = config.REPORT_CSV
STAGING_DIR = config.STAGING_DIR
LOCK_FILE = config.LOCK_FILE

VALID_PRESETS = [
    "COPY_VIDEO",
    "WHITEBOARD_FAINT",
    "TALKING_HEAD",
    "ROOM_MIXED",
    "SCREEN_SHARE",
    "SKIP",
]

PRESET_PARAMS = {
    "WHITEBOARD_FAINT": {"fps": 15.0, "crf": 26},
    "TALKING_HEAD": {"fps": 15.0, "crf": 27},
    "ROOM_MIXED": {"fps": 10.0, "crf": 28},
    "SCREEN_SHARE": {"fps": 10.0, "crf": 28},
}

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_AWAYMODE_REQUIRED = 0x00000040
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def set_prevent_sleep(enable: bool) -> bool:
    """Prevent Windows sleep/away-mode while a queue or batch is running.

    Sets explicit uint32 argtypes/restype for 64-bit Python safety and falls back to
    ES_CONTINUOUS | ES_SYSTEM_REQUIRED if ES_AWAYMODE_REQUIRED is unsupported.
    """
    if sys.platform != "win32":
        return False
    try:
        fn = ctypes.windll.kernel32.SetThreadExecutionState
        fn.argtypes = [ctypes.c_uint32]
        fn.restype = ctypes.c_uint32
        if enable:
            flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED
            if fn(flags) != 0:
                return True
            return fn(ES_CONTINUOUS | ES_SYSTEM_REQUIRED) != 0
        return fn(ES_CONTINUOUS) != 0
    except Exception:
        return False


def get_drive_free_gb(path_or_drive: str) -> Optional[float]:
    try:
        target = str(path_or_drive)
        if len(target) == 2 and target[1] == ":":
            target += "\\"
        p = Path(target)
        if not p.exists():
            # Walk up to existing parent mount
            for parent in p.parents:
                if parent.exists():
                    p = parent
                    break
        return shutil.disk_usage(str(p)).free / (1024 ** 3)
    except Exception:
        return None


def sha256_file(path: Path, should_cancel: Optional[Callable[[], bool]] = None) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            if should_cancel and should_cancel():
                raise InterruptedError("cancelled")
            chunk = f.read(2 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _retry_fs(op: Callable[[], object], retries: int = 8, base_delay: float = 0.25):
    """Retry transient Windows file locks (Defender / Search Indexer / Explorer)."""
    last_err = None
    for attempt in range(retries):
        try:
            return op()
        except PermissionError as e:
            last_err = e
            if attempt + 1 >= retries:
                raise
            time.sleep(base_delay * (1.5 ** attempt))
        except OSError as e:
            winerr = getattr(e, "winerror", None)
            if winerr in (5, 32, 33) and attempt + 1 < retries:
                last_err = e
                time.sleep(base_delay * (1.5 ** attempt))
            else:
                raise
    if last_err is not None:
        raise last_err


def _normalize_ffmpeg_error(line: str) -> str:
    """Strip ephemeral FFmpeg object heap pointers like '[null @ 00000144ca3bea80]'."""
    return re.sub(r"\[([^\]@]+)@\s*0?x?[0-9a-fA-F]+\]", r"[\1@ PTR]", line.strip())


def _safe_replace(src: Path, dst: Path, retries: int = 8) -> None:
    _retry_fs(lambda: os.replace(src, dst), retries=retries)


def _safe_move(src: Path, dst: Path, retries: int = 8) -> None:
    _retry_fs(lambda: shutil.move(str(src), str(dst)), retries=retries)


def _safe_unlink(path: Path, retries: int = 6) -> bool:
    try:
        def _do():
            if path.exists():
                path.unlink()
        _retry_fs(_do, retries=retries, base_delay=0.2)
        return True
    except OSError:
        return False


def probe_media(path: Path, timeout: int = 60) -> Optional[dict]:
    cmd = [
        config.FFPROBE, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    kwargs = {"creationflags": CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        res = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, **kwargs
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if res.returncode != 0:
        return None
    try:
        data = json.loads(res.stdout)
    except Exception:
        return None
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    v = next(
        (s for s in streams
         if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0),
        None,
    )
    raw_audio = [s for s in streams if s.get("codec_type") == "audio"]
    audio_streams: List[dict] = []
    for pos, s in enumerate(raw_audio):
        tags = s.get("tags") or {}
        br = float(s["bit_rate"]) / 1000.0 if s.get("bit_rate") else 0.0
        audio_streams.append({
            "pos": pos,
            "index": int(s.get("index") or 0),
            "codec": str(s.get("codec_name") or "").lower(),
            "channels": int(s.get("channels") or 0),
            "sample_rate": int(s.get("sample_rate") or 0),
            "bitrate_kbps": round(br, 1),
            "language": str(tags.get("language") or ""),
            "title": str(tags.get("title") or ""),
        })
    a = raw_audio[0] if raw_audio else None
    return {
        "duration": float(fmt.get("duration") or 0.0),
        "size": path.stat().st_size if path.exists() else 0,
        "has_video": v is not None,
        "v_codec": v.get("codec_name", "") if v else "",
        "width": int(v.get("width") or 0) if v else 0,
        "height": int(v.get("height") or 0) if v else 0,
        "has_audio": a is not None,
        "a_codec": a.get("codec_name", "") if a else "",
        "a_ch": int(a.get("channels") or 0) if a else 0,
        "audio_streams": audio_streams,
    }


def compute_track_audio_action(stream_info: dict) -> str:
    ch = int(stream_info.get("channels") or 0)
    br = float(stream_info.get("bitrate_kbps") or 0)
    codec = str(stream_info.get("codec") or "").lower()
    if ch == 0:
        return "NONE"
    if (ch == 1 and 0 < br <= 98) or (codec in ("opus", "vorbis") and 0 < br <= 98):
        return "COPY"
    return "AAC_96K_MONO"


def extract_audio_preview(src: Path, audio_pos: int, duration_s: float, out_mp3: Path, preview_s: float = 20.0) -> bool:
    """Extract a short MP3 clip of one audio track so the user can listen and compare."""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    _safe_unlink(out_mp3)
    start_s = min(300.0, max(0.0, duration_s * 0.25)) if duration_s > preview_s + 5.0 else 0.0
    seg_s = min(preview_s, duration_s) if duration_s > 0 else preview_s
    cmd = [
        config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{start_s:.2f}", "-t", f"{seg_s:.2f}",
        "-i", str(src),
        "-map", f"0:a:{int(audio_pos)}", "-vn",
        "-c:a", "libmp3lame", "-b:a", "96k",
        str(out_mp3),
    ]
    kwargs = {"creationflags": CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45, **kwargs)
        return res.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size > 0
    except (subprocess.TimeoutExpired, OSError):
        _safe_unlink(out_mp3)
        return False


def load_plan(plan_path: Optional[Path] = None) -> List[dict]:
    path = plan_path or PLAN_JSON
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["videos"]


def default_state() -> dict:
    return {
        "items": {},
        "preset_overrides": {},
    }


def load_state(state_path: Optional[Path] = None, recover: bool = True) -> dict:
    path = state_path or STATE_JSON
    if not path.exists():
        return default_state()
    try:
        st = json.loads(path.read_text(encoding="utf-8"))
        st.setdefault("items", {})
        st.setdefault("preset_overrides", {})
        if recover and not _is_other_run_locked():
            dirty = False
            for v in st["items"].values():
                if v.get("status") in ("ENCODING", "VERIFYING", "REPLACING"):
                    v["status"] = "PENDING"
                    v["note"] = "Auto-reset after previous interruption"
                    dirty = True
            if dirty:
                save_state(st, path)
        return st
    except Exception:
        return default_state()


def save_state(state: dict, state_path: Optional[Path] = None) -> None:
    path = state_path or STATE_JSON
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.stem}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    _safe_replace(tmp, path)


def export_csv(videos: List[dict], state: dict, csv_path: Optional[Path] = None) -> Path:
    path = csv_path or REPORT_CSV
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "idx", "group", "name", "preset", "status", "orig_mb", "est_mb",
        "actual_mb", "saved_mb", "saved_pct", "elapsed_s", "final_path", "note",
    ]
    tmp = path.with_name(f"{path.stem}.{threading.get_ident()}.tmp")
    with tmp.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for v in videos:
            k = str(v["idx"])
            it = state["items"].get(k, {})
            preset = state["preset_overrides"].get(k, v["preset"])
            w.writerow({
                "idx": v["idx"],
                "group": v["group"],
                "name": v["name"],
                "preset": preset,
                "status": it.get("status", "SKIPPED" if preset == "SKIP" else "PENDING"),
                "orig_mb": v["orig_mb"],
                "est_mb": v["est_mb"],
                "actual_mb": it.get("actual_mb", ""),
                "saved_mb": it.get("saved_mb", ""),
                "saved_pct": it.get("saved_pct", ""),
                "elapsed_s": it.get("elapsed_s", ""),
                "final_path": it.get("final_path", ""),
                "note": it.get("note", ""),
            })
    _safe_replace(tmp, path)
    return path


def _is_other_run_locked(lock_path: Optional[Path] = None) -> bool:
    lp = lock_path or LOCK_FILE
    if not lp.exists():
        return False
    try:
        info = json.loads(lp.read_text(encoding="utf-8"))
        pid = int(info.get("pid") or 0)
        if pid <= 0 or pid == os.getpid():
            return False
        return psutil.pid_exists(pid)
    except Exception:
        return False


def _acquire_lock(lock_path: Optional[Path] = None) -> bool:
    lp = lock_path or LOCK_FILE
    if _is_other_run_locked(lp):
        return False
    lp.parent.mkdir(parents=True, exist_ok=True)
    tmp = lp.with_name(f"{lp.stem}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"pid": os.getpid(), "started_at": time.time()}), encoding="utf-8")
    os.replace(tmp, lp)
    return True


def _release_lock(lock_path: Optional[Path] = None) -> None:
    lp = lock_path or LOCK_FILE
    try:
        if lp.exists():
            info = json.loads(lp.read_text(encoding="utf-8"))
            if int(info.get("pid") or 0) == os.getpid():
                lp.unlink(missing_ok=True)
    except Exception:
        pass


CLEANUP_ALLOWED_DIRS = {"_test_comparison", "_profile_samples"}


def _is_lock_pid_alive(lock_path: Path) -> bool:
    if not lock_path.exists():
        return False
    try:
        info = json.loads(lock_path.read_text(encoding="utf-8"))
        pid = int(info.get("pid") or 0)
        return pid > 0 and psutil.pid_exists(pid)
    except Exception:
        return False


def _is_tmp_artifact(name: str) -> bool:
    low = name.lower()
    return low.endswith(".tmp") or ".tmp." in low


def _dir_size_bytes(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def cleanup_temp_files(
    scan_roots: Optional[List[str]] = None,
    dry_run: bool = True,
) -> dict:
    """Safely find and optionally remove stale temp/staging files and sample folders.

    Never deletes _backup_originals/ or original media files. Skips staging and lock
    cleanup whenever run.lock points to any live PID (including the current process).
    """
    staging = config.STAGING_DIR
    lock_path = config.LOCK_FILE
    lock_alive = _is_lock_pid_alive(lock_path)

    files_found: List[str] = []
    dirs_found: List[str] = []
    deleted_files: List[str] = []
    deleted_dirs: List[str] = []
    reclaimed_bytes = 0

    if not lock_alive:
        if lock_path.exists():
            files_found.append(str(lock_path))
            try:
                reclaimed_bytes += lock_path.stat().st_size
            except OSError:
                pass
        if staging.exists() and staging.is_dir():
            for p in sorted(staging.rglob("*")):
                if p.is_file() and _is_tmp_artifact(p.name):
                    files_found.append(str(p))
                    try:
                        reclaimed_bytes += p.stat().st_size
                    except OSError:
                        pass
            for d in sorted(staging.iterdir()):
                if d.is_dir() and d.name.startswith("thumb_"):
                    try:
                        if not any(d.iterdir()):
                            dirs_found.append(str(d))
                    except OSError:
                        pass

    if scan_roots:
        seen_dirs = set()
        for raw in scan_roots:
            if not raw:
                continue
            root = Path(raw)
            if not root.exists() or not root.is_dir():
                continue
            for cur, subdirs, _files in os.walk(root):
                # Never descend into backups or delete them
                subdirs[:] = [s for s in subdirs if s != "_backup_originals"]
                matched = [s for s in subdirs if s in CLEANUP_ALLOWED_DIRS]
                for name in matched:
                    subdirs.remove(name)
                    target = Path(cur) / name
                    key = str(target.resolve()).lower()
                    if key in seen_dirs:
                        continue
                    seen_dirs.add(key)
                    dirs_found.append(str(target))
                    reclaimed_bytes += _dir_size_bytes(target)

    if not dry_run:
        for f_str in files_found:
            fp = Path(f_str)
            try:
                if fp.exists():
                    fp.unlink()
                    deleted_files.append(f_str)
            except OSError:
                pass
        for d_str in dirs_found:
            dp = Path(d_str)
            try:
                if dp.exists() and dp.is_dir():
                    if dp.name.startswith("thumb_") and dp.parent == staging:
                        dp.rmdir()
                    elif dp.name in CLEANUP_ALLOWED_DIRS:
                        shutil.rmtree(dp)
                    else:
                        continue
                    deleted_dirs.append(d_str)
            except OSError:
                pass
        if not lock_alive and staging.exists():
            try:
                if not any(staging.iterdir()):
                    staging.rmdir()
            except OSError:
                pass

    return {
        "dry_run": bool(dry_run),
        "files_found": files_found,
        "dirs_found": dirs_found,
        "deleted_files": deleted_files,
        "deleted_dirs": deleted_dirs,
        "reclaimed_mb": round(reclaimed_bytes / 1048576.0, 2),
        "skipped_locked": lock_alive,
    }


def effective_preset(video: dict, state: dict) -> str:
    return state["preset_overrides"].get(str(video["idx"]), video["preset"])


def item_status(video: dict, state: dict) -> str:
    preset = effective_preset(video, state)
    st = state["items"].get(str(video["idx"]), {}).get("status")
    if st:
        return st
    return "SKIPPED" if preset == "SKIP" else "PENDING"


def compute_video_target(video: dict, preset: str) -> Tuple[Optional[float], Optional[int]]:
    if preset not in PRESET_PARAMS:
        return None, None
    spec = PRESET_PARAMS[preset]
    src_fps = float(video["src_fps"])
    target_fps = min(spec["fps"], src_fps) if src_fps >= spec["fps"] else src_fps
    return target_fps, spec["crf"]


def compute_audio_action(video: dict) -> str:
    ch = int(video.get("src_a_ch") or 0)
    br = float(video.get("src_a_kbps") or 0)
    codec = str(video.get("src_a_codec") or "").lower()
    if ch == 0:
        return "NONE"
    if (ch == 1 and br <= 98) or (codec in ("opus", "vorbis") and br <= 98):
        return "COPY"
    return "AAC_96K_MONO"


def build_queue(
    videos: List[dict],
    state: dict,
    scope: str = "PHASE2",
    order: str = "FAST_FIRST",
    group: Optional[str] = None,
    indices: Optional[List[int]] = None,
) -> List[dict]:
    """Select and order pending videos according to scope and sort order."""
    cands: List[dict] = []
    if scope == "SELECTED":
        wanted = set(indices or [])
        for v in videos:
            if v["idx"] in wanted and item_status(v, state) != "DONE" and effective_preset(v, state) != "SKIP":
                cands.append(v)
    else:
        for v in videos:
            st = item_status(v, state)
            p = effective_preset(v, state)
            if st in ("DONE", "SKIPPED") or p == "SKIP":
                continue
            if scope == "PHASE2" and p != "COPY_VIDEO":
                continue
            if scope == "GROUP" and group and group != "ALL" and v["group"] != group:
                continue
            cands.append(v)

    if order == "FAST_FIRST":
        cands.sort(key=lambda x: (0 if effective_preset(x, state) == "COPY_VIDEO" else 1, float(x["est_encode_min"])))
    elif order == "SAVINGS_FIRST":
        cands.sort(key=lambda x: -float(x["est_saved_mb"]))
    else:
        cands.sort(key=lambda x: x["idx"])
    return cands


def build_ffmpeg_command(
    video: dict,
    preset: str,
    out_path: Path,
    audio_tracks: Optional[List[int]] = None,
    audio_streams: Optional[List[dict]] = None,
) -> List[str]:
    src = Path(video["path"])
    cmd = [
        config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        "-progress", "pipe:1", "-nostats",
        "-i", str(src),
        "-map", "0:v:0",
    ]
    if audio_tracks is not None:
        for pos in audio_tracks:
            cmd += ["-map", f"0:a:{int(pos)}"]
    else:
        cmd += ["-map", "0:a:0?"]
    cmd += ["-map_metadata", "0"]

    if preset == "COPY_VIDEO":
        cmd += ["-c:v", "copy"]
    else:
        target_fps, crf = compute_video_target(video, preset)
        keyint = max(20, int(round(target_fps * 20)))
        cmd += [
            "-vf", f"fps={target_fps:g}",
            "-c:v", "libx265", "-preset", "fast", "-crf", str(crf),
            "-x265-params", f"aq-mode=2:no-sao=1:keyint={keyint}:log-level=error",
            "-tag:v", "hvc1",
        ]

    if audio_tracks is not None:
        by_pos = {int(s["pos"]): s for s in (audio_streams or [])}
        for out_i, pos in enumerate(audio_tracks):
            s_info = by_pos.get(int(pos))
            a_act = compute_track_audio_action(s_info) if s_info else compute_audio_action(video)
            if a_act == "COPY":
                cmd += [f"-c:a:{out_i}", "copy"]
            elif a_act == "AAC_96K_MONO":
                cmd += [f"-c:a:{out_i}", "aac", f"-ac:a:{out_i}", "1", f"-b:a:{out_i}", "96k"]
    else:
        a_act = compute_audio_action(video)
        if a_act == "COPY":
            cmd += ["-c:a", "copy"]
        elif a_act == "AAC_96K_MONO":
            cmd += ["-c:a", "aac", "-ac", "1", "-b:a", "96k"]

    cmd += ["-write_tmcd", "0", "-movflags", "+faststart", str(out_path)]
    return cmd


DEFAULT_COOLDOWN_WORK_MIN = 45.0
DEFAULT_COOLDOWN_REST_MIN = 5.0


@dataclass
class RunOptions:
    keep_backup: bool = False
    low_priority: bool = False
    prevent_sleep: bool = True
    cooldown_work_min: float = 0.0
    cooldown_rest_min: float = 0.0


class CompressionEngine:
    """Runs a queue of videos safely one-by-one with instant OS pause/resume & 6-gate verification."""

    def __init__(
        self,
        on_log: Callable[[str], None],
        on_item_update: Callable[[int, str, dict], None],
        on_progress: Callable[[int, str, float, float, float, float, float], None],
        on_queue_state: Callable[[str], None],
        on_finished: Callable[[dict], None],
        on_choose_audio_tracks: Optional[Callable[[int, str, Path, float, List[dict]], Tuple[List[int], bool]]] = None,
    ):
        self.on_log = on_log
        self.on_item_update = on_item_update
        self.on_progress = on_progress
        self.on_queue_state = on_queue_state
        self.on_finished = on_finished
        self.on_choose_audio_tracks = on_choose_audio_tracks

        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._state: Optional[dict] = None
        self._thread: Optional[threading.Thread] = None
        self._proc: Optional[subprocess.Popen] = None
        self._ps_proc: Optional[psutil.Process] = None
        self._paused = False
        self._stop_after_current = False
        self._cancel_current = False
        self._running = False
        self._in_cooldown = False
        self._work_since_cool_s = 0.0
        self._pause_event = threading.Event()
        self._pause_event.set()

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._paused

    def start(self, queue: List[dict], state: dict, all_videos: List[dict], opts: RunOptions) -> bool:
        if self._running:
            return False
        if not _acquire_lock(LOCK_FILE):
            self.on_log("⚠ یک پردازش دیگر (GUI یا MCP) هم‌اکنون در حال اجراست.")
            return False
        state_copy = copy.deepcopy(state)
        with self._state_lock:
            self._state = state_copy
        self._paused = False
        self._stop_after_current = False
        self._cancel_current = False
        self._in_cooldown = False
        self._work_since_cool_s = 0.0
        self._pause_event.set()
        self._running = True
        self._thread = threading.Thread(
            target=self._run_loop, args=(queue, state_copy, all_videos, opts), daemon=True
        )
        self._thread.start()
        return True

    def apply_override(self, idx: int, orig_preset: str, new_preset: str) -> Optional[dict]:
        """Thread-safely update a preset override on the active worker state snapshot."""
        with self._state_lock:
            if not self._running or self._state is None:
                return None
            k = str(idx)
            if new_preset == orig_preset:
                self._state["preset_overrides"].pop(k, None)
            else:
                self._state["preset_overrides"][k] = new_preset
            entry = self._state["items"].get(k, {})
            if new_preset == "SKIP" and entry.get("status") != "DONE":
                entry["status"] = "SKIPPED"
                self._state["items"][k] = entry
            elif entry.get("status") == "SKIPPED":
                entry["status"] = "PENDING"
                self._state["items"][k] = entry
            try:
                save_state(self._state, STATE_JSON)
            except OSError as e:
                self.on_log(f"⚠ خطای موقت ذخیره state.json هنگام تغییر پروفایل #{idx:03d}: {e}")
            return dict(entry)

    def reset_pending(self, idx: int, orig_preset: str, note: str) -> Optional[dict]:
        """Thread-safely reset an unfinished video back to PENDING inside active worker state."""
        with self._state_lock:
            if not self._running or self._state is None:
                return None
            k = str(idx)
            entry = self._state["items"].setdefault(k, {})
            entry["status"] = "PENDING"
            entry["note"] = note
            if self._state["preset_overrides"].get(k) == "SKIP":
                self._state["preset_overrides"].pop(k, None)
            try:
                save_state(self._state, STATE_JSON)
            except OSError as e:
                self.on_log(f"⚠ خطای موقت ذخیره state.json هنگام بازنشانی #{idx:03d}: {e}")
            return dict(entry)

    def toggle_pause(self) -> bool:
        """Instantly suspends/resumes active ffmpeg subprocess via psutil."""
        with self._lock:
            if not self._running:
                return False
            if not self._paused:
                self._paused = True
                self._pause_event.clear()
                if self._ps_proc is not None:
                    try:
                        self._ps_proc.suspend()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                self.on_queue_state("PAUSED")
                self.on_log("⏸ پردازش موقتاً متوقف (Suspend) شد — با زدن «ادامه» دقیقاً از همین نقطه ادامه می‌یابد.")
                return True
            else:
                self._paused = False
                if self._ps_proc is not None:
                    try:
                        self._ps_proc.resume()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                self._pause_event.set()
                self.on_queue_state("RUNNING")
                self.on_log("▶ پردازش ادامه یافت.")
                return False

    def request_stop_after_current(self) -> None:
        self._stop_after_current = True
        if self._paused:
            self.toggle_pause()
        self.on_queue_state("STOPPING_AFTER_CURRENT")
        self.on_log("⏹ پس از اتمام و تأیید فایل جاری، صف با ایمنی متوقف می‌شود.")

    def request_cancel_current(self) -> None:
        self._cancel_current = True
        self._stop_after_current = True
        with self._lock:
            if self._paused:
                self._paused = False
                self._pause_event.set()
            if self._ps_proc is not None:
                try:
                    self._ps_proc.resume()
                except Exception:
                    pass
            if self._proc is not None and self._proc.poll() is None:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
        self.on_log("✖ دستور لغو فوری فایل جاری صادر شد — فایل اصلی دست‌نخورده می‌ماند.")

    def _maybe_run_cooldown(
        self,
        idx: int,
        work_limit_s: float,
        rest_limit_s: float,
        opts: RunOptions,
        pct: float,
        elapsed: float,
        cur_mb: float,
    ) -> float:
        now = time.time()
        ext = cooldown_sync.read_cooldown()
        peer_active, peer_rem = cooldown_sync.is_other_cooldown_active(ext, "media-archive-compressor", now)
        if peer_active:
            peer_name = str(ext.get("owner") or "thermal-guard")
            m, s = divmod(int(round(peer_rem)), 60)
            self.on_log(f"🧊 استراحت دوره‌ای با {peer_name} هم‌زمان شد — انتظار فقط {m:02d}:{s:02d} باقیمانده.")
            return self._run_cooldown(
                idx, min(rest_limit_s, peer_rem), opts.cooldown_work_min, opts, pct, elapsed, cur_mb, write_owner=False
            )
        try:
            ext_end = float(ext.get("last_cooldown_ended") or 0.0)
        except (TypeError, ValueError):
            ext_end = 0.0
        if ext_end > 0.0 and 0.0 <= (now - ext_end) < work_limit_s:
            self._work_since_cool_s = max(0.0, now - ext_end)
            left_min = max(0.0, (work_limit_s - self._work_since_cool_s) / 60.0)
            peer_name = str(ext.get("last_owner") or "thermal-guard")
            self.on_log(f"🧊 استراحت دوره‌ای با {peer_name} هماهنگ شد — حدود {left_min:.0f} دقیقه تا نوبت بعدی.")
            return 0.0
        return self._run_cooldown(
            idx, rest_limit_s, opts.cooldown_work_min, opts, pct, elapsed, cur_mb, write_owner=True
        )

    def _run_cooldown(
        self,
        idx: int,
        rest_s: float,
        work_min: float,
        opts: RunOptions,
        pct: float,
        elapsed: float,
        cur_mb: float,
        write_owner: bool = True,
    ) -> float:
        """Suspend active ffmpeg for periodic cooling while keeping sleep prevention active."""
        t_cool_start = time.time()
        if write_owner:
            cooldown_sync.mark_cooldown_started("media-archive-compressor", "duty", rest_s, now=t_cool_start)
        with self._lock:
            self._in_cooldown = True
            if self._ps_proc is not None and not self._paused:
                try:
                    self._ps_proc.suspend()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

        self.on_queue_state("COOLDOWN")
        self.on_log(
            f"🧊 استراحت و خنک‌سازی دوره‌ای ({rest_s / 60.0:g} دقیقه پس از {work_min:g} دقیقه کار سنگین)..."
        )
        remaining = rest_s
        last_ui = 0.0
        last_tick = time.time()

        try:
            while remaining > 0 and not self._cancel_current and not self._stop_after_current:
                if opts.prevent_sleep:
                    set_prevent_sleep(True)
                if not self._pause_event.is_set():
                    self._pause_event.wait(timeout=0.25)
                    last_tick = time.time()
                    continue
                time.sleep(0.25)
                now = time.time()
                remaining = max(0.0, remaining - (now - last_tick))
                last_tick = now
                if now - last_ui >= 0.9 or remaining <= 0:
                    last_ui = now
                    m, s = divmod(int(round(remaining)), 60)
                    self.on_progress(idx, f"استراحت و خنک‌سازی ({m:02d}:{s:02d} مانده)", pct, 0.0, elapsed, 0.0, cur_mb)
        finally:
            self._work_since_cool_s = 0.0
            if write_owner:
                if remaining <= 0:
                    cooldown_sync.mark_cooldown_ended("media-archive-compressor")
                else:
                    cooldown_sync.clear_owned_cooldown("media-archive-compressor")
            with self._lock:
                self._in_cooldown = False
                if self._ps_proc is not None and not self._paused:
                    try:
                        self._ps_proc.resume()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
            if not self._cancel_current:
                if self._stop_after_current:
                    self.on_queue_state("STOPPING_AFTER_CURRENT")
                elif self._paused:
                    self.on_queue_state("PAUSED")
                else:
                    self.on_queue_state("RUNNING")
                    self.on_log("▶ پایان استراحت و خنک‌سازی — ادامه پردازش.")
        return time.time() - t_cool_start

    def _run_subprocess_monitored(
        self,
        cmd: List[str],
        idx: int,
        stage_fa: str,
        total_dur_s: float,
        opts: RunOptions,
        parse_progress: bool,
    ) -> Tuple[int, str]:
        kwargs = {}
        if sys.platform == "win32":
            cflags = CREATE_NO_WINDOW
            if opts.low_priority:
                cflags |= BELOW_NORMAL_PRIORITY_CLASS
            kwargs["creationflags"] = cflags

        t_start = time.time()
        paused_accum = 0.0
        stderr_chunks: List[str] = []
        work_limit_s = float(opts.cooldown_work_min) * 60.0 if opts.cooldown_work_min > 0 and opts.cooldown_rest_min > 0 else 0.0
        rest_limit_s = float(opts.cooldown_rest_min) * 60.0 if work_limit_s > 0 else 0.0

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE if parse_progress else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **kwargs,
        )
        with self._lock:
            self._proc = proc
            try:
                self._ps_proc = psutil.Process(proc.pid)
            except psutil.NoSuchProcess:
                self._ps_proc = None
            if self._paused and self._ps_proc is not None:
                try:
                    self._ps_proc.suspend()
                except Exception:
                    pass

        def drain_stderr():
            if proc.stderr:
                for line in proc.stderr:
                    if len(stderr_chunks) < 200:
                        stderr_chunks.append(line)

        t_err = threading.Thread(target=drain_stderr, daemon=True)
        t_err.start()

        out_time_s = 0.0
        total_size_b = 0
        last_emit = 0.0
        last_pct = 0.0
        last_tick = time.time()
        last_seen_ext_end = 0.0

        def _sync_work_tick(now_ts: float) -> None:
            nonlocal last_tick, last_seen_ext_end
            delta = max(0.0, now_ts - last_tick)
            last_tick = now_ts
            # Ignore long stalls (e.g., external suspend by thermal-guard or OS sleep)
            if delta > 15.0:
                paused_extra = delta
            else:
                self._work_since_cool_s += delta
                paused_extra = 0.0
            if work_limit_s > 0 and (paused_extra > 0 or now_ts - last_emit >= 5.0):
                ext = cooldown_sync.read_cooldown()
                try:
                    ext_end = float(ext.get("last_cooldown_ended") or 0.0)
                except (TypeError, ValueError):
                    ext_end = 0.0
                if ext_end > last_seen_ext_end and 0.0 <= (now_ts - ext_end) < work_limit_s:
                    last_seen_ext_end = ext_end
                    self._work_since_cool_s = max(0.0, now_ts - ext_end)

        try:
            if parse_progress and proc.stdout:
                for line in proc.stdout:
                    if self._cancel_current:
                        break
                    if not self._pause_event.is_set():
                        tp = time.time()
                        self._pause_event.wait()
                        paused_accum += time.time() - tp
                        last_tick = time.time()
                    now = time.time()
                    _sync_work_tick(now)
                    line = line.strip()
                    if line.startswith("out_time_us="):
                        val = line.split("=", 1)[1]
                        if val.isdigit():
                            out_time_s = int(val) / 1_000_000.0
                    elif line.startswith("total_size="):
                        val = line.split("=", 1)[1]
                        if val.isdigit():
                            total_size_b = int(val)
                    elif line.startswith("progress="):
                        if now - last_emit >= 0.35 or line.endswith("end"):
                            last_emit = now
                            elapsed = max(0.05, now - t_start - paused_accum)
                            last_pct = min(99.9, (out_time_s / total_dur_s * 100.0)) if total_dur_s > 0 else 0.0
                            spd = out_time_s / elapsed if elapsed > 0 else 0.0
                            eta = max(0.0, (total_dur_s - out_time_s) / spd) if spd > 0.05 else 0.0
                            self.on_progress(idx, stage_fa, last_pct, spd, elapsed, eta, total_size_b / 1048576.0)
                    if (
                        work_limit_s > 0
                        and self._work_since_cool_s >= work_limit_s
                        and not self._stop_after_current
                        and not self._cancel_current
                    ):
                        elapsed = max(0.05, time.time() - t_start - paused_accum)
                        paused_accum += self._maybe_run_cooldown(
                            idx, work_limit_s, rest_limit_s, opts, last_pct, elapsed, total_size_b / 1048576.0
                        )
                        last_tick = time.time()
            else:
                while proc.poll() is None:
                    if self._cancel_current:
                        break
                    if not self._pause_event.is_set():
                        tp = time.time()
                        self._pause_event.wait()
                        paused_accum += time.time() - tp
                        last_tick = time.time()
                    time.sleep(0.25)
                    now = time.time()
                    _sync_work_tick(now)
                    elapsed = max(0.05, now - t_start - paused_accum)
                    self.on_progress(idx, stage_fa, 0.0, 0.0, elapsed, 0.0, 0.0)
                    if (
                        work_limit_s > 0
                        and self._work_since_cool_s >= work_limit_s
                        and not self._stop_after_current
                        and not self._cancel_current
                    ):
                        paused_accum += self._maybe_run_cooldown(
                            idx, work_limit_s, rest_limit_s, opts, 0.0, elapsed, 0.0
                        )
                        last_tick = time.time()
        finally:
            if self._cancel_current and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            rc = proc.wait()
            t_err.join(timeout=3)
            with self._lock:
                self._proc = None
                self._ps_proc = None

        return rc, "".join(stderr_chunks)

    def _run_loop(self, queue: List[dict], state: dict, all_videos: List[dict], opts: RunOptions) -> None:
        if opts.prevent_sleep:
            set_prevent_sleep(True)
        self.on_queue_state("RUNNING")
        STAGING_DIR.mkdir(parents=True, exist_ok=True)
        summary = {"done": 0, "hold": 0, "failed": 0, "cancelled": False, "freed_mb": 0.0}

        try:
            for pos, video in enumerate(queue, start=1):
                if self._stop_after_current or self._cancel_current:
                    break
                if opts.prevent_sleep:
                    set_prevent_sleep(True)
                idx = video["idx"]
                staged_tmp = STAGING_DIR / f"v{idx:03d}.tmp.mp4"
                try:
                    with self._state_lock:
                        preset = effective_preset(video, state)
                    src = Path(video["path"])
                    if preset == "SKIP":
                        continue

                    self.on_log(f"[{pos}/{len(queue)}] شروع #{idx:03d} ({preset}) — {video['name']}")

                    if not src.exists():
                        note = "فایل منبع پیدا نشد (احتمالاً درایو متصل نیست یا جابه‌جا شده)"
                        self._record(state, all_videos, idx, "FAILED", note=note)
                        summary["failed"] += 1
                        self.on_log(f"  ✖ خطا: {note}")
                        continue

                    orig_bytes = src.stat().st_size
                    orig_mb = orig_bytes / 1048576.0
                    src_info = probe_media(src)
                    if not src_info or not src_info["has_video"]:
                        note = "خواندن مشخصات فایل منبع با ffprobe ناموفق بود"
                        self._record(state, all_videos, idx, "FAILED", note=note)
                        summary["failed"] += 1
                        self.on_log(f"  ✖ خطا: {note}")
                        continue

                    need_staging_gb = (orig_mb * 1.15 + 500.0) / 1024.0
                    free_s = get_drive_free_gb(str(STAGING_DIR))
                    if free_s is not None and free_s < need_staging_gb:
                        note = f"فضای خالی درایو موقت کم است ({free_s:.1f} GB < {need_staging_gb:.1f} GB)"
                        self._record(state, all_videos, idx, "HOLD", note=note)
                        summary["hold"] += 1
                        self.on_log(f"  ⚠ توقف روی #{idx:03d}: {note}")
                        break

                    # Multi-audio detection: ask user (with 30s default -> Track 1 only)
                    src_audio_streams = src_info.get("audio_streams") or []
                    selected_audio_tracks: Optional[List[int]] = None
                    multi_audio_note = ""
                    if len(src_audio_streams) > 1:
                        if self.on_choose_audio_tracks is not None:
                            self.on_log(
                                f"  🎧 #{idx:03d} دارای {len(src_audio_streams)} ترک صوتی است — در انتظار انتخاب کاربر (پیش‌فرض پس از ۳۰ ثانیه: فقط ترک ۱)..."
                            )
                            chosen, timed_out = self.on_choose_audio_tracks(
                                idx, video["name"], src, src_info["duration"], src_audio_streams
                            )
                            valid_pos = {int(s["pos"]) for s in src_audio_streams}
                            cleaned = sorted({int(p) for p in (chosen or []) if int(p) in valid_pos})
                            if not cleaned:
                                cleaned = [0]
                            selected_audio_tracks = cleaned
                            human_tracks = ", ".join(str(p + 1) for p in cleaned)
                            if timed_out:
                                multi_audio_note = f" | ترک‌های صوتی: [{human_tracks}] (پیش‌فرض پس از ۳۰ ثانیه)"
                                self.on_log(f"  ⏱ #{idx:03d} زمان تصمیم تمام شد — اعمال پیش‌فرض (فقط ترک {human_tracks}).")
                            else:
                                multi_audio_note = f" | ترک‌های صوتی: [{human_tracks}] (انتخاب کاربر)"
                                self.on_log(f"  ✔ #{idx:03d} ترک‌های صوتی انتخاب‌شده: [{human_tracks}].")
                        else:
                            selected_audio_tracks = [0]
                            multi_audio_note = " | ترک‌های صوتی: [1] (پیش‌فرض بدون رابط کاربری)"
                            self.on_log(
                                f"  ℹ #{idx:03d} دارای {len(src_audio_streams)} ترک صوتی است — حالت بدون GUI، اعمال پیش‌فرض (فقط ترک ۱)."
                            )

                    _safe_unlink(staged_tmp)
                    t_file_start = time.time()

                    # GATE 1 & 2: Encode
                    self._record(state, all_videos, idx, "ENCODING", note="در حال انکود...")
                    cmd = build_ffmpeg_command(
                        video,
                        preset,
                        staged_tmp,
                        audio_tracks=selected_audio_tracks,
                        audio_streams=src_audio_streams if selected_audio_tracks is not None else None,
                    )
                    rc, err = self._run_subprocess_monitored(
                        cmd, idx, "انکود", src_info["duration"], opts, parse_progress=True
                    )
                    if self._cancel_current:
                        _safe_unlink(staged_tmp)
                        self._record(state, all_videos, idx, "PENDING", note="لغو شد توسط کاربر")
                        summary["cancelled"] = True
                        break
                    if rc != 0 or not staged_tmp.exists() or staged_tmp.stat().st_size == 0:
                        _safe_unlink(staged_tmp)
                        note = f"خطای ffmpeg (کد {rc}): {err.strip()[:160]}"
                        self._record(state, all_videos, idx, "FAILED", note=note)
                        summary["failed"] += 1
                        self.on_log(f"  ✖ #{idx:03d} ناموفق: {note}")
                        continue

                    # GATE 3: Size sanity check
                    new_bytes = staged_tmp.stat().st_size
                    new_mb = new_bytes / 1048576.0
                    if new_bytes >= orig_bytes:
                        _safe_unlink(staged_tmp)
                        note = f"حجم جدید کوچک‌تر نشد ({new_mb:.1f} MB ≥ {orig_mb:.1f} MB) — فایل اصلی حفظ شد"
                        self._record(state, all_videos, idx, "HOLD", actual_mb=round(new_mb, 2), note=note)
                        summary["hold"] += 1
                        self.on_log(f"  ⚠ #{idx:03d} HOLD: {note}")
                        continue

                    # GATE 4: Stream & duration check
                    self._record(state, all_videos, idx, "VERIFYING", note="در حال بررسی مشخصات و دیکود کامل...")
                    new_info = probe_media(staged_tmp)
                    expected_a_count = (
                        len(selected_audio_tracks)
                        if selected_audio_tracks is not None
                        else (1 if src_info["has_audio"] else 0)
                    )
                    actual_a_count = len(new_info.get("audio_streams") or [])
                    if (
                        not new_info
                        or not new_info["has_video"]
                        or new_info["width"] != src_info["width"]
                        or new_info["height"] != src_info["height"]
                        or (src_info["has_audio"] and not new_info["has_audio"])
                        or actual_a_count != expected_a_count
                    ):
                        _safe_unlink(staged_tmp)
                        note = (
                            f"عدم تطابق استریم/رزولوشن (قبل {src_info['width']}x{src_info['height']}، "
                            f"ترک صوتی موردانتظار {expected_a_count}، واقعی {actual_a_count})"
                        )
                        self._record(state, all_videos, idx, "HOLD", note=note)
                        summary["hold"] += 1
                        self.on_log(f"  ⚠ #{idx:03d} HOLD: {note}")
                        continue

                    dur_diff = abs(new_info["duration"] - src_info["duration"])
                    if src_info["duration"] > 0 and dur_diff > 2.5:
                        _safe_unlink(staged_tmp)
                        note = f"اختلاف مدت‌زمان بیش از حد مجاز ({dur_diff:.2f}s)"
                        self._record(state, all_videos, idx, "HOLD", note=note)
                        summary["hold"] += 1
                        self.on_log(f"  ⚠ #{idx:03d} HOLD: {note}")
                        continue

                    # GATE 5: Full decode integrity check
                    self.on_log(f"  🔍 #{idx:03d} در حال دیکود کامل جهت اطمینان از سلامت...")
                    dec_cmd = [config.FFMPEG, "-hide_banner", "-v", "error", "-i", str(staged_tmp), "-f", "null", "-"]
                    rc_dec, err_dec = self._run_subprocess_monitored(
                        dec_cmd, idx, "بررسی سلامت (دیکود کامل)", src_info["duration"], opts, parse_progress=False
                    )
                    if self._cancel_current:
                        _safe_unlink(staged_tmp)
                        self._record(state, all_videos, idx, "PENDING", note="لغو شد در مرحله بررسی")
                        summary["cancelled"] = True
                        break
                    preexisting_warn = False
                    if rc_dec != 0:
                        _safe_unlink(staged_tmp)
                        note = f"خطا در دیکود کامل (کد {rc_dec}): {err_dec.strip()[:160]}"
                        self._record(state, all_videos, idx, "HOLD", note=note)
                        summary["hold"] += 1
                        self.on_log(f"  ⚠ #{idx:03d} HOLD: {note}")
                        continue
                    if err_dec.strip():
                        if preset == "COPY_VIDEO":
                            # Compare against source so benign pre-existing stream warnings do not cause false HOLD
                            src_dec_cmd = [config.FFMPEG, "-hide_banner", "-v", "error", "-i", str(src), "-f", "null", "-"]
                            rc_src_dec, err_src_dec = self._run_subprocess_monitored(
                                src_dec_cmd, idx, "مقایسه هشدار با فایل منبع", src_info["duration"], opts, parse_progress=False
                            )
                            if self._cancel_current:
                                _safe_unlink(staged_tmp)
                                self._record(state, all_videos, idx, "PENDING", note="لغو شد در مرحله بررسی")
                                summary["cancelled"] = True
                                break
                            new_lines = {_normalize_ffmpeg_error(ln) for ln in err_dec.splitlines() if ln.strip()}
                            src_lines = {_normalize_ffmpeg_error(ln) for ln in err_src_dec.splitlines() if ln.strip()}
                            if rc_src_dec == 0 and new_lines and new_lines.issubset(src_lines):
                                preexisting_warn = True
                                self.on_log(f"  ℹ #{idx:03d} هشدار دیکود عیناً در فایل منبع هم وجود داشت — عبور امن")
                            else:
                                _safe_unlink(staged_tmp)
                                note = f"خطای جدید در دیکود کامل: {err_dec.strip()[:160]}"
                                self._record(state, all_videos, idx, "HOLD", note=note)
                                summary["hold"] += 1
                                self.on_log(f"  ⚠ #{idx:03d} HOLD: {note}")
                                continue
                        else:
                            _safe_unlink(staged_tmp)
                            note = f"خطا در دیکود کامل: {err_dec.strip()[:160]}"
                            self._record(state, all_videos, idx, "HOLD", note=note)
                            summary["hold"] += 1
                            self.on_log(f"  ⚠ #{idx:03d} HOLD: {note}")
                            continue

                    # GATE 6: SHA-256 verified atomic replace on target drive (with Windows lock retry)
                    self._record(state, all_videos, idx, "REPLACING", note="تطبیق SHA-256 و جایگزینی امن...")
                    self.on_progress(idx, "کپی امن و تطبیق SHA-256", 99.0, 0.0, time.time() - t_file_start, 0.0, new_mb)
                    final_path = src.with_suffix(".mp4")
                    tmp_on_target = final_path.with_name(final_path.stem + ".compressed.tmp.mp4")

                    free_t = get_drive_free_gb(str(src.parent))
                    need_t_gb = (new_mb + 200.0) / 1024.0
                    if free_t is not None and free_t < need_t_gb:
                        _safe_unlink(staged_tmp)
                        note = f"فضای خالی درایو مقصد کم است ({free_t:.2f} GB < {need_t_gb:.2f} GB)"
                        self._record(state, all_videos, idx, "HOLD", note=note)
                        summary["hold"] += 1
                        self.on_log(f"  ⚠ #{idx:03d} HOLD: {note}")
                        continue

                    try:
                        h_src = sha256_file(staged_tmp, lambda: self._cancel_current)
                        shutil.copyfile(staged_tmp, tmp_on_target)
                        h_dst = sha256_file(tmp_on_target, lambda: self._cancel_current)
                        if h_src != h_dst:
                            _safe_unlink(tmp_on_target)
                            raise RuntimeError("عدم تطابق SHA-256 پس از کپی")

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
                    except InterruptedError:
                        _safe_unlink(tmp_on_target)
                        _safe_unlink(staged_tmp)
                        self._record(state, all_videos, idx, "PENDING", note="لغو شد در مرحله کپی")
                        summary["cancelled"] = True
                        break
                    except Exception as e:
                        _safe_unlink(tmp_on_target)
                        _safe_unlink(staged_tmp)
                        note = f"خطای جایگزینی: {e}"
                        self._record(state, all_videos, idx, "FAILED", note=note)
                        summary["failed"] += 1
                        self.on_log(f"  ✖ #{idx:03d} ناموفق: {note}")
                        continue

                    saved_mb = orig_mb - new_mb
                    saved_pct = (saved_mb / orig_mb * 100.0) if orig_mb > 0 else 0.0
                    elapsed_s = time.time() - t_file_start
                    note = f"تأیید کامل (diff={new_info['duration']-src_info['duration']:+.2f}s، SHA-256 OK)"
                    if multi_audio_note:
                        note += multi_audio_note
                    if preexisting_warn:
                        note += " | هشدار قدیمی منبع"
                    if opts.keep_backup:
                        note += " | نسخه قبلی در _backup_originals"
                    self._record(
                        state, all_videos, idx, "DONE",
                        actual_mb=round(new_mb, 2),
                        saved_mb=round(saved_mb, 2),
                        saved_pct=round(saved_pct, 1),
                        elapsed_s=round(elapsed_s, 1),
                        final_path=str(final_path),
                        note=note,
                    )
                    summary["done"] += 1
                    summary["freed_mb"] += saved_mb
                    self.on_progress(idx, "تکمیل شد", 100.0, 0.0, elapsed_s, 0.0, new_mb)
                    self.on_log(
                        f"  ✅ #{idx:03d} کامل: {orig_mb:.1f} → {new_mb:.1f} MB "
                        f"(-{saved_pct:.1f}% / صرفه‌جویی {saved_mb:.1f} MB در {elapsed_s/60:.1f} دقیقه)"
                    )
                except Exception as e:
                    _safe_unlink(staged_tmp)
                    note = f"خطای غیرمنتظره: {e}"
                    try:
                        self._record(state, all_videos, idx, "FAILED", note=note)
                    except Exception:
                        pass
                    summary["failed"] += 1
                    self.on_log(f"  ✖ #{idx:03d} خطای غیرمنتظره (رد شد و صف ادامه می‌یابد): {e}")
                    continue
        finally:
            try:
                if STAGING_DIR.exists() and not any(STAGING_DIR.iterdir()):
                    STAGING_DIR.rmdir()
            except OSError:
                pass
            if opts.prevent_sleep:
                set_prevent_sleep(False)
            _release_lock(LOCK_FILE)
            with self._lock:
                self._running = False
                self._paused = False
                self._pause_event.set()
            with self._state_lock:
                self._state = None
            self.on_queue_state("IDLE")
            self.on_finished(summary)

    def _record(
        self,
        state: dict,
        all_videos: List[dict],
        idx: int,
        status: str,
        actual_mb: Optional[float] = None,
        saved_mb: Optional[float] = None,
        saved_pct: Optional[float] = None,
        elapsed_s: Optional[float] = None,
        final_path: Optional[str] = None,
        note: str = "",
    ) -> None:
        k = str(idx)
        with self._state_lock:
            entry = state["items"].get(k, {})
            entry["status"] = status
            entry["note"] = note
            entry["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            if actual_mb is not None:
                entry["actual_mb"] = actual_mb
            if saved_mb is not None:
                entry["saved_mb"] = saved_mb
            if saved_pct is not None:
                entry["saved_pct"] = saved_pct
            if elapsed_s is not None:
                entry["elapsed_s"] = elapsed_s
            if final_path is not None:
                entry["final_path"] = final_path
            state["items"][k] = entry
            try:
                save_state(state, STATE_JSON)
            except OSError as e:
                self.on_log(f"  ⚠ خطای ذخیره state.json برای #{idx:03d}: {e}")
            try:
                export_csv(all_videos, state, REPORT_CSV)
            except Exception:
                pass
            snapshot = dict(entry)
        self.on_item_update(idx, status, snapshot)
