"""Simple, transparent, full-control MCP server (stdio) for Media Archive Compressor."""

import collections
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP

import config
from audio_engine import (
    AudioCompressionEngine,
    AudioRunOptions,
    export_audio_csv,
    load_audio_state,
    scan_audio_folder,
    summarize_audio_state,
)
from engine import (
    VALID_PRESETS,
    CompressionEngine,
    RunOptions,
    _is_other_run_locked,
    build_ffmpeg_command,
    build_queue,
    cleanup_temp_files as _cleanup_temp_files,
    effective_preset,
    export_csv,
    get_drive_free_gb,
    item_status,
    load_plan,
    load_state,
    save_state,
)
from planner import analyze_video_library

mcp = FastMCP(
    "media-archive-compressor",
    instructions=(
        "Manage and safely run a reviewed video compression plan (video_plan.json). "
        "For Phase 1 planning, call plan_videos to prepare raw artifacts (PENDING_REVIEW drafts, "
        "contact sheets, 15s reels, 3x5s x265 probes), then follow docs/planner-agent-guide.md "
        "to inspect every video individually before Phase 2/3 compression. "
        "Use get_status/list_videos/get_video/get_summary to inspect, "
        "set_video_preset/retry_video to adjust, and start_queue/toggle_pause/"
        "stop_after_current/cancel_current to control safe 6-gate processing. "
        "Every replacement verifies full decode, duration match, and SHA-256."
    ),
)

_lock = threading.Lock()
_logs: "collections.deque[str]" = collections.deque(maxlen=300)
_queue_state = "IDLE"
_active_progress: Dict[str, Any] = {}
_last_summary: Optional[Dict[str, Any]] = None
_active_state: Optional[dict] = None
_active_videos: Optional[List[dict]] = None


def _log(msg: str) -> None:
    with _lock:
        _logs.append(f"[{time.strftime('%H:%M:%S')}] {msg}")


def _on_item_update(idx: int, status: str, entry: dict) -> None:
    with _lock:
        if _active_state is not None:
            _active_state["items"][str(idx)] = entry


def _on_progress(
    idx: int, stage: str, pct: float, spd: float, elapsed: float, eta: float, cur_mb: float
) -> None:
    with _lock:
        _active_progress.clear()
        _active_progress.update({
            "idx": idx,
            "stage": stage,
            "pct": round(pct, 1),
            "speed_x": round(spd, 2),
            "elapsed_s": round(elapsed, 1),
            "eta_s": round(eta, 1),
            "cur_out_mb": round(cur_mb, 2),
        })


def _on_queue_state(code: str) -> None:
    global _queue_state
    with _lock:
        _queue_state = code
        if code == "IDLE":
            _active_progress.clear()


def _on_finished(summary: dict) -> None:
    global _last_summary
    with _lock:
        _last_summary = dict(summary)
    _log(
        f"Queue finished — done={summary['done']}, hold={summary['hold']}, "
        f"failed={summary['failed']}, cancelled={summary['cancelled']}, "
        f"freed_mb={summary['freed_mb']:.1f}"
    )


_engine = CompressionEngine(
    on_log=_log,
    on_item_update=_on_item_update,
    on_progress=_on_progress,
    on_queue_state=_on_queue_state,
    on_finished=_on_finished,
)

_audio_queue_state = "IDLE"
_audio_active_state: Optional[dict] = None
_audio_last_summary: Optional[Dict[str, Any]] = None


def _on_audio_item_update(key: str, entry: dict) -> None:
    with _lock:
        if _audio_active_state is not None:
            _audio_active_state["items"][key] = entry


def _on_audio_queue_state(code: str) -> None:
    global _audio_queue_state
    with _lock:
        _audio_queue_state = code


def _on_audio_finished(summary: dict) -> None:
    global _audio_last_summary
    with _lock:
        _audio_last_summary = dict(summary)
    _log(
        f"Audio batch finished — done={summary['done']}, hold={summary['hold']}, "
        f"failed={summary['failed']}, freed_mb={summary['freed_mb']:.1f}"
    )


_audio_engine = AudioCompressionEngine(
    on_log=_log,
    on_item_update=_on_audio_item_update,
    on_queue_state=_on_audio_queue_state,
    on_finished=_on_audio_finished,
)


