# Product

Status: current. Audience: users and contributors evaluating or changing behavior. Installation and quick-start commands live in the [README](../README.md); technical structure lives in [architecture.md](architecture.md); all sources are routed from the [index](index.md).

## Purpose and audience

Media Archive Compressor is a local, safe, resumable tool for compressing large lecture and workshop video archives while keeping **small or faint text** (whiteboards, handwritten marker notes, and dense screen-shares) readable and **speaker audio** clear.

It serves:
- **End users / operators** running long multi-hour compression queues on a desktop machine who need full pause/resume/cancel control without risking irreplaceable recordings.
- **AI agents / automation clients** connecting via MCP (`stdio`) to inspect progress, override presets, control queues safely, and export reports.

## Problem

Bulk re-encoding educational archives with naive presets commonly causes three failures:
1. Destroying faint whiteboard handwriting or tiny screen-share text (via downscaling or overly aggressive CRF/hardware encoders).
2. Wasting hours re-encoding low-bitrate videos for little or no savings (or inflating file size).
3. Corrupting or losing originals on crashes, power loss, low disk space, or partial writes.

## Scope

**In scope (implemented):**
- Executing, monitoring, pausing, resuming, stopping, and overriding a pre-built per-video compression plan (`video_plan.json`).
- Native RTL Persian desktop GUI (`main_gui.py` + `Start Video Compressor.bat`).
- `stdio` MCP server (`mcp_server.py`) with 12 tools mirroring the GUI's inspection, override, and queue-control actions.
- Safe 6-gate verification and atomic replacement (or backup retention) in `engine.py`.

**Out of scope (not implemented in this repository):**
- Generating `video_plan.json`, extracting contact sheets/preview clips, or automated visual classification of raw folders.
- Audio-only batch processing (e.g. standalone `.mp3`/`.aac` archives) or neural denoising/normalization.
- Hardware GPU encoding (`NVENC`), multi-file parallel encoding, remote servers, or cloud storage integration.

## Current capabilities and workflows

### Desktop GUI workflow
1. Loads `video_plan.json` and `state.json` from the configured `plan_dir`.
2. Displays live KPI cards (overall completion, actual GB saved, estimated remaining hours, free space on staging and source drives, queue status), active-file progress bar (stage, `%`, speed `×`, elapsed, ETA, current output MB), and a collapsible live log console.
3. Filters rows by folder (`group`), profile (`preset`), and status (`PENDING`, `ENCODING`, `VERIFYING`, `REPLACING`, `DONE`, `HOLD`, `FAILED`, `SKIPPED`).
4. Lets the user override any unfinished row's preset inline (`COPY_VIDEO`, `WHITEBOARD_FAINT`, `TALKING_HEAD`, `ROOM_MIXED`, `SCREEN_SHARE`, `SKIP`) and persist overrides across restarts.
5. Offers context-menu actions per row: open preview clip, open thumbnail, open containing folder, reset to `PENDING` (`retry`), or mark `SKIP`.
6. Runs queues scoped to `PHASE2` (`COPY_VIDEO` only), `ALL_PENDING`, filtered `GROUP`, or `SELECTED` table rows, ordered `FAST_FIRST`, `SAVINGS_FIRST`, or `INDEX`.
7. Supports four queue controls: **Start / Resume**, **Instant Pause** (OS-level suspend/resume with `0%` CPU and no lost progress), **Stop After Current File**, and **Cancel Current File** (with confirmation; removes temp files and preserves the original).
8. Optional runtime toggles: low CPU priority (`BELOW_NORMAL_PRIORITY_CLASS` on Windows), Windows sleep prevention while running, and original handling (delete after SHA-256 verification vs move to `_backup_originals/`).
9. Exports `progress_report.csv` automatically on status changes and on demand.

