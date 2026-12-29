# Architecture

Status: current. Audience: contributors and coding agents modifying this repository. For user-facing behavior and product rules see [product.md](product.md); for setup and usage see [README](../README.md); for all documentation see the [index](index.md).

## Structure and responsibilities

This repository is a small, light-profile Python application with six runtime modules, one Windows launcher, and one isolated test file:

- [`config.py`](../config.py) — resolves runtime paths (`PLAN_DIR`, `STAGING_DIR`, `PLAN_JSON`, `STATE_JSON`, `REPORT_CSV`, `LOCK_FILE`) and external binaries (`FFMPEG`, `FFPROBE`) in priority order: environment variables (`VAC_PLAN_DIR`, `VAC_STAGING_DIR`, `VAC_FFMPEG`, `VAC_FFPROBE`) → gitignored `config.local.json` → portable defaults (`./data`, `./staging`, `shutil.which`).
- [`engine.py`](../engine.py) — owns video encoding command construction (`build_ffmpeg_command`, `compute_video_target`, `compute_audio_action`, `compute_track_audio_action`), multi-track probing (`probe_media` returning `audio_streams`, `timeout=60`, handling `TimeoutExpired`/`OSError`) and short sample extraction (`extract_audio_preview`), queue selection/ordering (`build_queue`), Windows file-lock retry helpers (`_retry_fs`, `_safe_replace`, `_safe_move`, `_safe_unlink`), persistent JSON/CSV I/O (`load_plan`, `load_state`, `save_state`, `export_csv`), single-instance locking (`_acquire_lock`, `_release_lock`), hardened Windows sleep control (`set_prevent_sleep` using explicit `c_uint32` flags with `ES_AWAYMODE_REQUIRED` and fallback), safe temp/staging cleanup (`cleanup_temp_files`), and the background worker (`CompressionEngine`) implementing the 6-gate pipeline, `psutil` suspend/resume, `_state_lock`-guarded `apply_override` / `reset_pending`, and per-item fault isolation.
- [`cooldown_sync.py`](../cooldown_sync.py) — lightweight shared JSON coordination (`cooldown_state.json`, override with `MEDIA_SUITE_COOLDOWN_FILE`) so `media-archive-compressor` and `thermal-guard` share periodic cooldown state without double-resting (and ignores long external suspend stalls in `_work_since_cool_s`).
- [`planner.py`](../planner.py) — thin evidence-preparation helper for the [AI-agent planning workflow](planner-agent-guide.md): owns shared recursive media discovery with Windows `.lnk` shortcut resolution (`resolve_windows_shortcuts` via PowerShell `WScript.Shell` JSON stdin with UTF-8 encoding, no `pywin32`), deduplication and excluded-dir/` - old` backup filtering (`discover_media_files`), pure-Python `160×90` RGB frame metrics (`compute_frame_metrics`, no `numpy`), 6-frame contact sheets (`make_contact_sheet`), 15s preview reels (`make_preview_reel`, even-dimension filter), real `3×5s` `libx265 CRF 28` sample encodes (`sample_encode_3x5s`), per-video `PENDING_REVIEW` draft rules + `< 20%` `COPY_VIDEO` downgrade, and atomic `video_plan.{json,csv,html}` generation (`analyze_video_library`, sharing `run.lock`).
- [`audio_engine.py`](../audio_engine.py) — reuses `planner.discover_media_files` for recursive standalone audio scanning (`scan_audio_folder`, optional `.lnk` following, auto-skipping `<= 72 kbps` and video containers), reuses `_safe_replace` / `_safe_move` / `_safe_unlink` and `set_prevent_sleep` from `engine.py`, owns exact approved command construction (`build_audio_command` for `MP3 64k mono 44.1 kHz` with ID3v2.3 metadata and no filters), `audio_state.json` / `audio_report.csv` persistence with crash recovery, and the parallel worker (`AudioCompressionEngine`, `1–8` workers, sharing `run.lock` with video and planner jobs) performing full decode, duration match (`<= 2.5 s`), and SHA-256 atomic replacement.
- [`main_gui.py`](../main_gui.py) — thin RTL Persian PyQt5 frontend (`MainWindow`) with three tabs (Video, Audio, Video Planner) using `WideTabBar` to prevent RTL tab clipping, `MultiAudioDialog` (with `PreviewBridge` for async 20s playback, min-1-track guard, and 30s default timer), thread-safe `apply_override` / `reset_pending` delegation while running, Qt `Bridge` / `AudioBridge` / `PlannerBridge` signals, and dry-run-confirmed temp cleanup dialogs.
- [`mcp_server.py`](../mcp_server.py) — thin `FastMCP("media-archive-compressor")` server over `stdio` exposing 23 tools (12 video + 7 audio + 4 planner/cleanup) backed by `engine.py`, `audio_engine.py`, and `planner.py`. Delegates active-run overrides/retries via `apply_override` / `reset_pending`, stores session logs in a bounded in-memory `deque(maxlen=300)`, and never writes to `stdout` outside the MCP protocol.
- [`Start Video Compressor.bat`](../Start%20Video%20Compressor.bat) — Windows launcher preferring `pythonw` (no console window) and falling back to `python`.
- [`tests/test_mcp_and_engine.py`](../tests/test_mcp_and_engine.py) — `unittest` suite exercising command generation, queue filtering/ordering, and MCP tool behavior inside temporary directories.