def _audio_snapshot() -> dict:
    with _lock:
        if _audio_engine.is_running and _audio_active_state is not None:
            return _audio_active_state
    return load_audio_state()


def _snapshot() -> tuple[List[dict], dict]:
    if not config.PLAN_JSON.exists():
        raise FileNotFoundError(f"Plan file not found: {config.PLAN_JSON} (set VAC_PLAN_DIR or config.local.json)")
    videos = load_plan()
    with _lock:
        if _engine.is_running and _active_state is not None:
            return videos, _active_state
    # Refresh from disk so changes made in GUI are reflected immediately
    return videos, load_state()


def _drive_report(videos: List[dict]) -> Dict[str, float]:
    drives: Dict[str, float] = {}
    targets = [str(config.STAGING_DIR)] + [str(v.get("drive") or Path(v["path"]).drive) for v in videos]
    for target in targets:
        key = target[:2].upper() if len(target) >= 2 and target[1] == ":" else target
        if not key or key in drives:
            continue
        free_gb = get_drive_free_gb(target)
        if free_gb is not None:
            drives[key] = round(free_gb, 2)
    return drives


@mcp.tool()
def get_status() -> dict:
    """Return live queue state, active job progress, overall counts, savings, and free drive space."""
    videos, state = _snapshot()
    counts: Dict[str, int] = {}
    saved_mb = 0.0
    rem_min = 0.0
    for v in videos:
        st = item_status(v, state)
        counts[st] = counts.get(st, 0) + 1
        entry = state["items"].get(str(v["idx"]), {})
        if st == "DONE":
            saved_mb += float(entry.get("saved_mb", 0.0))
        elif st in ("PENDING", "ENCODING", "VERIFYING", "REPLACING") and effective_preset(v, state) != "SKIP":
            rem_min += float(v.get("est_encode_min", 0.0))

    with _lock:
        q_state = _queue_state
        prog = dict(_active_progress)
        last_sum = dict(_last_summary) if _last_summary else None

    return {
        "queue_state": q_state,
        "total_videos": len(videos),
        "counts": counts,
        "actual_saved_gb": round(saved_mb / 1024.0, 2),
        "est_remaining_hours": round(rem_min / 60.0, 2),
        "active_job": prog or None,
        "last_run_summary": last_sum,
        "free_space_gb": _drive_report(videos),
        "plan_dir": str(config.PLAN_DIR),
        "staging_dir": str(config.STAGING_DIR),
    }


