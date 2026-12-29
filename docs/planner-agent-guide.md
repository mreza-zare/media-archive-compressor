# Video Planner — AI Agent Guide & Pattern

Status: current. Audience: AI agents, orchestrators, and operators running Phase 1 planning for a lecture/workshop video archive. For overview and setup see [README](../README.md); for product rules see [product.md](product.md); for module boundaries see [architecture.md](architecture.md); for all docs see [index.md](index.md).

## Purpose

Phase 1 video planning is **agent-driven, script-assisted**:

- The deterministic helper ([`planner.py`](../planner.py) / MCP `plan_videos` / GUI Tab 3) **only prepares evidence** — discovering unique videos (`.lnk`-aware), extracting contact sheets and 15s preview reels, running real `3×5s` `libx265 CRF 28` probes, computing basic pixel metrics, and writing an initial `PENDING_REVIEW` draft.
- The **AI agent** performs the **actual per-video judgment** — opening **both** the 6-frame contact sheet and the 15s audio+video reel for every video individually, deciding the right encoding profile, describing visual/audio content, and ensuring no faint text or important motion is damaged.

> **Core rule:** Never classify videos by folder name, course title, or filename alone. Two videos in the same folder can have completely different layouts, lighting, text sharpness, or audio quality.

---

## Division of responsibility

| Step | Owner | Output |
| --- | --- | --- |
| Discover unique files (recursive + `.lnk`), exclude `_backup_originals` / `_test_comparison` / `_profile_samples` | Script (`planner.py`) | Unique video list |
| Probe metadata, `3×5s` `libx265 CRF 28` bitrate & speed, `flat`/`white`/`edge` ratios | Script (`planner.py`) | Draft `video_plan.json` (`PENDING_REVIEW`) |
| Create `1440×540` 6-frame contact sheet & 15s (`3×5s`) preview reel with audio | Script (`planner.py`) | `thumbs/vXXX.jpg`, `clips/vXXX_reel.mp4` |
| Inspect **every** video visually + listen to audio reel; assign preset & write review notes | **AI Agent** | `reviews/batch_XX.json` |
| Merge decisions, recompute `est_mb` & `COPY_VIDEO` downgrade (`< 20%` savings), regenerate CSV/HTML | Script / Agent | Final `video_plan.{json,csv,html}` |
| Spot-check borderline cases and approve Phase 2/3 compression | Human operator | Go-ahead in GUI / MCP |

---

## Directory structure

Inside `PLAN_DIR` (all runtime artifacts stay gitignored outside the repo):

```text
<PLAN_DIR>/
├── video_plan_auto_raw.json   # optional backup of initial PENDING_REVIEW draft
├── video_plan.json            # active manifest read by GUI and MCP server
├── video_plan.csv             # spreadsheet summary
├── video_plan.html            # interactive RTL gallery (filters, sheets, clips)
├── thumbs/
│   └── v001.jpg               # 3x2 contact sheet (10%, 25%, 40%, 55%, 70%, 85%)
├── clips/
│   └── v001_reel.mp4          # 15s preview reel (3x5s at 20%, 50%, 80%, with audio)
└── reviews/
    ├── batch_01.json          # AI agent review batch (10–15 videos each)
    └── batch_02.json
```

---

## Five-step agent workflow

```mermaid
flowchart LR
    S1["1. Prepare artifacts (plan_videos / planner.py)"] --> S2["2. Split into batches (10-15 videos)"]
    S2 --> S3["3. Inspect each video (thumb + 15s clip w/ audio)"]
    S3 --> S4["4. Write reviews/batch_XX.json"]
    S4 --> S5["5. Merge, re-check COPY_VIDEO, rebuild JSON/CSV/HTML"]
```

### Step 1 — Prepare raw artifacts (read-only on originals)

Run one of:
- **MCP:** `plan_videos(root_dir="<archive>", follow_shortcuts=true, workers=2)` and poll `get_plan_status()` until `running == false`.
- **GUI:** Tab 3 (`اسکن و پلن‌ساز ویدئو`) → choose folder → start.
- **Python:** call `planner.analyze_video_library(Path("<archive>"), follow_shortcuts=True, workers=2)`.

Before starting Step 2, save a backup copy of the untouched draft as `video_plan_auto_raw.json`.

### Step 2 — Partition into review batches

