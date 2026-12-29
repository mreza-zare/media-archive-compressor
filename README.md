# Media Archive Compressor

A safe, resumable desktop GUI and MCP server for planning and compressing large lecture/workshop archives: **Phase 1 video planning** (recursive + Windows `.lnk` discovery, real `3×5s` `libx265` probing, 6-frame contact sheets, 15s preview reels, and interactive HTML reports), **video compression** (keeping small or faint whiteboard/screen-share text readable and speaker audio clear), and **standalone audio compression** (batch `MP3 64 kbps mono 44.1 kHz` with metadata preserved and automatic skipping of already small files `<= 72 kbps`).

- **Desktop GUI (`main_gui.py`):** Native RTL Persian PyQt5 dashboard with three tabs — **Video** (live progress, instant OS-level pause/resume, graceful stop, per-video preset overrides, drive free-space monitor), **Audio** (folder + `.lnk` scan, auto-skip `<= 72 kbps`, parallel `MP3 64k mono` batching), and **Video Planner** (`.lnk`-aware discovery, `3×5s` sample encoding, thumbnails, 15s clips, `video_plan.{json,csv,html}`, and safe temp cleanup).
- **MCP Server (`mcp_server.py`):** Clean 23-tool `FastMCP` (`stdio`) server for planning archives, inspecting plans, adjusting presets, scanning/compressing standalone audio, starting/pausing/stopping queues, checking live progress/logs, cleaning stale temp files, and exporting CSV reports from any MCP client.
- **6-Gate Safety Engine (`engine.py` & `audio_engine.py`):** Encodes to staging first and never overwrites or deletes an original until every check passes (disk space → encode → smaller size → stream/resolution/duration match → full decode with zero errors → SHA-256 copy check + atomic swap).

---

## Encoding Profiles

All re-encoding profiles preserve the **full native resolution** and use `libx265` with `aq-mode=2:no-sao=1` to protect fine edges and faint marker strokes. Audio defaults to **AAC 96 kbps mono** (and copies mono `<= 98 kbps` or Opus/Vorbis `<= 98 kbps` untouched).

**Multi-audio videos (`> 1` audio track):**
- In the **Desktop GUI**, a decision dialog opens showing each track's specs with a **20-second preview playback button** and keep/remove checkboxes (**at least 1 track must remain**; all kept tracks are processed with the standard audio rule).
- **Default & 30-second timeout:** Track 1 is checked and all other tracks are unchecked by default. If no decision is submitted within **30 seconds** of the dialog opening (or when running headless via MCP without a GUI), the app automatically applies the default (**process Track 1, remove all other tracks**) and continues the queue so unattended runs never hang.

| Profile | Video Settings | Audio Settings | Use Case |
| --- | --- | --- | --- |
| `COPY_VIDEO` | `-c:v copy` (untouched) | `AAC 96k mono` or `copy` | Already low-bitrate videos (`<= 320 kbps`), small HEVC, or `< 20%` video savings |
| `WHITEBOARD_FAINT` | `libx265`, `15 fps`, `CRF 26`, `aq-mode=2:no-sao=1` | `AAC 96k mono` or `copy` | Physical whiteboards, distant boards, or faint handwritten marker text |
| `TALKING_HEAD` | `libx265`, `15 fps`, `CRF 27`, `aq-mode=2:no-sao=1` | `AAC 96k mono` or `copy` | Close-up speaker / interview videos where smooth motion matters |
| `ROOM_MIXED` | `libx265`, `10 fps`, `CRF 28`, `aq-mode=2:no-sao=1` | `AAC 96k mono` or `copy` | Wide room cameras or mixed room camera + digital screen-share |
| `SCREEN_SHARE` | `libx265`, `10 fps`, `CRF 28`, `aq-mode=2:no-sao=1` | `AAC 96k mono` or `copy` | Pure digital screen-shares, slides, docs, or browser tabs |
| `SKIP` | Untouched | Untouched | Exclude from queue |

---

## Safety & Crash Recovery

Every processed video passes all **6 gates** sequentially:

1. **Disk-space check** on both staging and target drives before encoding starts.
2. **Isolated encode** to `<staging_dir>/v<idx>.tmp.mp4` (`-movflags +faststart`, `-tag:v hvc1`).
3. **Size sanity check** (`new_size < orig_size`; otherwise held as `HOLD` and original kept).
4. **Metadata & duration check** (exact width/height preserved, audio stream preserved, duration diff `<= 2.5 s`).
5. **Full decode verification** (`ffmpeg -v error -f null -` must exit `0`; re-encoded files require empty stderr, while `COPY_VIDEO` compares any non-empty stderr against the original source so benign pre-existing warnings do not trigger false `HOLD`s).
6. **SHA-256 verified atomic replacement** onto the target drive (with retry/backoff for transient Windows file locks, or moves the original into `_backup_originals/` when backup mode is enabled).

