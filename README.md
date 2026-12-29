# Media Archive Compressor

A safe, resumable desktop GUI and MCP server for compressing large lecture/workshop video archives while keeping **small or faint text (whiteboards and screen-shares) readable** and **speaker audio clear**.

- **Desktop GUI (`main_gui.py`):** Native RTL Persian PyQt5 dashboard with live progress, instant OS-level pause/resume, graceful stop, per-video preset overrides, and drive free-space monitoring.
- **MCP Server (`mcp_server.py`):** Clean 12-tool `FastMCP` (`stdio`) server for inspecting plans, adjusting presets, starting/pausing/stopping queues, checking live progress/logs, and exporting CSV reports from any MCP client.
- **6-Gate Safety Engine (`engine.py`):** Encodes to staging first and never overwrites or deletes an original until every check passes (disk space → encode → smaller size → stream/resolution/duration match → full decode with zero errors → SHA-256 copy check + atomic swap).

---

## Encoding Profiles

All re-encoding profiles preserve the **full native resolution** and use `libx265` with `aq-mode=2:no-sao=1` to protect fine edges and faint marker strokes. Audio defaults to **AAC 96 kbps mono** (and copies mono `<= 98 kbps` or Opus/Vorbis `<= 98 kbps` untouched).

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
5. **Full decode verification** (`ffmpeg -v error -f null -` must exit `0` with no errors).
6. **SHA-256 verified atomic replacement** onto the target drive (or moves the original into `_backup_originals/` when backup mode is enabled).

Additional safeguards:
- **Instant Pause/Resume** suspends/resumes the OS process via `psutil` (`0%` CPU while paused, zero lost frames).
- **Single-instance lock (`run.lock`)** prevents the GUI and MCP server from encoding concurrently.
- **Persistent state (`state.json`)** auto-resets any interrupted `ENCODING` / `VERIFYING` / `REPLACING` entry back to `PENDING` on restart.
- **Windows sleep prevention** (`SetThreadExecutionState`) while a queue is actively running (optional toggle).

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

Controls available:
- **Start / Resume**, **Instant Pause (Suspend)**, **Stop After Current File**, **Cancel Current File**
- Queue scope: `PHASE2` (`COPY_VIDEO` only), `ALL_PENDING`, filtered `GROUP`, or `SELECTED` table rows
- Ordering: `FAST_FIRST`, `SAVINGS_FIRST`, or `INDEX`
- Original handling: replace after full verification + SHA-256, or keep originals in `_backup_originals/`
- Low CPU priority mode & prevent system sleep
- Per-row preset dropdown, status/folder/preset filters, context menu (preview clip, thumbnail, open folder, retry, skip), live log panel, and CSV export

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

#### Available MCP Tools (12)

| Tool | Purpose |
| --- | --- |
| `get_status()` | Live queue state, active job progress, counts, savings, and free drive space |
| `list_videos(group, preset, status, has_whiteboard, limit, offset)` | Filter and browse videos in the plan |
| `get_video(idx)` | Full specs, review notes, status, and exact planned `ffmpeg` command |
| `get_summary()` | Aggregated before/after sizes, savings, and remaining hours by preset and group |
| `set_video_preset(idx, preset)` | Persist a preset override (`COPY_VIDEO`, `WHITEBOARD_FAINT`, `TALKING_HEAD`, `ROOM_MIXED`, `SCREEN_SHARE`, `SKIP`) |
| `retry_video(idx)` | Reset a `HOLD`, `FAILED`, or `SKIPPED` video back to `PENDING` |
| `start_queue(scope, order, group, indices, keep_backup, low_priority, prevent_sleep)` | Start background 6-gate compression queue |
| `toggle_pause()` | Instantly suspend or resume the active `ffmpeg` process |
| `stop_after_current()` | Stop gracefully after the current file finishes and verifies |
| `cancel_current()` | Cancel active encode, remove temp files, keep original intact |
| `get_logs(limit)` | Fetch recent timestamped session logs |
| `export_report()` | Write and return path to `progress_report.csv` |

---

## Testing

```bash
python -m unittest discover -s tests -v
```

Tests run inside an isolated temporary directory and never modify real media files.

---

## خلاصه فارسی

این ابزار برای فشرده‌سازی ایمن و قابل توقف/ادامه آرشیوهای ویدئویی آموزشی ساخته شده است؛ رزولوشن کامل اصلی حفظ می‌شود، برای وایت‌بورد کم‌رنگ و گفت‌وگوی نزدیک حداقل `15fps` و برای اشتراک صفحه و دوربین اتاق `10fps` اعمال می‌شود و صدای ویدئوها به `AAC 96k` مونو (یا `copy` در صورت کم‌حجم بودن) تبدیل می‌گردد. هر فایل پیش از جایگزینی **۶ مرحله کنترل سلامت** (فضای دیسک، انکود موقت، کاهش واقعی حجم، تطابق استریم و مدت‌زمان، دیکود کامل و تأیید **SHA-256**) را طی می‌کند.

- اجرای رابط گرافیکی: `python main_gui.py` یا `Start Video Compressor.bat`
- اجرای سرور MCP (با ۱۲ ابزار کامل): `python mcp_server.py`
- پیکربندی مسیرها از طریق متغیرهای محیطی (`VAC_PLAN_DIR` و…) یا فایل محلی `config.local.json` انجام می‌شود تا هیچ مسیر یا دیتای شخصی وارد مخزن نشود.

## Documentation

- [Documentation Index](docs/index.md) — map of all project documentation
- [Product](docs/product.md) — purpose, scope, capabilities, rules, and limitations
- [Architecture](docs/architecture.md) — component boundaries, 6-gate pipeline, state persistence, and failure recovery

## License

[MIT](LICENSE)