- Group videos into batches of **10–15 items** (never skip any item).
- If your agent runtime supports parallel read-only subagents, assign one batch per subagent so each reviewer maintains focus and does not confuse videos.
- Include only objective technical metadata in each batch prompt (`idx`, `name`, `res`, `src_v_codec`, `src_fps`, `src_v_kbps`, `src_a_codec`, `src_a_ch`, `src_a_kbps`, `sample_3x5_kbps_crf28`, `thumb`, `clip`) — omit folder-based hints that could bias classification.

### Step 3 — Per-video inspection protocol

For **every** video in the batch:
1. Open `thumbs/vXXX.jpg` to examine layout stability, presence of physical whiteboards, small/faint text, slides, or wide rooms across `10%–85%` of the video.
2. Open `clips/vXXX_reel.mp4` (**with audio**) to check:
   - actual motion level (static slides vs. presenter walking/gesturing vs. handheld camera),
   - text readability and faint marker strokes across cuts,
   - whether speaker voice is clear, quiet, noisy, echoing, or silent.
3. Never mark a video reviewed from the thumbnail alone, and never reuse another video's description.

### Step 4 — Decision rubric & hard technical overrides

Pick **one** profile per video:

| Profile | Encode Settings | When to choose |
| --- | --- | --- |
| `WHITEBOARD_FAINT` | `libx265`, `15 fps`, `CRF 26`, `aq-mode=2:no-sao=1` | Physical whiteboard, flipchart, faint/thin marker handwriting, distant board, or **any uncertainty about fine text legibility** |
| `TALKING_HEAD` | `libx265`, `15 fps`, `CRF 27`, `aq-mode=2:no-sao=1` | Close-up speaker, interview, or presenter where smooth facial/hand motion matters and no faint board text appears |
| `ROOM_MIXED` | `libx265`, `10 fps`, `CRF 28`, `aq-mode=2:no-sao=1` | Wide room camera, group workshop, or mixed room camera + digital screen-share with clear high-contrast content |
| `SCREEN_SHARE` | `libx265`, `10 fps`, `CRF 28`, `aq-mode=2:no-sao=1` | Pure digital screen-share, slides, docs, spreadsheet, browser, or crisp IDE capture |
| `COPY_VIDEO` | `-c:v copy` (video untouched) | Hard safety rule triggers (see below) |
| `SKIP` | Completely untouched | Both video (`COPY_VIDEO`) and audio yield negligible savings (`< 5%` total) |

**Hard technical safety overrides (always win over visual profile):**
1. **Low-bitrate source:** `src_v_kbps <= 320` → force `COPY_VIDEO`.
2. **Already compact HEVC:** `src_v_codec == "hevc"` and `src_v_kbps <= 650` → force `COPY_VIDEO`.
3. **Post-profile `< 20%` video savings:** compute estimated video bitrate for the chosen profile using `sample_3x5_kbps_crf28` multiplied by:
   - `WHITEBOARD_FAINT`: `1.28` × `sqrt(target_fps / test_fps)` (when `target_fps > test_fps`)
   - `TALKING_HEAD`: `1.13` × `sqrt(target_fps / test_fps)` (when `target_fps > test_fps`)
   - `ROOM_MIXED` / `SCREEN_SHARE`: `1.00`
   If `est_v_kbps >= src_v_kbps * 0.80` → downgrade to `COPY_VIDEO`.
4. **Audio action rule:**
   - `src_a_ch == 0` → `NONE`
   - `(src_a_ch == 1 and src_a_kbps <= 98)` or `(src_a_codec in ("opus", "vorbis") and src_a_kbps <= 98)` → `COPY`
   - otherwise → `AAC_96K_MONO`
5. **No upsampling & native resolution:** `target_fps = min(profile_fps, src_fps)`; never resize width/height.
6. **Skip rule:** if `preset == "COPY_VIDEO"` and (`audio_action in ("COPY", "NONE")` or total savings `< 5%`) → mark `SKIP`.

### Step 5 — Merge, validate, and rebuild outputs

1. Validate every `reviews/batch_*.json` covers every `idx` exactly once with a valid enum preset.
2. Apply each decision onto `video_plan_auto_raw.json`, re-run the **Hard technical safety overrides** above (especially the `< 20%` video savings `COPY_VIDEO` downgrade and `SKIP` rule), and recalculate `target_fps`, `target_crf`, `audio_action`, `est_mb`, `est_saved_mb`, `est_saved_pct`, and `est_encode_min`.
3. Write `video_plan.json`, `video_plan.csv`, and `video_plan.html` atomically (using `.tmp` + `os.replace`).
4. Confirm:
   - zero entries still carry `PENDING_REVIEW` in `reason_fa`,
   - every `thumb` and `clip` path exists,
   - originals on disk were not modified.