Additional safeguards:
- **Instant Pause/Resume** suspends/resumes the OS process via `psutil` (`0%` CPU while paused, zero lost frames).
- **Single-instance lock (`run.lock`)** prevents the GUI and MCP server from encoding concurrently.
- **Persistent state (`state.json`)** auto-resets any interrupted `ENCODING` / `VERIFYING` / `REPLACING` entry back to `PENDING` on restart; writes and final swaps retry transient Windows `PermissionError` / `WinError 5/32/33` locks with exponential backoff.
- **Fault isolation** wraps `probe_media` (`60 s` timeout) and every queue item in `try/except` so a single problematic file logs an error and the remaining queue continues.
- **Thread-safe live overrides** deep-copy `state` on queue start and guard updates via `_state_lock` (`apply_override` / `reset_pending`), preventing GUI/MCP edits from colliding with the worker.
- **Windows sleep prevention** (`SetThreadExecutionState` with `uint32` flags `ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED`, fallback, and per-item refresh) while a queue is actively running, paused, or in cooldown (optional toggle; cannot override a physical lid-close policy set to Sleep in Windows Power Options).
- **Periodic thermal cooldown** (`cooldown_work_min` / `cooldown_rest_min`, GUI default **`45 min` work / `5 min` rest** — `90%` duty cycle): suspends `ffmpeg` mid-encode or between files via `psutil` (`0%` CPU) so laptops shed heat cleanly while staying responsive to Pause/Stop/Cancel and keeping sleep prevention active.

---

## Requirements

- **Python 3.10+**
- **FFmpeg & FFprobe** (with `libx265` and `aac`) on `PATH`, or configured explicitly
- Python packages:

```bash
pip install -r requirements.txt
```

---

## Configuration

Settings resolve in this order (highest priority first):

1. Environment variables: `VAC_PLAN_DIR`, `VAC_STAGING_DIR`, `VAC_FFMPEG`, `VAC_FFPROBE`
2. Local gitignored file: `config.local.json` (copy from `config.example.json`)
3. Defaults: `./data`, `./staging`, `ffmpeg` / `ffprobe` from `PATH`

Example `config.local.json`:

```json
{
  "plan_dir": "D:/video-plan",
  "staging_dir": "D:/video-staging",
  "ffmpeg": "ffmpeg",
  "ffprobe": "ffprobe"
}
```

### Expected `video_plan.json` Schema

Place `video_plan.json` inside `plan_dir`:

```json
{
  "videos": [
    {
      "idx": 1,
      "group": "Course A",
      "drive": "D:",
      "name": "lecture01.mp4",
      "path": "D:/Videos/Course A/lecture01.mp4",
      "thumb": "thumbs/v001.jpg",
      "clip": "clips/v001_reel.mp4",
      "orig_mb": 1200.5,
      "duration_min": 90.0,
      "res": "1920x1080",
      "src_v_codec": "h264",
      "src_fps": 24.0,
      "src_v_kbps": 1600,
      "src_a_codec": "aac",
      "src_a_ch": 2,
      "src_a_kbps": 128,
      "preset": "ROOM_MIXED",
      "est_mb": 260.0,
      "est_saved_mb": 940.5,
      "est_saved_pct": 78.3,
      "est_encode_min": 25.0,
      "has_whiteboard": false,
      "has_small_text": true,
      "motion": "low",
      "reason_fa": "Mixed room camera and screen-share.",
      "audio_note": "Clear speech."
    }
  ]
}
```

---

## Usage

### Desktop GUI

Run directly or double-click `Start Video Compressor.bat` on Windows:

```bash
python main_gui.py
```

Controls available across three tabs:
- **Video tab:** Start / Resume, Instant Pause (Suspend), Stop After Current File, Cancel Current File; queue scope (`PHASE2`, `ALL_PENDING`, `GROUP`, `SELECTED`); ordering (`FAST_FIRST`, `SAVINGS_FIRST`, `INDEX`); backup retention (`_backup_originals/`); low CPU priority & prevent sleep; per-row preset dropdown, filters, context menu, live log panel, CSV export, and safe temp cleanup button.
- **Audio tab:** Folder picker with Windows `.lnk` shortcut toggle, `ffprobe` scan with auto-skip `<= 72 kbps`, parallel `MP3 64k mono 44.1 kHz` batching (`1–8` workers), instant pause/resume, graceful stop, backup toggle, and CSV export.
- **Video Planner tab:** Root folder picker with Windows `.lnk` shortcut toggle, parallel workers (`1–4`), stop button, real `3×5s` `libx265 CRF 28` probing, 6-frame contact sheet (`thumbs/vXXX.jpg`), 15s preview reel (`clips/vXXX_reel.mp4`), pure-Python pixel-metric draft (`PENDING_REVIEW`, no folder hardcoding), automatic `< 20%` savings `COPY_VIDEO` downgrade, `video_plan.{json,csv,html}` export, auto-reload into the Video tab, shortcut to the AI-agent planner guide, and dry-run-confirmed temp cleanup (`_backup_originals/` and original media are never touched).

