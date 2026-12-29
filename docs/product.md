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
- Phase 1 video planning (`planner.py`): recursive folder scanning + Windows `.lnk` shortcut following (deduplicated), real `3×5s` `libx265 CRF 28` sample encodes, 6-frame contact sheets (`thumbs/vXXX.jpg`), 15s preview reels (`clips/vXXX_reel.mp4`), pure-Python visual frame metrics (`flat_ratio`, `white_ratio`, `edge_ratio`) for initial `PENDING_REVIEW` drafts (no folder hardcoding), post-profile `< 20%` savings `COPY_VIDEO` downgrade, and atomic `video_plan.{json,csv,html}` generation.
- Executing, monitoring, pausing, resuming, stopping, and overriding a per-video compression plan (`video_plan.json`).
- Scanning standalone audio-only folders recursively (also following Windows `.lnk` shortcuts, auto-skipping `<= 72 kbps` and any file with a video stream) and parallel batch compression to `MP3 64 kbps mono 44.1 kHz` with metadata preserved (no audio filters/denoising).
- Safe temp/staging cleanup (`cleanup_temp_files` with `dry_run` preview) removing only stale `*.tmp` / `*.tmp.*` in staging, empty `thumb_*` dirs, dead `run.lock`, and `_test_comparison` / `_profile_samples` folders under caller-supplied roots (never `_backup_originals/` or original media).
- Native RTL Persian desktop GUI (`main_gui.py` + `Start Video Compressor.bat`) with three tabs: Video, Audio, and Video Planner.
- `stdio` MCP server (`mcp_server.py`) with 23 tools (12 video + 7 audio + 4 planner/cleanup) mirroring the GUI's planning, inspection, scanning, override, cleanup, and queue-control actions.
- Safe 6-gate verification and atomic replacement (or backup retention) in `engine.py` and `audio_engine.py`.

**Out of scope (not implemented in this repository):**
- Audio `L-R` stereo diff / `LUFS` / `SNR` analyzer (omitted because the app applies no denoising, EQ, or loudness normalization).
- Audio denoising, EQ, loudness normalization, or alternative audio codecs/bitrates.
- Hardware GPU encoding (`NVENC`), multi-file parallel video encoding, remote servers, or cloud storage integration.

## Current capabilities and workflows

### Desktop GUI workflow
1. Loads `video_plan.json` and `state.json` from the configured `plan_dir`.
2. Displays live KPI cards (overall completion, actual GB saved, estimated remaining hours, free space on staging and source drives, queue status), active-file progress bar (stage, `%`, speed `×`, elapsed, ETA, current output MB), and a collapsible live log console.
3. Filters rows by folder (`group`), profile (`preset`), and status (`PENDING`, `ENCODING`, `VERIFYING`, `REPLACING`, `DONE`, `HOLD`, `FAILED`, `SKIPPED`).
4. Lets the user override any unfinished row's preset inline (`COPY_VIDEO`, `WHITEBOARD_FAINT`, `TALKING_HEAD`, `ROOM_MIXED`, `SCREEN_SHARE`, `SKIP`) and persist overrides across restarts.
5. Offers context-menu actions per row: open preview clip, open thumbnail, open containing folder, reset to `PENDING` (`retry`), or mark `SKIP`.
6. Runs queues scoped to `PHASE2` (`COPY_VIDEO` only), `ALL_PENDING`, filtered `GROUP`, or `SELECTED` table rows, ordered `FAST_FIRST`, `SAVINGS_FIRST`, or `INDEX`.
7. Supports four queue controls: **Start / Resume**, **Instant Pause** (OS-level suspend/resume with `0%` CPU and no lost progress), **Stop After Current File**, and **Cancel Current File** (with confirmation; removes temp files and preserves the original).
8. Optional runtime toggles: low CPU priority (`BELOW_NORMAL_PRIORITY_CLASS` on Windows), Windows sleep prevention while running/paused/cooling down (refreshed per item; hardware lid-close actions remain governed by OS Power Options), periodic thermal cooldown (`x` min heavy work / `y` min rest, GUI default **`45 / 5` min** — `90%` duty cycle), and original handling (delete after SHA-256 verification vs move to `_backup_originals/`).
9. Exports `progress_report.csv` automatically on status changes and on demand.
10. Uses RTL-safe tab sizing (`WideTabBar`) so Persian tab titles render without clipping on Windows, and opens a modal `MultiAudioDialog` whenever a video contains more than one audio track (with 30-second auto-default to Track 1).