### MCP workflow
MCP clients connect to `mcp_server.py` over `stdio` and can:
- Read live state and analytics (`get_status`, `list_videos`, `get_video`, `get_summary`, `get_logs`, `export_report`).
- Adjust unfinished items (`set_video_preset`, `retry_video`).
- Control processing (`start_queue`, `toggle_pause`, `stop_after_current`, `cancel_current`).

## Observable rules and constraints

- **Native resolution preserved:** re-encoding never downscales video width or height; outputs that do not match source dimensions are held (`HOLD`).
- **Frame-rate floor:** `WHITEBOARD_FAINT` and `TALKING_HEAD` cap at `15 fps`; `ROOM_MIXED` and `SCREEN_SHARE` cap at `10 fps`. Sources already below a profile's target FPS keep their original frame rate (never upsampled).
- **Audio rule (`compute_audio_action`):** sources with `0` channels produce no audio change (`NONE`); mono `<= 98 kbps` and `opus`/`vorbis` `<= 98 kbps` are copied (`COPY`); all other audio streams encode to `AAC 96 kbps` mono (`AAC_96K_MONO`).
- **Video profiles (`PRESET_PARAMS`):**
  - `COPY_VIDEO`: `-c:v copy` (no video re-encode).
  - `WHITEBOARD_FAINT`: `libx265 -preset fast -crf 26 -x265-params aq-mode=2:no-sao=1`.
  - `TALKING_HEAD`: `libx265 -preset fast -crf 27 -x265-params aq-mode=2:no-sao=1`.
  - `ROOM_MIXED` and `SCREEN_SHARE`: `libx265 -preset fast -crf 28 -x265-params aq-mode=2:no-sao=1`.
  - Re-encoded outputs use `-tag:v hvc1`, `-write_tmcd 0`, and `-movflags +faststart`.
  - Final output extension is `.mp4`; when replacing a non-`.mp4` source (e.g. `.mkv`), the new `.mp4` is written, verified, and renamed before unlinking the original (unless backup mode is enabled).
- **Safety thresholds:**
  - Staging free space must be at least `orig_mb * 1.15 + 500 MB`.
  - Target drive free space must be at least `new_mb + 200 MB`.
  - Output must be strictly smaller than input (`new_bytes < orig_bytes`).
  - Duration difference between output and source must be `<= 2.5 s`.
  - Full decode (`ffmpeg -v error -f null -`) must exit `0` with empty stderr.
  - Target copy must match staging **SHA-256** digest before original replacement/removal.
- **Immutability of active/completed entries:** preset overrides and retries are rejected for videos in `DONE`, `ENCODING`, `VERIFYING`, or `REPLACING`.
- **Single-instance execution:** only one GUI or MCP queue can encode against a given `plan_dir` at a time (`run.lock`).
- **No accidental overwrites on failure:** any check failure marks the item `HOLD` or `FAILED`, removes temporary files, keeps the original untouched, and continues (except low staging disk space, which stops the queue).

## Limitations and current gaps

- Requires an externally created `video_plan.json`; the app warns cleanly if the file is missing rather than crashing, but cannot scan folders itself.
- GUI labels, tooltips, and engine log messages are currently Persian-only (RTL); MCP tool descriptions and return keys are English.
- Remaining-time estimates in KPI cards and `get_status`/`get_summary` come from static `est_encode_min` values stored in `video_plan.json`, not dynamically extrapolated from live runs.
- `get_logs()` returns only the in-memory ring buffer (up to 300 lines) of the current MCP server process, not historical GUI logs.
- Test coverage (`tests/test_mcp_and_engine.py`) currently covers command building, queue selection/ordering, and MCP read/override/retry/export/idle-control flows in isolation; it does not run automated end-to-end `ffmpeg` encoding or GUI widget tests.

## Future work

No future features are committed here. Any new initiative (such as integrating a plan-generation CLI, English/Persian GUI localization, or live ETA recalibration) should be labeled planned and linked from [index.md](index.md) before work begins.