@mcp.tool()
def list_videos(
    group: Optional[str] = None,
    preset: Optional[str] = None,
    status: Optional[str] = None,
    has_whiteboard: Optional[bool] = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """List and filter videos from the plan with current status, preset, and size estimates."""
    videos, state = _snapshot()
    matched = []
    for v in videos:
        ep = effective_preset(v, state)
        st = item_status(v, state)
        if group and v.get("group") != group:
            continue
        if preset and ep != preset:
            continue
        if status and st != status:
            continue
        if has_whiteboard is not None and bool(v.get("has_whiteboard")) != has_whiteboard:
            continue
        entry = state["items"].get(str(v["idx"]), {})
        matched.append({
            "idx": v["idx"],
            "name": v["name"],
            "group": v["group"],
            "preset": ep,
            "status": st,
            "orig_mb": v["orig_mb"],
            "est_mb": v["est_mb"],
            "actual_mb": entry.get("actual_mb"),
            "est_saved_pct": v["est_saved_pct"],
            "actual_saved_pct": entry.get("saved_pct"),
            "est_encode_min": v["est_encode_min"],
            "has_whiteboard": bool(v.get("has_whiteboard")),
            "has_small_text": bool(v.get("has_small_text")),
            "motion": v.get("motion", ""),
        })

    safe_limit = max(1, min(500, limit))
    safe_offset = max(0, offset)
    return {
        "total_matched": len(matched),
        "offset": safe_offset,
        "limit": safe_limit,
        "videos": matched[safe_offset:safe_offset + safe_limit],
    }


@mcp.tool()
def get_video(idx: int) -> dict:
    """Return full technical specs, review notes, current status, and planned ffmpeg command for one video."""
    videos, state = _snapshot()
    v = next((x for x in videos if int(x["idx"]) == idx), None)
    if not v:
        raise ValueError(f"Video idx={idx} not found in plan.")
    ep = effective_preset(v, state)
    st = item_status(v, state)
    entry = state["items"].get(str(idx), {})
    preview_out = config.STAGING_DIR / f"v{idx:03d}.tmp.mp4"
    cmd_preview = build_ffmpeg_command(v, ep, preview_out) if ep != "SKIP" else []
    return {
        **v,
        "effective_preset": ep,
        "status": st,
        "runtime_entry": entry or None,
        "planned_command": cmd_preview,
    }


@mcp.tool()
def get_summary() -> dict:
    """Return aggregated before/after sizes, savings, and remaining hours grouped by preset and folder."""
    videos, state = _snapshot()
    by_preset: Dict[str, dict] = {}
    by_group: Dict[str, dict] = {}
    for v in videos:
        ep = effective_preset(v, state)
        st = item_status(v, state)
        entry = state["items"].get(str(v["idx"]), {})
        orig_gb = float(v["orig_mb"]) / 1024.0
        after_gb = float(entry["actual_mb"]) / 1024.0 if (st == "DONE" and "actual_mb" in entry) else float(v["est_mb"]) / 1024.0
        hrs = float(v["est_encode_min"]) / 60.0 if st not in ("DONE", "SKIPPED") and ep != "SKIP" else 0.0

        for bucket, key in ((by_preset, ep), (by_group, v["group"])):
            b = bucket.setdefault(key, {"count": 0, "done": 0, "orig_gb": 0.0, "after_gb": 0.0, "rem_hours": 0.0})
            b["count"] += 1
            if st == "DONE":
                b["done"] += 1
            b["orig_gb"] += orig_gb
            b["after_gb"] += after_gb
            b["rem_hours"] += hrs

    for bucket in (by_preset, by_group):
        for b in bucket.values():
            b["orig_gb"] = round(b["orig_gb"], 2)
            b["after_gb"] = round(b["after_gb"], 2)
            b["saved_gb"] = round(b["orig_gb"] - b["after_gb"], 2)
            b["saved_pct"] = round((1.0 - b["after_gb"] / b["orig_gb"]) * 100.0, 1) if b["orig_gb"] else 0.0
            b["rem_hours"] = round(b["rem_hours"], 2)

    return {"by_preset": by_preset, "by_group": by_group}


@mcp.tool()
def set_video_preset(idx: int, preset: str) -> dict:
    """Override a video's encoding preset (COPY_VIDEO, WHITEBOARD_FAINT, TALKING_HEAD, ROOM_MIXED, SCREEN_SHARE, SKIP)."""
    if preset not in VALID_PRESETS:
        raise ValueError(f"Invalid preset '{preset}'. Must be one of: {VALID_PRESETS}")
    videos, state = _snapshot()
    v = next((x for x in videos if int(x["idx"]) == idx), None)
    if not v:
        raise ValueError(f"Video idx={idx} not found.")
    st = item_status(v, state)
    if st in ("DONE", "ENCODING", "VERIFYING", "REPLACING"):
        raise ValueError(f"Cannot modify preset while status is '{st}'.")

    k = str(idx)
    if preset == v["preset"]:
        state["preset_overrides"].pop(k, None)
    else:
        state["preset_overrides"][k] = preset
    if preset == "SKIP":
        state["items"].setdefault(k, {})["status"] = "SKIPPED"
    elif state["items"].get(k, {}).get("status") == "SKIPPED":
        state["items"][k]["status"] = "PENDING"
    if _engine.is_running:
        updated = _engine.apply_override(idx, v["preset"], preset)
        if updated is not None:
            state["items"][k] = updated
    else:
        save_state(state)
    _log(f"Preset override #{idx:03d} -> {preset}")
    return {"idx": idx, "preset": preset, "status": item_status(v, state)}


@mcp.tool()
def retry_video(idx: int) -> dict:
    """Reset a HOLD, FAILED, or SKIPPED video back to PENDING so it can be processed again."""
    videos, state = _snapshot()
    v = next((x for x in videos if int(x["idx"]) == idx), None)
    if not v:
        raise ValueError(f"Video idx={idx} not found.")
    st = item_status(v, state)
    if st in ("DONE", "ENCODING", "VERIFYING", "REPLACING"):
        raise ValueError(f"Cannot retry while status is '{st}'.")

    k = str(idx)
    note = "Reset via MCP for retry"
    state["items"].setdefault(k, {})["status"] = "PENDING"
    state["items"][k]["note"] = note
    if state["preset_overrides"].get(k) == "SKIP":
        state["preset_overrides"].pop(k, None)
    if _engine.is_running:
        updated = _engine.reset_pending(idx, v["preset"], note)
        if updated is not None:
            state["items"][k] = updated
    else:
        save_state(state)
    _log(f"Retry queued for #{idx:03d}")
    return {"idx": idx, "preset": effective_preset(v, state), "status": "PENDING"}


@mcp.tool()
def start_queue(
    scope: str = "PHASE2",
    order: str = "FAST_FIRST",
    group: Optional[str] = None,
    indices: Optional[List[int]] = None,
    keep_backup: bool = False,
    low_priority: bool = False,
    prevent_sleep: bool = True,
    cooldown_work_min: float = 0.0,
    cooldown_rest_min: float = 0.0,
) -> dict:
    """Start processing videos in the background using the 6-gate safety pipeline.

    scope: 'PHASE2' (COPY_VIDEO only), 'ALL_PENDING', 'GROUP' (pass group), or 'SELECTED' (pass indices).
    order: 'FAST_FIRST', 'SAVINGS_FIRST', or 'INDEX'.
    keep_backup: if True, moves originals into _backup_originals/ instead of deleting after SHA-256 verification.
    cooldown_work_min / cooldown_rest_min: optional periodic thermal rest (e.g. 45 / 5 min); 0 disables.
    Headless multi-audio videos (>1 track) default to Track 1 only.
    """
    global _active_state, _active_videos
    if scope not in ("PHASE2", "ALL_PENDING", "GROUP", "SELECTED"):
        raise ValueError(f"Invalid scope '{scope}'.")
    if order not in ("FAST_FIRST", "SAVINGS_FIRST", "INDEX"):
        raise ValueError(f"Invalid order '{order}'.")
    if _engine.is_running:
        return {"started": False, "reason": "A queue is already running in this MCP session."}

    videos, state = _snapshot()
    queue = build_queue(videos, state, scope=scope, order=order, group=group, indices=indices)
    if not queue:
        return {"started": False, "reason": "No matching pending videos for the requested scope."}

    opts = RunOptions(
        keep_backup=keep_backup,
        low_priority=low_priority,
        prevent_sleep=prevent_sleep,
        cooldown_work_min=max(0.0, float(cooldown_work_min)),
        cooldown_rest_min=max(0.0, float(cooldown_rest_min)),
    )
    with _lock:
        _active_state = state
        _active_videos = videos
    ok = _engine.start(queue, state, videos, opts)
    if not ok:
        return {"started": False, "reason": "Another GUI or MCP run currently holds run.lock."}

    est_gb = round(sum(float(v["est_saved_mb"]) for v in queue) / 1024.0, 2)
    est_h = round(sum(float(v["est_encode_min"]) for v in queue) / 60.0, 2)
    return {
        "started": True,
        "queued_count": len(queue),
        "est_saved_gb": est_gb,
        "est_hours": est_h,
        "keep_backup": keep_backup,
    }


@mcp.tool()
def toggle_pause() -> dict:
    """Instantly suspend or resume the active ffmpeg subprocess (0% CPU while paused)."""
    if not _engine.is_running:
        return {"ok": False, "reason": "No active queue running."}
    paused = _engine.toggle_pause()
    return {"ok": True, "paused": paused, "queue_state": "PAUSED" if paused else "RUNNING"}


@mcp.tool()
def stop_after_current() -> dict:
    """Gracefully stop the queue after the currently active file finishes and passes verification."""
    if not _engine.is_running:
        return {"ok": False, "reason": "No active queue running."}
    _engine.request_stop_after_current()
    return {"ok": True, "queue_state": "STOPPING_AFTER_CURRENT"}


@mcp.tool()
def cancel_current() -> dict:
    """Immediately cancel the active encode, delete temp files, keep the original untouched, and stop."""
    if not _engine.is_running:
        return {"ok": False, "reason": "No active queue running."}
    _engine.request_cancel_current()
    return {"ok": True, "queue_state": "CANCELLING"}


@mcp.tool()
def get_logs(limit: int = 40) -> dict:
    """Return the most recent log lines from this MCP server session."""
    n = max(1, min(300, limit))
    with _lock:
        lines = list(_logs)[-n:]
    return {"count": len(lines), "lines": lines}


@mcp.tool()
def export_report() -> dict:
    """Write an up-to-date progress_report.csv and return its file path."""
    videos, state = _snapshot()
    out = export_csv(videos, state)
    return {"report_path": str(out), "total_rows": len(videos)}


@mcp.tool()
def scan_audio(root_dir: str, follow_shortcuts: bool = True) -> dict:
    """Recursively scan root_dir (optionally following Windows .lnk) for standalone audio-only files."""
    if _audio_engine.is_running:
        return {"ok": False, "reason": "Audio batch is currently running."}
    existing = load_audio_state()
    state = scan_audio_folder(Path(root_dir), existing_state=existing, follow_shortcuts=follow_shortcuts)
    summary = summarize_audio_state(state)
    _log(f"Audio scan complete: {summary['total_files']} files in {summary['root_dir']} (follow_shortcuts={follow_shortcuts})")
    return {"ok": True, **summary}


@mcp.tool()
def get_audio_status() -> dict:
    """Return audio queue state, counts, savings, and last run summary."""
    state = _audio_snapshot()
    with _lock:
        q_state = _audio_queue_state
        last_sum = dict(_audio_last_summary) if _audio_last_summary else None
    return {
        "queue_state": q_state,
        **summarize_audio_state(state),
        "last_run_summary": last_sum,
    }


@mcp.tool()
def list_audio_files(
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """List scanned audio-only files with codec, channels, bitrate, status, and savings."""
    state = _audio_snapshot()
    items = sorted(state.get("items", {}).values(), key=lambda x: x.get("rel", ""))
    if status:
        items = [it for it in items if it.get("status") == status]
    safe_limit = max(1, min(500, limit))
    safe_offset = max(0, offset)
    return {
        "total_matched": len(items),
        "offset": safe_offset,
        "limit": safe_limit,
        "files": items[safe_offset:safe_offset + safe_limit],
    }


@mcp.tool()
def start_audio_batch(
    workers: int = 4,
    keep_backup: bool = False,
    low_priority: bool = False,
    prevent_sleep: bool = True,
) -> dict:
    """Start parallel MP3 64k mono 44.1 kHz compression (full decode + duration + SHA-256 verified)."""
    global _audio_active_state
    if _audio_engine.is_running:
        return {"started": False, "reason": "Audio batch is already running in this MCP session."}
    state = _audio_snapshot()
    pending = [it for it in state.get("items", {}).values() if it.get("status") == "PENDING"]
    if not pending:
        return {"started": False, "reason": "No pending audio files. Run scan_audio first."}
    opts = AudioRunOptions(
        workers=max(1, min(8, int(workers))),
        keep_backup=keep_backup,
        low_priority=low_priority,
        prevent_sleep=prevent_sleep,
    )
    with _lock:
        _audio_active_state = state
    ok = _audio_engine.start(state, opts)
    if not ok:
        return {"started": False, "reason": "Another video or audio job currently holds run.lock."}
    est_saved_gb = round(sum(float(it.get("est_saved_mb") or 0.0) for it in pending) / 1024.0, 2)
    return {
        "started": True,
        "queued_count": len(pending),
        "workers": opts.workers,
        "est_saved_gb": est_saved_gb,
        "keep_backup": keep_backup,
    }


@mcp.tool()
def toggle_audio_pause() -> dict:
    """Instantly suspend or resume all active audio ffmpeg workers."""
    if not _audio_engine.is_running:
        return {"ok": False, "reason": "No active audio batch running."}
    paused = _audio_engine.toggle_pause()
    return {"ok": True, "paused": paused, "queue_state": "PAUSED" if paused else "RUNNING"}


@mcp.tool()
def stop_audio_batch() -> dict:
    """Gracefully stop launching new audio files (in-flight files finish and verify safely)."""
    if not _audio_engine.is_running:
        return {"ok": False, "reason": "No active audio batch running."}
    _audio_engine.request_stop()
    return {"ok": True, "queue_state": "STOPPING_AFTER_CURRENT"}


@mcp.tool()
def export_audio_report() -> dict:
    """Write an up-to-date audio_report.csv and return its file path."""
    state = _audio_snapshot()
    out = export_audio_csv(state)
    return {"report_path": str(out), "total_rows": len(state.get("items", {}))}


_plan_running = False
_plan_done = 0
_plan_total = 0
_plan_current = ""
_plan_last_summary: Optional[Dict[str, Any]] = None
_plan_last_error: Optional[str] = None
_plan_stop_event: Optional[threading.Event] = None


def _on_plan_progress(done: int, total: int, name: str) -> None:
    global _plan_done, _plan_total, _plan_current
    with _lock:
        _plan_done = done
        _plan_total = total
        _plan_current = name


@mcp.tool()
def plan_videos(root_dir: str, follow_shortcuts: bool = True, workers: int = 2) -> dict:
    """Prepare Phase 1 evidence (PENDING_REVIEW draft, 3x5s x265 probes, sheets, 15s reels); review per docs/planner-agent-guide.md."""
    global _plan_running, _plan_done, _plan_total, _plan_current, _plan_last_summary, _plan_last_error, _plan_stop_event
    root = Path(root_dir)
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Directory not found: {root}")
    with _lock:
        if _plan_running or _engine.is_running or _audio_engine.is_running:
            return {"started": False, "reason": "Another video/audio/planner job is already running in this MCP session."}
        if _is_other_run_locked(config.LOCK_FILE):
            return {"started": False, "reason": "Another GUI or MCP run currently holds run.lock."}
        ev = threading.Event()
        _plan_running = True
        _plan_done = 0
        _plan_total = 0
        _plan_current = ""
        _plan_last_error = None
        _plan_stop_event = ev

    def _run_plan() -> None:
        global _plan_running, _plan_last_summary, _plan_last_error, _plan_stop_event
        try:
            res = analyze_video_library(
                root,
                follow_shortcuts=follow_shortcuts,
                workers=max(1, min(4, int(workers))),
                stop_event=ev,
                on_progress=_on_plan_progress,
                on_log=_log,
                prevent_sleep=True,
            )
            with _lock:
                _plan_last_summary = dict(res)
        except Exception as e:
            with _lock:
                _plan_last_error = str(e)
            _log(f"Planner failed: {e}")
        finally:
            with _lock:
                _plan_running = False
                _plan_stop_event = None

    threading.Thread(target=_run_plan, daemon=True).start()
    return {"started": True, "root_dir": str(root.resolve()), "follow_shortcuts": follow_shortcuts, "workers": max(1, min(4, int(workers)))}


@mcp.tool()
def get_plan_status() -> dict:
    """Return live Phase 1 planner scan progress, last summary, and last error."""
    with _lock:
        return {
            "running": _plan_running,
            "done": _plan_done,
            "total": _plan_total,
            "current_file": _plan_current,
            "last_summary": dict(_plan_last_summary) if _plan_last_summary else None,
            "last_error": _plan_last_error,
        }


@mcp.tool()
def stop_plan_scan() -> dict:
    """Signal an active Phase 1 planner scan to stop cleanly without overwriting existing plan files."""
    with _lock:
        ev = _plan_stop_event
        running = _plan_running
    if not running or ev is None:
        return {"ok": False, "reason": "No active planner scan running."}
    ev.set()
    _log("Planner stop requested via MCP.")
    return {"ok": True, "stopping": True}


@mcp.tool()
def cleanup_temp_files(scan_roots: Optional[List[str]] = None, dry_run: bool = True) -> dict:
    """Safely find/remove stale staging *.tmp files, dead run.lock, and _test_comparison/_profile_samples dirs."""
    return _cleanup_temp_files(scan_roots=scan_roots, dry_run=dry_run)


if __name__ == "__main__":
    mcp.run(transport="stdio")