### Standalone Audio workflow
1. Pick a root folder and scan recursively (excludes `_backup_originals`, `_test_comparison`, and `_profile_samples`, and skips any container containing a video stream).
2. `ffprobe` inspects codec, channels, sample rate, duration, and bitrate; files already `<= 72 kbps` are marked `SKIPPED_ALREADY_LOW` and left untouched.
3. All `PENDING` files encode in parallel (`1–8` workers, default `4`) to **`MP3 64 kbps mono 44.1 kHz`** (`libmp3lame`, `-vn`, `-map_metadata 0`, `-id3v2_version 3`, no filters).
4. Each file passes staging disk check, size reduction check, stream check (`mp3`, `1ch`, `44100 Hz`), full decode with no hard errors, decoded duration match (`<= 2.5 s`), and **SHA-256** verified atomic replacement (converting non-`.mp3` extensions such as `.aac` to `.mp3` before unlinking the original, or moving originals to `_backup_originals/` in backup mode).
5. Supports instant pause/resume, graceful stop after in-flight files complete, persistent `audio_state.json`, and `audio_report.csv` export.

### Video Planner workflow
1. Pick a root archive folder (optionally following Windows `.lnk` shortcuts up to depth 2, deduplicated by lowercase resolved path; `_backup_originals`, `_test_comparison`, `_profile_samples`, and `meeting-silence-tool` `<stem> - old.<ext>` / `- old2` backups are excluded).
2. For each unique video, `planner.py` probes metadata, builds a 3×2 contact sheet (`1440×540` JPEG at `10%–85%`), computes pure-Python `160×90` pixel metrics (`flat_ratio`, `edge_ratio`, `white_ratio` at `20%, 50%, 80%`), runs real `3×5s` `libx265 CRF 28` sample encodes (`aq-mode=2:no-sao=1`, `fps=min(10, src_fps)`), and creates a 15s preview reel (`3×5s` concat with audio when present).
3. Draft presets are marked `PENDING_REVIEW` using only per-video technical safety and pixel thresholds (no folder-name hardcoding). Low-bitrate sources (`<= 320 kbps`), small HEVC (`<= 650 kbps`), or videos where estimated encoded bitrate is `>= 80%` of source auto-downgrade to `COPY_VIDEO` (or `SKIP` when audio savings are also negligible).
4. Writes `video_plan.json`, `video_plan.csv`, and interactive RTL Persian `video_plan.html` atomically when not cancelled, and reloads Tab 1 automatically in the GUI.
5. **AI-agent review step:** the generated `PENDING_REVIEW` draft is designed to be reviewed video-by-video by an AI agent (following [planner-agent-guide.md](planner-agent-guide.md)) using each video's contact sheet and 15s audio+video reel, batch review JSON schema, decision rubric, and hard technical overrides.

### Safe temp cleanup workflow
- `cleanup_temp_files(scan_roots=None, dry_run=True)` previews reclaimable files/dirs before deletion.
- Skips staging and lock cleanup whenever `run.lock` points to any live PID (including the current process).
- Removes only `*.tmp` / `*.tmp.*` files and empty `thumb_*` subdirs inside `staging_dir`, dead `run.lock`, and `_test_comparison` / `_profile_samples` folders under `scan_roots`. Never touches `_backup_originals/` or original media files.

### MCP workflow
MCP clients connect to `mcp_server.py` over `stdio` and can:
- Read live video/audio/planner state and analytics (`get_status`, `list_videos`, `get_video`, `get_summary`, `get_logs`, `export_report`, `get_audio_status`, `list_audio_files`, `export_audio_report`, `get_plan_status`).
- Plan archives, scan standalone audio folders, adjust unfinished video items, and clean stale temp files (`plan_videos`, `stop_plan_scan`, `scan_audio`, `set_video_preset`, `retry_video`, `cleanup_temp_files`).
- Control video and audio queues (`start_queue`, `toggle_pause`, `stop_after_current`, `cancel_current`, `start_audio_batch`, `toggle_audio_pause`, `stop_audio_batch`).

## Observable rules and constraints