### MCP Server

Start standalone over `stdio`:

```bash
python mcp_server.py
```

Example MCP client configuration:

```json
{
  "mcpServers": {
    "media-archive-compressor": {
      "command": "python",
      "args": ["/path/to/media-archive-compressor/mcp_server.py"],
      "env": {
        "VAC_PLAN_DIR": "/path/to/plan-dir",
        "VAC_STAGING_DIR": "/path/to/staging-dir",
        "VAC_FFMPEG": "ffmpeg",
        "VAC_FFPROBE": "ffprobe"
      }
    }
  }
}
```

#### Available MCP Tools (23)

**Video (12):**

| Tool | Purpose |
| --- | --- |
| `get_status()` | Live queue state, active job progress, counts, savings, and free drive space |
| `list_videos(group, preset, status, has_whiteboard, limit, offset)` | Filter and browse videos in the plan |
| `get_video(idx)` | Full specs, review notes, status, and exact planned `ffmpeg` command |
| `get_summary()` | Aggregated before/after sizes, savings, and remaining hours by preset and group |
| `set_video_preset(idx, preset)` | Persist a preset override (`COPY_VIDEO`, `WHITEBOARD_FAINT`, `TALKING_HEAD`, `ROOM_MIXED`, `SCREEN_SHARE`, `SKIP`) |
| `retry_video(idx)` | Reset a `HOLD`, `FAILED`, or `SKIPPED` video back to `PENDING` |
| `start_queue(scope, order, group, indices, keep_backup, low_priority, prevent_sleep, cooldown_work_min, cooldown_rest_min)` | Start background 6-gate compression queue (optional periodic thermal cooldown; headless multi-audio defaults to Track 1) |
| `toggle_pause()` | Instantly suspend or resume the active `ffmpeg` process |
| `stop_after_current()` | Stop gracefully after the current file finishes and verifies |
| `cancel_current()` | Cancel active encode, remove temp files, keep original intact |
| `get_logs(limit)` | Fetch recent timestamped session logs |
| `export_report()` | Write and return path to `progress_report.csv` |

**Standalone Audio — `MP3 64k Mono 44.1 kHz` (7):**

| Tool | Purpose |
| --- | --- |
| `scan_audio(root_dir, follow_shortcuts)` | Recursively scan standalone audio-only files (optionally following Windows `.lnk`); auto-skips `<= 72 kbps` and video streams |
| `get_audio_status()` | Return audio queue state, counts, savings, and last run summary |
| `list_audio_files(status, limit, offset)` | Browse scanned audio files with codec, channels, bitrate, status, and savings |
| `start_audio_batch(workers, keep_backup, low_priority, prevent_sleep)` | Start parallel `MP3 64k mono 44.1 kHz` compression (metadata preserved, no filters, decode + duration + SHA-256 verified) |
| `toggle_audio_pause()` | Instantly suspend or resume all active audio `ffmpeg` workers |
| `stop_audio_batch()` | Gracefully stop launching new audio files (in-flight files finish and verify safely) |
| `export_audio_report()` | Write and return path to `audio_report.csv` |

**Video Planner & Safe Cleanup (4):**

| Tool | Purpose |
| --- | --- |
| `plan_videos(root_dir, follow_shortcuts, workers)` | Start background Phase 1 scan (`.lnk` aware, `3×5s` `libx265 CRF 28` sample, 6-frame sheet, 15s reel, pixel metrics, `video_plan.{json,csv,html}`) |
| `get_plan_status()` | Return live Phase 1 planner progress (`running`, `done`, `total`, `current_file`), last summary, and last error |
| `stop_plan_scan()` | Signal an active planner scan to stop cleanly without overwriting existing plan files |
| `cleanup_temp_files(scan_roots, dry_run)` | Find/remove stale staging `*.tmp` files, dead `run.lock`, empty `thumb_*` dirs, and `_test_comparison` / `_profile_samples` folders (never `_backup_originals/` or originals) |

---

## Testing

```bash
python -m unittest discover -s tests -v
```

Tests run inside an isolated temporary directory and never modify real media files.

---

## خلاصه فارسی