Because all runtime modules are compact and single-purpose, separate `docs/modules/<module>.md` files are intentionally omitted.

## Dependencies and trust boundaries

- **Runtime dependencies** ([`requirements.txt`](../requirements.txt)): `PyQt5` (desktop UI), `psutil` (OS-level process suspend/resume and lock PID liveness checks), and `mcp` (`FastMCP` server).
- **External binaries & OS helpers:** `ffmpeg` (with `libx265`, `libx264`, `libmp3lame`, and `aac`) and `ffprobe`, invoked via `subprocess.Popen` / `subprocess.run` argument lists (never `shell=True`); on Windows, `resolve_windows_shortcuts` invokes `powershell -NoProfile` with `WScript.Shell` and UTF-8 JSON over stdin/stdout (no `pywin32` dependency).
- **Trust boundaries:**
  - `video_plan.json` supplies source file paths and baseline metadata; the engine reads them directly and performs destructive replacement only after all 6 verification gates pass (or moves originals to `_backup_originals/` when `keep_backup=True`).
  - `cleanup_temp_files` only deletes `*.tmp` / `*.tmp.*` files and empty `thumb_*` subdirs inside `staging_dir`, dead `run.lock` (never when PID is alive, including the current process), and exact `_test_comparison` / `_profile_samples` dirs under caller-supplied roots while pruning `_backup_originals`.
  - `mcp_server.py` runs locally over `stdio` under the caller's OS permissions and exposes no arbitrary shell execution or network listener.
  - `config.local.json` and all plan/state/report/media artifacts stay outside Git via `.gitignore`.

## Data flow and execution lifecycle

```text
config.py (env / config.local.json / defaults)
        │
        ▼
  planner.py (discover + .lnk -> 3x5s x265 + 6-frame sheet + 15s reel + pixel metrics)
        │  writes atomically (skipped if stopped)
        ▼
  video_plan.{json,csv,html} + thumbs/ + clips/
        │
        ▼
  video_plan.json ──► build_queue() ──► CompressionEngine (worker thread)
        ▲                                      │
        │                                      ├──► Gate 1-2: ffmpeg encode -> <staging>/vXXX.tmp.mp4 (-progress pipe:1)
   main_gui.py /                               ├──► Gate 3:   verify new_bytes < orig_bytes
   mcp_server.py                               ├──► Gate 4:   ffprobe stream/width/height/duration (±2.5s)
        ▲                                      ├──► Gate 5:   ffmpeg full decode (-v error -f null -)
        │                                      └──► Gate 6:   copy + SHA-256 verify + os.replace (or _backup_originals/)
        └── state.json & progress_report.csv ◄─┘
```