5. Note: if a review only updates presets on an existing `video_plan.json` for Phase 2/3 execution, MCP clients can also apply individual overrides via `set_video_preset(idx, preset)` (which writes to `state.json` without touching `video_plan.json`).

---

## Batch review JSON schema (template)

Save each batch as `<PLAN_DIR>/reviews/batch_XX.json`:

```json
[
  {
    "idx": 1,
    "preset": "WHITEBOARD_FAINT",
    "motion": "low",
    "has_whiteboard": true,
    "has_small_text": true,
    "visual_desc": "Static wide camera focused on a whiteboard with thin handwritten diagrams.",
    "audio_note": "Clear single speaker, mild room echo.",
    "reason_fa": "تخته سفید با دست‌خط ریز و کم‌رنگ؛ برای خوانایی کامل روی 15fps و CRF 26 قرار گرفت."
  }
]
```

Field rules:
- `idx` (`int`): exact video index from `video_plan.json`.
- `preset` (`enum`): `WHITEBOARD_FAINT` | `TALKING_HEAD` | `ROOM_MIXED` | `SCREEN_SHARE` | `COPY_VIDEO` | `SKIP`.
- `motion` (`enum`): `low` | `medium` | `high`.
- `has_whiteboard` (`bool`): `true` if any physical whiteboard/flipchart/chalkboard appears.
- `has_small_text` (`bool`): `true` if small handwritten text, dense slides, docs, or spreadsheets appear.
- `visual_desc` (`str`): concise factual description of what is actually visible across frames and reel.
- `audio_note` (`str`): factual note on voice clarity, noise, echo, or silence (from the 15s reel).
- `reason_fa` (`str`): short operator-facing rationale shown in `video_plan.html` and GUI tooltips.

---

## Reusable reviewer subagent prompt template

Copy and fill placeholders (`{{...}}`):

```text
You are reviewing video batch {{BATCH_ID}} for Phase 1 compression planning.
Do NOT modify any source media files. Read every video individually — never
assume a preset from folder names or sibling videos.

For EVERY item below:
1. Open the 6-frame contact sheet (`thumb`).
2. Open the 15s preview reel (`clip`) with audio enabled.
3. Choose exactly one preset using the rubric:
   - WHITEBOARD_FAINT (15fps, CRF 26): physical whiteboard, faint/small marker text, or any doubt about legibility.
   - TALKING_HEAD (15fps, CRF 27): close-up speaker/interview, no faint whiteboard text.
   - ROOM_MIXED (10fps, CRF 28): wide room camera or room + digital screen-share.
   - SCREEN_SHARE (10fps, CRF 28): pure digital screen-share, slides, docs, or browser.
   - COPY_VIDEO: only if src_v_kbps <= 320, (hevc and <= 650), or estimated sample bitrate >= 80% of src_v_kbps.
   - SKIP: COPY_VIDEO with negligible audio savings (< 5%).

Plan dir: {{PLAN_DIR}}
Output file: {{OUT_JSON}}

Videos to review:
{{VIDEOS_TABLE}}

Write a JSON array to {{OUT_JSON}} matching:
[{"idx": int, "preset": str, "motion": "low|medium|high", "has_whiteboard": bool, "has_small_text": bool, "visual_desc": str, "audio_note": str, "reason_fa": str}]

Verify every idx in the list appears exactly once, then report completion count and any low-clarity/problematic audio items.
```

---

## Quality checklist & anti-patterns

**Before approving Phase 2/3:**
- [ ] Every video has been individually checked via both contact sheet and 15s reel (not just pixel heuristics).
- [ ] Zero `PENDING_REVIEW` strings remain in `reason_fa`.
- [ ] Every `idx` is present once in the merged `video_plan.json` (no missing or duplicate rows).
- [ ] Low-bitrate and `< 20%` savings videos were downgraded to `COPY_VIDEO` (or `SKIP`).
- [ ] Uncertain faint-text videos defaulted safely to `WHITEBOARD_FAINT` (`15 fps`, `CRF 26`).
- [ ] Original media files were never altered during Phase 1.

**Avoid:**
- Hardcoding folder-name presets (e.g., "all videos in folder X are `SCREEN_SHARE`").
- Skipping the 15s audio+video reel and relying solely on `flat_ratio`/`white_ratio`.
- Downscaling resolution or lowering `WHITEBOARD_FAINT`/`TALKING_HEAD` below `15 fps`.
- Leaving partial/unreviewed drafts directly as the approved production plan without marking them `PENDING_REVIEW`.