- **Native resolution preserved:** re-encoding never downscales video width or height; outputs that do not match source dimensions are held (`HOLD`).
- **Frame-rate floor:** `WHITEBOARD_FAINT` and `TALKING_HEAD` cap at `15 fps`; `ROOM_MIXED` and `SCREEN_SHARE` cap at `10 fps`. Sources already below a profile's target FPS keep their original frame rate (never upsampled).
- **Audio rule (`compute_audio_action` / `compute_track_audio_action`):** sources with `0` channels produce no audio change (`NONE`); mono `<= 98 kbps` and `opus`/`vorbis` `<= 98 kbps` are copied (`COPY`); all other audio streams encode to `AAC 96 kbps` mono (`AAC_96K_MONO`).
- **Multi-audio videos (`> 1` audio track):**
  - The GUI opens a modal selection dialog listing every audio track (codec, channels, bitrate, sample rate, language/title, planned action), with a **20-second sample playback** button for each track and checkboxes to keep or remove tracks (**at least 1 track must remain selected**).
  - Every kept track is processed according to the standard audio rule (`COPY` or `AAC 96k mono`) and verified by exact stream count in Gate 4.
  - **Default & 30-second timeout:** Default selection is **Track 1 kept, all other tracks removed**. If the user has not decided within **30 seconds** of the dialog opening, this default is applied automatically and processing proceeds without blocking an unattended queue. The same default (`Track 1 only`) applies in headless/MCP runs without a GUI callback, and the final track choice (including whether timeout triggered) is recorded in `state.json` and `progress_report.csv`.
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
  - Full decode (`ffmpeg -v error -f null -`) must exit `0`; re-encoded outputs must emit empty stderr, whereas `COPY_VIDEO` compares any non-empty stderr against the original source and passes only if every warning already existed in the source.
  - Target copy must match staging **SHA-256** digest before original replacement/removal (with exponential-backoff retry for transient Windows file locks).
- **Immutability of active/completed entries:** preset overrides and retries are rejected for videos in `DONE`, `ENCODING`, `VERIFYING`, or `REPLACING`; overrides/retries made on pending items while a queue runs are applied safely through the worker snapshot.
- **Single-instance execution:** only one GUI or MCP queue can encode against a given `plan_dir` at a time (`run.lock`).
- **No accidental overwrites on failure:** any check failure or unexpected per-item exception (including `ffprobe` timeouts) marks that item `HOLD` or `FAILED`, removes temporary files, keeps the original untouched, and continues the queue (except low staging disk space, which stops the queue).

## Limitations and current gaps

- GUI warns cleanly if `video_plan.json` is not yet created and provides the Video Planner tab to generate it directly; automated drafts remain `PENDING_REVIEW` because subtle faint-text legibility still benefits from human review via the contact sheet and 15s reel.
- GUI labels, tooltips, and engine log messages are currently Persian-only (RTL); MCP tool descriptions and return keys are English.
- Remaining-time estimates in KPI cards and `get_status`/`get_summary` come from static `est_encode_min` values stored in `video_plan.json`, not dynamically extrapolated from live runs.
- `get_logs()` returns only the in-memory ring buffer (up to 300 lines) of the current MCP server process, not historical GUI logs.
- Test coverage (`tests/test_mcp_and_engine.py`) covers 10 isolated unit/integration tests: video command building, queue selection/ordering, audio command generation, real `ffmpeg` audio scan/skip/batch compression, real `ffmpeg` Phase 1 planner pipeline (including odd-width preview reel and `COPY_VIDEO` downgrade), Windows `.lnk` shortcut discovery & exclusions, `cleanup_temp_files` safety invariants, unattended reliability fixes (retry on `PermissionError`, `TimeoutExpired`, per-item exception isolation, state isolation, Gate 5 `COPY_VIDEO` warning diff with pointer normalization), real `ffmpeg` multi-audio preview/keep-both/30s-default execution, periodic thermal cooldown suspend/resume/cancel, and MCP tool flows. `WideTabBar` and `MultiAudioDialog` layouts were visually screenshot-verified on Windows; full GUI click-through tests are not automated.

## Future work

No future features are committed here. Any new initiative (such as integrating a plan-generation CLI, English/Persian GUI localization, or live ETA recalibration) should be labeled planned and linked from [index.md](index.md) before work begins.