این ابزار برای فشرده‌سازی ایمن و قابل توقف/ادامه آرشیوهای ویدئویی آموزشی ساخته شده است؛ رزولوشن کامل اصلی حفظ می‌شود، برای وایت‌بورد کم‌رنگ و گفت‌وگوی نزدیک حداقل `15fps` و برای اشتراک صفحه و دوربین اتاق `10fps` اعمال می‌شود و صدای ویدئوها به `AAC 96k` مونو (یا `copy` در صورت کم‌حجم بودن) تبدیل می‌گردد. هر فایل پیش از جایگزینی **۶ مرحله کنترل سلامت** (فضای دیسک، انکود موقت، کاهش واقعی حجم، تطابق استریم و مدت‌زمان، دیکود کامل و تأیید **SHA-256**) را طی می‌کند.

- اجرای رابط گرافیکی: `python main_gui.py` یا `Start Video Compressor.bat` (۳ تب: فشرده‌سازی ویدئوها، فشرده‌سازی صوتی `MP3 64k Mono` با رد خودکار `≤ 72 kbps`، و اسکن و پلن‌ساز ویدئو با پشتیبانی از شورتکات‌های `.lnk`، تست واقعی `3×5s`، تصویر ۶ فریمی، کلیپ ۱۵ ثانیه‌ای، تولید `video_plan.{json,csv,html}` و پاک‌سازی ایمن فایل‌های موقت)
- **ویدئوهای چند‌ترک صوتی (`> 1` ترک):** در GUI پنجره انتخاب ترک با دکمه پخش نمونه ۲۰ ثانیه‌ای و امکان حذف ترک (با حفظ حداقل ۱ ترک) باز می‌شود؛ تنظیم پیش‌فرض **پردازش ترک ۱ و حذف سایر ترک‌ها** است و اگر تا **۳۰ ثانیه** تصمیمی ثبت نشود (یا در اجرای بدون GUI از طریق MCP)، همین پیش‌فرض به‌صورت خودکار اعمال و صف ادامه می‌یابد.
- اجرای سرور MCP (با ۲۳ ابزار کامل: ۱۲ ابزار ویدئو + ۷ ابزار صوتی + ۴ ابزار پلن‌ساز و پاک‌سازی): `python mcp_server.py`
- پیکربندی مسیرها از طریق متغیرهای محیطی (`VAC_PLAN_DIR` و…) یا فایل محلی `config.local.json` انجام می‌شود تا هیچ مسیر یا دیتای شخصی وارد مخزن نشود (پوشه `data/` و فایل‌های وضعیت/گزارش صوتی و ویدئویی نیز در `.gitignore` قرار دارند).
- **اجرای پایدار و محافظت حرارتی بدون حضور کاربر:** تلاش مجدد خودکار (retry) در برابر قفل‌های لحظه‌ای ویندوز، جلوگیری از متوقف‌شدن کل صف روی خطای یک فایل، جلوگیری مقاوم‌سازی‌شده از Sleep (`ES_AWAYMODE_REQUIRED`)، ایزوله‌سازی امن `state` بین ترد رابط کاربری و ترد پردازش، و **استراحت دوره‌ای و خنک‌سازی** قابل تنظیم (پیش‌فرض: هر **۴۵ دقیقه** کار سنگین، **۵ دقیقه** استراحت معلق با `0%` CPU — قابل تنظیم با داده‌های HWiNFO64).

## Documentation

- [Documentation Index](docs/index.md) — map of all project documentation
- [Product](docs/product.md) — purpose, scope, capabilities, rules, and limitations
- [Architecture](docs/architecture.md) — component boundaries, 6-gate pipeline, state persistence, and failure recovery
- [Planner AI-Agent Guide](docs/planner-agent-guide.md) — Phase 1 workflow, decision rubric, review JSON schema, and subagent prompt template for AI agents

## 4-Repo Media Suite Interoperability

Designed to run cleanly alongside its sibling MCP-enabled repositories:
1. **`meeting-silence-tool`** cuts long no-speech gaps first (`planner.discover_media_files` automatically ignores `<stem> - old.<ext>` / `- old2` backups).
2. **`compression-calculator`** estimates post-cut sizes with `P10–P90` bands and self-calibrates from completed `video_plan.json` + `state.json` and `audio_report.csv` rows (anonymized SHA-1 IDs).
3. **`media-archive-compressor`** (this repo) plans and runs 6-gate video and parallel `MP3 64k mono` audio compression.
4. **`thermal-guard`** monitors CPU/GPU/SSD/battery health (`check_thermal_ok` pre-flight gate) and guards `ffmpeg.exe` across both `meeting-silence-tool` and `media-archive-compressor`. Both apps automatically coordinate periodic cooldowns through a shared local `cooldown_state.json` (override with `MEDIA_SUITE_COOLDOWN_FILE`) so you can run both with cooldown enabled without resting twice.

## License

[MIT](LICENSE)