1. **Snapshot sync:** when `mcp_server.py` is idle, `_snapshot()` reloads `state.json` from disk on every read/write call, so changes performed in the GUI are immediately visible to MCP clients (and vice versa once a queue finishes or updates `state.json`).
2. **Thread safety & file-lock resilience:** `CompressionEngine` deep-copies `state` on `start()`, guards `_proc`, `_ps_proc`, `_paused`, and `_running` with `_lock`, guards state mutations with `_state_lock` (exposing `apply_override()` / `reset_pending()` so live UI/MCP edits never race with `_record()`), coordinates pauses with a `threading.Event`, drains `stderr` on a dedicated daemon thread to prevent pipe deadlocks, and performs atomic writes/swaps/deletes via `_safe_replace` / `_safe_move` / `_safe_unlink` (exponential backoff on transient `PermissionError` and Windows `WinError 5/32/33`).
3. **Live progress, sleep prevention, & periodic cooldown:** encoding invokes `ffmpeg` with `-progress pipe:1 -nostats` and emits throttled updates (`>= 0.35 s` or on `progress=end`), subtracting accumulated paused and cooldown durations from elapsed time so speed (`×`) and ETA remain accurate. When `cooldown_work_min > 0` and `cooldown_rest_min > 0` (GUI default `45 / 5`), `_work_since_cool_s` accumulates active unpaused work across items and mid-encode; upon reaching the threshold, `_run_cooldown()` suspends `ffmpeg` via `psutil`, transitions state to `COOLDOWN` with live countdown, keeps `set_prevent_sleep(True)` active, and exits immediately on `cancel_current()` or `stop_after_current()`. When `prevent_sleep=True`, `set_prevent_sleep(True)` is called on the worker thread at start, refreshed before each queued item and during cooldown, and cleared only in `finally:`.
4. **Pause/resume:** `toggle_pause()` calls `psutil.Process.suspend()` / `.resume()` directly on the active `ffmpeg` PID (suspending all encoder threads on Windows). On cancel or stop-after-current while paused, the engine resumes before waiting/terminating to avoid hangs.

## Persistence and state

There is **no database**, schema, or migration system in this repository, so `docs/database.md` is intentionally omitted. All persistence is local file-based under `PLAN_DIR`:

- `video_plan.json` — read-only input manifest describing each video (`idx`, `group`, `path`, `orig_mb`, source media metadata, `preset`, estimates, and review notes).
- `state.json` — runtime state containing `items` (per-`idx` status, actual MB, savings, elapsed seconds, `final_path`, `note`, `updated_at`) and `preset_overrides` (per-`idx` preset overrides). Never modifies `video_plan.json`.
- `progress_report.csv` — UTF-8-SIG video report regenerated atomically after each state update and via `export_report()`.
- `audio_state.json` and `audio_report.csv` — standalone audio scan/runtime state and UTF-8-SIG report under `PLAN_DIR` (resets interrupted `ENCODING` / `VERIFYING` / `REPLACING` entries to `PENDING` on load when no live process holds `run.lock`).
- `run.lock` — JSON `{pid, started_at}` file ensuring mutual exclusion across separate GUI/MCP processes and between video and audio batches; stale locks whose PID no longer exists (`psutil.pid_exists`) are ignored and overwritten.
- `<staging_dir>/v<idx>.tmp.mp4` and `<target_dir>/<stem>.compressed.tmp.mp4` — transient files removed after completion, cancellation, or gate failure. Empty `STAGING_DIR` is removed when the queue exits.

## Failure and recovery behavior

- **Missing source, unreadable metadata, or `ffprobe` timeout (`60 s`):** marked `FAILED` with a Persian reason; queue proceeds to the next file.
- **Unexpected per-item exception:** caught inside `_run_loop`, safely unlinks `staged_tmp`, records `FAILED` (best-effort), logs the error, and continues processing remaining items instead of aborting the queue.
- **Insufficient staging space:** marks current file `HOLD` and **stops the queue** immediately to avoid repeated failures.
- **Insufficient target drive space / size did not shrink / resolution or stream mismatch / duration diff `> 2.5 s` / full decode error:** deletes temporary file, marks item `HOLD`, leaves original untouched, and continues. On `COPY_VIDEO`, if `ffmpeg` exits `0` with non-empty stderr, the engine compares error lines against a source decode and lets the file proceed only when every warning already existed in the source.
- **Copy SHA-256 mismatch or persistent OS replace exception (after retries):** deletes target temp and staging temp, marks item `FAILED`, preserves original, and continues.
- **Non-`.mp4` source replacement (e.g. `.mkv`):** refuses to overwrite if `<stem>.mp4` already exists; otherwise atomically places `.mp4`, verifies file existence and byte length, and only then unlinks the original (unless `keep_backup=True`, which moves the original to `_backup_originals/` first).
- **Unexpected exit / crash / power loss:** on next `load_state()`, when no live process holds `run.lock`, any entry left in `ENCODING`, `VERIFYING`, or `REPLACING` is automatically reset to `PENDING`. Originals remain intact because deletion/replacement only happens in Gate 6.
- **Multi-audio selection callback (`on_choose_audio_tracks`):** `probe_media()` returns full per-track metadata (`audio_streams`). When `len(audio_streams) > 1`, `CompressionEngine` blocks its worker thread on a `threading.Event` while `MainWindow` shows `MultiAudioDialog` (with async 20s MP3 sample extraction via `extract_audio_preview()` into `staging_dir` cleaned up on close, min-1-track guard, and a 30-second `QTimer` auto-applying default `[0]`). Without a callback (headless/MCP), `[0]` is applied immediately. `build_ffmpeg_command()` emits explicit `-map 0:a:{pos}` and per-output-stream `-c:a:{out_i}` flags, and Gate 4 enforces `len(new_info["audio_streams"]) == expected_count`.
- **Window close during active run:** `MainWindow.closeEvent` blocks accidental exit and lets the user choose between graceful stop-after-current, immediate cancel (leaving the original intact), or continuing.

## Known implementation nuances

- Module-level constants in `engine.py` (`PLAN_DIR`, `PLAN_JSON`, `STATE_JSON`, `REPORT_CSV`, `STAGING_DIR`, `LOCK_FILE`) are bound at import time from `config.py`; tests that redirect paths at runtime must patch both modules (see [`tests/test_mcp_and_engine.py`](../tests/test_mcp_and_engine.py)).
- `config.FFMPEG` and `config.FFPROBE` are read dynamically during subprocess execution so runtime overrides take effect without re-importing `engine.py`.
- `start_queue()` runs in a background thread inside the MCP server process; if the MCP client restarts or terminates the server while running, OS termination stops the worker and `state.json` resets the interrupted item on next load.
- In `AudioCompressionEngine`, `toggle_pause()` suspends active encode subprocesses only; `_decode_check_and_duration` finishes the current file's verification step before pausing further launches.

## Verification

- Automated tests: `python -m unittest discover -s tests -v` (11 isolated tests covering profile command building, queue scopes/ordering, audio command generation + real `ffmpeg` audio scan/skip/batch, real `ffmpeg` Phase 1 planner pipeline + odd-width preview reel + `COPY_VIDEO` downgrade, Windows `.lnk` shortcut discovery & exclusions, `cleanup_temp_files` safety invariants, unattended reliability fixes including retry/timeout/loop-isolation/state-isolation/Gate-5-diff with pointer normalization, real `ffmpeg` multi-audio preview/keep-both/30s-default execution, periodic thermal cooldown suspend/resume/cancel, cross-app cooldown coordination, and MCP tool flows including idle guards).
- `WideTabBar` and `MultiAudioDialog` were visually screenshot-verified on Windows; `set_prevent_sleep()` was verified directly against `kernel32.SetThreadExecutionState` on 64-bit Python. End-to-end 6-gate encoding, `psutil` suspend/resume, duration verification, SHA-256 swap, and `_backup_originals` backup retention were manually smoke-tested on temporary video copies outside this repository before publication; automated CI tests are not currently configured.
