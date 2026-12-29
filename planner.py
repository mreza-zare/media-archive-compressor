"""Phase 1 media discovery (.lnk aware), 3x5s x265 probing, contact sheets, reels, and plan generation."""

import csv
import html
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

import config
from engine import CREATE_NO_WINDOW, _acquire_lock, _release_lock, set_prevent_sleep

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v"}
EXCLUDED_DIRS = {"_backup_originals", "_test_comparison", "_profile_samples"}
# Ignore untouched backups created by meeting-silence-tool ('<stem> - old.<ext>', ' - old2', ...)
_OLD_BACKUP_RE = re.compile(r" - old(?:[2-9]|[1-9]\d+)?$", re.IGNORECASE)

PROFILE_EST = {
    "WHITEBOARD_FAINT": {"fps": 15.0, "crf": 26, "crf_mult": 1.28, "spd_mult": 0.85},
    "TALKING_HEAD": {"fps": 15.0, "crf": 27, "crf_mult": 1.13, "spd_mult": 0.90},
    "ROOM_MIXED": {"fps": 10.0, "crf": 28, "crf_mult": 1.00, "spd_mult": 1.00},
    "SCREEN_SHARE": {"fps": 10.0, "crf": 28, "crf_mult": 1.00, "spd_mult": 1.00},
}


def resolve_windows_shortcuts(lnk_paths: List[Path]) -> Dict[str, str]:
    """Resolve multiple Windows .lnk files in a single PowerShell call (no pywin32 needed)."""
    if sys.platform != "win32" or not lnk_paths:
        return {}
    # Pass paths via stdin JSON so special characters/Unicode are safe
    ps_script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "[Console]::InputEncoding=[System.Text.Encoding]::UTF8;"
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
        "$in = [Console]::In.ReadToEnd() | ConvertFrom-Json;"
        "$sh = New-Object -ComObject WScript.Shell;"
        "$out = @{};"
        "foreach ($p in @($in)) { try { $t = $sh.CreateShortcut($p).TargetPath; if ($t) { $out[$p] = $t } } catch {} };"
        "$out | ConvertTo-Json -Compress"
    )
    payload = json.dumps([str(p) for p in lnk_paths], ensure_ascii=False)
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
            timeout=30,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return {}
        data = json.loads(res.stdout.strip())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def discover_media_files(
    root_dir: Path,
    exts: Set[str],
    follow_shortcuts: bool = True,
    max_shortcut_depth: int = 2,
) -> List[dict]:
    """Recursively collect unique media files, optionally following Windows .lnk shortcuts.

    Returns list of dicts: {"path": Path, "group": str, "drive": str, "via_shortcut": bool}.
    """
    root = Path(root_dir).resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"Directory not found: {root}")

    seen_files: Set[str] = set()
    seen_dirs: Set[str] = set()
    results: List[dict] = []

    def scan_dir(scan_root: Path, base_group: Optional[str], via_shortcut: bool, depth: int) -> None:
        rkey = str(scan_root.resolve()).lower()
        if rkey in seen_dirs:
            return
        seen_dirs.add(rkey)

        lnk_candidates: List[Path] = []
        for p in sorted(scan_root.rglob("*")):
            try:
                rel_parts = p.relative_to(scan_root).parts
            except ValueError:
                continue
            if any(part in EXCLUDED_DIRS for part in rel_parts):
                continue
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext == ".lnk" and follow_shortcuts and depth < max_shortcut_depth:
                lnk_candidates.append(p)
                continue
            if ext not in exts:
                continue
            if _OLD_BACKUP_RE.search(p.stem):
                continue
            fkey = str(p.resolve()).lower()
            if fkey in seen_files:
                continue
            seen_files.add(fkey)
            if base_group is not None:
                group = base_group
            else:
                group = rel_parts[0] if len(rel_parts) > 1 else "(root)"
            results.append({
                "path": p,
                "group": group,
                "drive": p.drive,
                "via_shortcut": via_shortcut,
            })

        if lnk_candidates:
            resolved_map = resolve_windows_shortcuts(lnk_candidates)
            for lnk in lnk_candidates:
                target_str = resolved_map.get(str(lnk), "")
                if not target_str:
                    continue
                target = Path(target_str)
                if not target.exists():
                    continue
                rel_parts = lnk.relative_to(scan_root).parts
                parent_group = base_group or (rel_parts[0] if len(rel_parts) > 1 else "(root)")
                sc_label = lnk.stem
                if sc_label.endswith(" - Shortcut"):
                    sc_label = sc_label[: -len(" - Shortcut")]
                group_name = f"{parent_group} [Shortcut: {sc_label}]"
                if target.is_dir():
                    scan_dir(target, group_name, True, depth + 1)
                elif target.is_file() and target.suffix.lower() in exts:
                    fkey = str(target.resolve()).lower()
                    if fkey not in seen_files:
                        seen_files.add(fkey)
                        results.append({
                            "path": target,
                            "group": group_name,
                            "drive": target.drive,
                            "via_shortcut": True,
                        })

    scan_dir(root, None, False, 0)
    return results


def _run_ff(cmd: List[str], timeout: int = 90) -> subprocess.CompletedProcess:
    kwargs = {"creationflags": CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **kwargs)


def probe_video_full(path: Path) -> Optional[dict]:
    res = _run_ff([
        config.FFPROBE, "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ], timeout=30)
    if res.returncode != 0:
        return None
    try:
        data = json.loads(res.stdout)
    except Exception:
        return None

    streams = data.get("streams", [])
    v = next(
        (s for s in streams
         if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0),
        None,
    )
    if not v:
        return None
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})
    dur = float(fmt.get("duration") or 0.0)
    size_bytes = path.stat().st_size if path.exists() else 0
    total_kbps = float(fmt.get("bit_rate") or 0) / 1000.0
    if total_kbps <= 0 and dur > 0:
        total_kbps = (size_bytes * 8.0) / dur / 1000.0

    rf = v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1"
    fps = _parse_fps(rf)
    if fps <= 0 or fps > 120:
        fps = _parse_fps(v.get("r_frame_rate") or "24/1") or 24.0

    a_kbps = (float(a["bit_rate"]) / 1000.0) if (a and a.get("bit_rate")) else (128.0 if a else 0.0)
    v_kbps = (float(v["bit_rate"]) / 1000.0) if v.get("bit_rate") else max(0.0, total_kbps - a_kbps)

    return {
        "size_mb": size_bytes / 1048576.0,
        "duration_s": dur,
        "v_codec": str(v.get("codec_name") or "").lower(),
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "fps": fps,
        "v_kbps": v_kbps,
        "a_codec": str(a.get("codec_name") or "").lower() if a else "",
        "a_ch": int(a.get("channels") or 0) if a else 0,
        "a_sr": int(a.get("sample_rate") or 0) if a else 0,
        "a_kbps": a_kbps,
    }


def _parse_fps(rate_str: str) -> float:
    if "/" not in rate_str:
        try:
            return float(rate_str)
        except Exception:
            return 0.0
    num, den = rate_str.split("/", 1)
    try:
        n, d = float(num), float(den)
        return n / d if d else 0.0
    except Exception:
        return 0.0


def compute_frame_metrics(path: Path, ts: float) -> Optional[Tuple[float, float, float]]:
    """Return (flat_ratio, edge_ratio, white_ratio) on a 160x90 RGB frame using pure Python."""
    w, h = 160, 90
    expected = w * h * 3
    kwargs = {"creationflags": CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    res = subprocess.run(
        [
            config.FFMPEG, "-hide_banner", "-loglevel", "error",
            "-ss", f"{ts:.2f}", "-i", str(path),
            "-frames:v", "1", "-vf", f"scale={w}:{h}",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        capture_output=True, timeout=20, **kwargs,
    )
    buf = res.stdout
    if res.returncode != 0 or len(buf) < expected:
        return None

    flat_cnt = 0
    edge_cnt = 0
    white_cnt = 0
    pairs = (w - 1) * h
    total_px = w * h
    mv = memoryview(buf)[:expected]

    for y in range(h):
        row = y * w * 3
        for x in range(w):
            i = row + x * 3
            r, g, b = mv[i], mv[i + 1], mv[i + 2]
            mn = r if (r <= g and r <= b) else (g if g <= b else b)
            mx = r if (r >= g and r >= b) else (g if g >= b else b)
            if mn > 155 and (mx - mn) < 30:
                white_cnt += 1
            if x + 1 < w:
                j = i + 3
                dx = (abs(r - mv[j]) + abs(g - mv[j + 1]) + abs(b - mv[j + 2])) / 3.0
                if dx < 2.0:
                    flat_cnt += 1
                elif dx > 40.0:
                    edge_cnt += 1

    return (flat_cnt / pairs, edge_cnt / pairs, white_cnt / total_px)


def make_contact_sheet(path: Path, dur: float, out_jpg: Path, tmp_dir: Path) -> bool:
    """Create a 3x2 (1440x540) JPEG contact sheet from 10%, 25%, 40%, 55%, 70%, 85%."""
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fracs = [0.10, 0.25, 0.40, 0.55, 0.70, 0.85]
    pngs: List[Path] = []
    try:
        for k, fr in enumerate(fracs):
            ts = max(0.0, min(max(0.0, dur - 0.5), dur * fr))
            f_out = tmp_dir / f"f{k}.png"
            _run_ff([
                config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{ts:.2f}", "-i", str(path),
                "-frames:v", "1",
                "-vf", "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2",
                str(f_out),
            ], timeout=25)
            if f_out.exists() and f_out.stat().st_size > 0:
                pngs.append(f_out)
        if len(pngs) != 6:
            return False
        inputs: List[str] = []
        for p in pngs:
            inputs += ["-i", str(p)]
        fc = "[0:v][1:v][2:v]hstack=3[top];[3:v][4:v][5:v]hstack=3[bot];[top][bot]vstack=2"
        tmp_jpg = out_jpg.with_suffix(".tmp.jpg")
        res = _run_ff([
            config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
            *inputs, "-filter_complex", fc, "-q:v", "4", str(tmp_jpg),
        ], timeout=25)
        if res.returncode == 0 and tmp_jpg.exists() and tmp_jpg.stat().st_size > 0:
            os.replace(tmp_jpg, out_jpg)
            return True
        tmp_jpg.unlink(missing_ok=True)
        return False
    finally:
        for p in pngs:
            p.unlink(missing_ok=True)
        try:
            tmp_dir.rmdir()
        except OSError:
            pass


def make_preview_reel(path: Path, dur: float, has_audio: bool, out_mp4: Path, tmp_mp4: Path) -> bool:
    """Concatenate 3x5s clips (20%, 50%, 80%) with audio into a single preview MP4 reel."""
    if dur < 20.0:
        fracs = [0.20]
        seg = max(1.0, min(15.0, dur - 0.3 if dur > 1.5 else dur))
    else:
        fracs = [0.20, 0.50, 0.80]
        seg = 5.0

    inputs: List[str] = []
    v_parts: List[str] = []
    for k, fr in enumerate(fracs):
        ts = max(0.0, min(max(0.0, dur - seg - 0.3), dur * fr))
        inputs += ["-ss", f"{ts:.2f}", "-t", f"{seg:.2f}", "-i", str(path)]
        v_parts.append(f"[{k}:v]scale='trunc(min(1280,iw)/2)*2':-2,setsar=1,fps=15[v{k}]")

    if has_audio:
        a_parts = [f"[{k}:a]aresample=24000,aformat=channel_layouts=mono[a{k}]" for k in range(len(fracs))]
        pairs = "".join(f"[v{k}][a{k}]" for k in range(len(fracs)))
        fc = ";".join(v_parts + a_parts) + f";{pairs}concat=n={len(fracs)}:v=1:a=1[v][a]"
        maps = ["-map", "[v]", "-map", "[a]", "-c:a", "aac", "-b:a", "64k"]
    else:
        pairs = "".join(f"[v{k}]" for k in range(len(fracs)))
        fc = ";".join(v_parts) + f";{pairs}concat=n={len(fracs)}:v=1:a=0[v]"
        maps = ["-map", "[v]", "-an"]

    tmp_mp4.unlink(missing_ok=True)
    res = _run_ff([
        config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
        *inputs, "-filter_complex", fc, *maps,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp_mp4),
    ], timeout=120)
    if res.returncode == 0 and tmp_mp4.exists() and tmp_mp4.stat().st_size > 0:
        os.replace(tmp_mp4, out_mp4)
        return True
    tmp_mp4.unlink(missing_ok=True)
    return False


def sample_encode_3x5s(path: Path, dur: float, target_fps: float, crf: int, tmp_seg: Path) -> Tuple[Optional[float], Optional[float], List[int]]:
    """Run real libx265 sample encodes on 3x5s segments (20%, 50%, 80%) to measure bitrate & speed."""
    if dur < 20.0:
        fracs = [0.20]
        seg_dur = max(1.0, min(5.0, dur - 0.3 if dur > 1.5 else dur))
    else:
        fracs = [0.20, 0.50, 0.80]
        seg_dur = 5.0

    bitrates: List[float] = []
    speeds: List[float] = []
    keyint = max(20, int(round(target_fps * 20)))

    for fr in fracs:
        ts = max(0.0, min(max(0.0, dur - seg_dur - 0.3), dur * fr))
        t0 = time.time()
        tmp_seg.unlink(missing_ok=True)
        res = _run_ff([
            config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{ts:.2f}", "-t", f"{seg_dur:.2f}", "-i", str(path),
            "-an", "-vf", f"fps={target_fps:g}",
            "-c:v", "libx265", "-preset", "fast", "-crf", str(crf),
            "-x265-params", f"aq-mode=2:no-sao=1:keyint={keyint}:log-level=error:pools=4",
            str(tmp_seg),
        ], timeout=120)
        dt = time.time() - t0
        if res.returncode == 0 and tmp_seg.exists() and tmp_seg.stat().st_size > 0:
            bitrates.append((tmp_seg.stat().st_size * 8.0) / seg_dur / 1000.0)
            speeds.append(seg_dur / max(dt, 0.05))
        tmp_seg.unlink(missing_ok=True)

    if not bitrates:
        return None, None, []
    return sum(bitrates) / len(bitrates), sum(speeds) / len(speeds), [round(x) for x in bitrates]


def _decide_draft_profile(info: dict, flat_avg: float, white_avg: float, s_kbps: Optional[float]) -> Tuple[str, str]:
    """Purely per-video technical safety + pixel-based draft (no folder hardcoding)."""
    v_kbps = info["v_kbps"]
    v_codec = info["v_codec"]
    if v_kbps <= 320:
        return "COPY_VIDEO", f"بیت‌ریت ویدئو پایین است ({v_kbps:.0f}k ≤ 320k) — COPY_VIDEO"
    if v_codec == "hevc" and v_kbps <= 650:
        return "COPY_VIDEO", f"از قبل HEVC کم‌حجم است ({v_kbps:.0f}k ≤ 650k) — COPY_VIDEO"
    if s_kbps is not None and v_kbps > 0 and s_kbps >= v_kbps * 0.80:
        return "COPY_VIDEO", f"نمونه 3×5s ({s_kbps:.0f}k) ≥ ۸۰٪ اصل ({v_kbps:.0f}k) — COPY_VIDEO"

    if flat_avg >= 0.65:
        return "SCREEN_SHARE", f"PENDING_REVIEW — تشخیص اولیه: اسکرین‌شیر (flat={flat_avg:.2f})"
    if white_avg >= 0.30 and flat_avg >= 0.45:
        return "WHITEBOARD_FAINT", f"PENDING_REVIEW — تشخیص اولیه: تخته/صفحه روشن (white={white_avg:.2f}, flat={flat_avg:.2f})"
    return "ROOM_MIXED", f"PENDING_REVIEW — تشخیص اولیه: دوربین/ترکیبی (flat={flat_avg:.2f}, white={white_avg:.2f})"


def _build_html(rows: List[dict], out_html: Path) -> None:
    by_group: Dict[str, List[dict]] = defaultdict(list)
    by_preset: Dict[str, List[dict]] = defaultdict(list)
    for r in rows:
        by_group[r["group"]].append(r)
        by_preset[r["preset"]].append(r)

    tot_orig = sum(r["orig_mb"] for r in rows) / 1024.0
    tot_est = sum(r["est_mb"] for r in rows) / 1024.0
    tot_hrs = sum(r["duration_min"] for r in rows) / 60.0
    tot_enc_h = sum(r["est_encode_min"] for r in rows) / 60.0
    tot_pct = (1.0 - tot_est / tot_orig) * 100.0 if tot_orig else 0.0

    colors = {
        "WHITEBOARD_FAINT": "#d97706",
        "TALKING_HEAD": "#16a34a",
        "ROOM_MIXED": "#7c3aed",
        "SCREEN_SHARE": "#2563eb",
        "COPY_VIDEO": "#0d9488",
        "SKIP": "#6b7280",
    }

    p_rows = []
    for k in ["WHITEBOARD_FAINT", "TALKING_HEAD", "ROOM_MIXED", "SCREEN_SHARE", "COPY_VIDEO", "SKIP"]:
        items = by_preset.get(k, [])
        po = sum(x["orig_mb"] for x in items) / 1024.0
        pe = sum(x["est_mb"] for x in items) / 1024.0
        pp = (1.0 - pe / po) * 100.0 if po else 0.0
        ph = sum(x["est_encode_min"] for x in items) / 60.0
        p_rows.append(
            f"<tr><td><span class='badge' style='background:{colors[k]}'>{k}</span></td><td>{len(items)}</td>"
            f"<td>{po:.2f} GB</td><td>{pe:.2f} GB</td><td><b>-{pp:.1f}%</b> ({po-pe:.2f} GB)</td><td>{ph:.1f} ساعت</td></tr>"
        )

    g_rows = []
    for g in sorted(by_group):
        items = by_group[g]
        go = sum(x["orig_mb"] for x in items) / 1024.0
        ge = sum(x["est_mb"] for x in items) / 1024.0
        gp = (1.0 - ge / go) * 100.0 if go else 0.0
        gh = sum(x["est_encode_min"] for x in items) / 60.0
        pc: Dict[str, int] = defaultdict(int)
        for x in items:
            pc[x["preset"]] += 1
        pstr = " | ".join(f"{k}:{v}" for k, v in sorted(pc.items()))
        g_rows.append(
            f"<tr><td dir='ltr'>{html.escape(g)}</td><td>{len(items)}</td><td>{go:.2f} GB</td><td>{ge:.2f} GB</td>"
            f"<td><b>-{gp:.1f}%</b> ({go-ge:.2f} GB)</td><td>{gh:.1f} ساعت</td><td dir='ltr' style='font-size:11px'>{html.escape(pstr)}</td></tr>"
        )

    cards = []
    for r in rows:
        col = colors.get(r["preset"], "#475569")
        wb = "<span class='tag wb'>تخته/روشن</span>" if r["has_whiteboard"] else ""
        thumb_html = f"<img src='{html.escape(r['thumb'])}' loading='lazy' alt='thumb'>" if r.get("thumb") else ""
        clip_link = f"<a href='{html.escape(r['clip'])}' target='_blank'>▶ پخش کلیپ ۱۵ ثانیه‌ای</a>" if r.get("clip") else ""
        thumb_link = f"<a href='{html.escape(r['thumb'])}' target='_blank'>🖼 تصویر ۶ فریمی</a>" if r.get("thumb") else ""
        sep = " · " if (clip_link and thumb_link) else ""
        cards.append(f"""
        <div class="card" data-preset="{r['preset']}" data-wb="{int(bool(r['has_whiteboard']))}">
          {thumb_html}
          <div class="meta">
            <div class="title" dir="ltr">#{r['idx']:03d} — {html.escape(r['name'])}</div>
            <div class="grp" dir="ltr">{html.escape(r['group'])}</div>
            <div class="badges"><span class="badge" style="background:{col}">{r['preset']}</span>{wb}</div>
            <div class="stats" dir="ltr">
              <b>{r['orig_mb']:.1f} MB</b> ({r['duration_min']} min) → Est <b>{r['est_mb']:.1f} MB</b> (<b>-{r['est_saved_pct']:.1f}%</b>) | ~{r['est_encode_min']:.0f} min<br>
              Src: {r['res']} {r['src_v_codec']} @{r['src_fps']}fps {r['src_v_kbps']}k | A: {r['src_a_codec']} {r['src_a_ch']}ch {r['src_a_kbps']}k<br>
              3×5s@CRF28: {r['sample_3x5_kbps_crf28']}k {html.escape(str(r['sample_3x5_parts']))} ({r['sample_speed_x']}×) | flat={r['flat_ratio']} white={r['white_ratio']} edge={r['edge_ratio']}
            </div>
            <div class="reason">{html.escape(r['reason_fa'])}</div>
            <div class="links">{clip_link}{sep}{thumb_link}</div>
          </div>
        </div>""")

    page = f"""<!doctype html>
<html lang="fa" dir="rtl"><head><meta charset="utf-8"><title>برنامه فشرده‌سازی ویدئوها</title>
<style>
body {{ font-family: Tahoma, "Segoe UI", system-ui, sans-serif; margin: 20px; background: #0f172a; color: #e2e8f0; }}
table {{ border-collapse: collapse; width: 100%; margin-bottom: 22px; font-size: 13px; }}
th, td {{ border: 1px solid #334155; padding: 8px; text-align: right; }}
th {{ background: #1e293b; }}
.kpi {{ display:flex; gap:14px; margin-bottom:20px; flex-wrap:wrap; }}
.kpi div {{ background:#1e293b; padding:12px 18px; border-radius:8px; border:1px solid #334155; }}
.filters {{ margin-bottom: 16px; display:flex; flex-wrap:wrap; gap:6px; align-items:center; }}
.filters button {{ padding: 6px 12px; border:0; border-radius:6px; cursor:pointer; background:#334155; color:#fff; font-family:inherit; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(460px, 1fr)); gap: 14px; }}
.card {{ background:#1e293b; border-radius:8px; overflow:hidden; display:flex; flex-direction:column; border:1px solid #334155; }}
.card img {{ width:100%; height:auto; display:block; background:#000; }}
.meta {{ padding:10px 12px; font-size:12px; line-height:1.55; }}
.title {{ font-weight:700; font-size:12.5px; color:#fff; word-break:break-word; }}
.grp {{ color:#94a3b8; font-size:11px; margin-bottom:5px; }}
.badges {{ display:flex; gap:5px; flex-wrap:wrap; margin-bottom:6px; align-items:center; }}
.badge {{ display:inline-block; padding:2px 8px; border-radius:99px; font-size:11px; font-weight:700; color:#fff; }}
.tag.wb {{ display:inline-block; padding:1px 7px; border-radius:99px; font-size:10.5px; background:#92400e; color:#fef3c7; }}
.stats {{ color:#cbd5e1; font-size:11.5px; margin-bottom:6px; }}
.reason {{ background:#0f172a; padding:6px 8px; border-radius:6px; color:#f1f5f9; margin-bottom:5px; }}
.links a {{ color:#38bdf8; text-decoration:none; font-size:11.5px; font-weight:600; }}
</style></head><body>
<h1>گزارش برنامه فشرده‌سازی ({len(rows)} ویدئو)</h1>
<div class="kpi">
  <div>مدت کل<br><b>{tot_hrs:.1f} ساعت</b></div>
  <div>حجم فعلی<br><b>{tot_orig:.2f} GB</b></div>
  <div>تخمین پس از فشرده‌سازی<br><b>{tot_est:.2f} GB</b></div>
  <div>تخمین صرفه‌جویی<br><b>{tot_orig-tot_est:.2f} GB (-{tot_pct:.1f}%)</b></div>
  <div>زمان تقریبی<br><b>{tot_enc_h:.1f} ساعت</b></div>
</div>
<h2>خلاصه به تفکیک پروفایل</h2>
<table><tr><th>پروفایل</th><th>تعداد</th><th>قبل</th><th>تخمین بعد</th><th>صرفه‌جویی</th><th>زمان تقریبی</th></tr>{''.join(p_rows)}</table>
<h2>خلاصه به تفکیک پوشه</h2>
<table><tr><th>پوشه</th><th>تعداد</th><th>قبل</th><th>تخمین بعد</th><th>صرفه‌جویی</th><th>زمان تقریبی</th><th>پروفایل‌ها</th></tr>{''.join(g_rows)}</table>
<div class="filters">
  <span>فیلتر:</span>
  <button onclick="filt('ALL')">همه ({len(rows)})</button>
  <button onclick="filt('WB')">تخته/روشن</button>
  {''.join(f"<button onclick=\"filt('{k}')\">{k} ({len(by_preset.get(k,[]))})</button>" for k in ['WHITEBOARD_FAINT','TALKING_HEAD','ROOM_MIXED','SCREEN_SHARE','COPY_VIDEO','SKIP'])}
</div>
<div class="grid">{''.join(cards)}</div>
<script>
function filt(p) {{
  document.querySelectorAll('.card').forEach(c => {{
    if (p==='ALL') c.style.display='flex';
    else if (p==='WB') c.style.display=(c.dataset.wb==='1')?'flex':'none';
    else c.style.display=(c.dataset.preset===p)?'flex':'none';
  }});
}}
</script></body></html>"""
    tmp = out_html.with_suffix(".tmp.html")
    tmp.write_text(page, encoding="utf-8")
    os.replace(tmp, out_html)


def _analyze_one(idx: int, item: dict, plan_dir: Path, staging_dir: Path, stop_event: threading.Event) -> Optional[dict]:
    if stop_event.is_set():
        return None
    p = item["path"]
    info = probe_video_full(p)
    if not info:
        return {"idx": idx, "path": str(p), "error": "ffprobe_failed"}

    dur = info["duration_s"]
    thumbs_dir = plan_dir / "thumbs"
    clips_dir = plan_dir / "clips"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    clips_dir.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    thumb_rel = ""
    thumb_path = thumbs_dir / f"v{idx:03d}.jpg"
    if make_contact_sheet(p, dur, thumb_path, staging_dir / f"thumb_{idx}"):
        thumb_rel = f"thumbs/v{idx:03d}.jpg"
    if stop_event.is_set():
        return None

    # Pixel metrics at 20%, 50%, 80%
    flats, edges, whites = [], [], []
    for fr in (0.20, 0.50, 0.80):
        m = compute_frame_metrics(p, max(0.0, min(max(0.0, dur - 0.3), dur * fr)))
        if m:
            flats.append(m[0]); edges.append(m[1]); whites.append(m[2])
    flat_avg = sum(flats) / len(flats) if flats else 0.0
    edge_avg = sum(edges) / len(edges) if edges else 0.0
    white_avg = sum(whites) / len(whites) if whites else 0.0

    # Real 3x5s libx265 test encode (skip only very low-bitrate or small HEVC)
    test_fps = min(10.0, info["fps"]) if info["fps"] > 0 else 10.0
    if info["v_kbps"] > 320 and not (info["v_codec"] == "hevc" and info["v_kbps"] <= 650):
        s_kbps, s_spd, s_parts = sample_encode_3x5s(p, dur, test_fps, 28, staging_dir / f"sample_{idx}.tmp.mp4")
    else:
        s_kbps, s_spd, s_parts = info["v_kbps"], None, []
    if stop_event.is_set():
        return None

    # 15s preview reel (3x5s concat with audio)
    clip_rel = ""
    clip_path = clips_dir / f"v{idx:03d}_reel.mp4"
    if make_preview_reel(p, dur, info["a_ch"] > 0, clip_path, staging_dir / f"reel_{idx}.tmp.mp4"):
        clip_rel = f"clips/v{idx:03d}_reel.mp4"

    preset, reason_fa = _decide_draft_profile(info, flat_avg, white_avg, s_kbps)

    # Audio action
    if info["a_ch"] == 0:
        audio_action, est_a_kbps = "NONE", 0.0
    elif (info["a_ch"] == 1 and info["a_kbps"] <= 98) or (info["a_codec"] in ("opus", "vorbis") and info["a_kbps"] <= 98):
        audio_action, est_a_kbps = "COPY", info["a_kbps"]
    else:
        audio_action, est_a_kbps = "AAC_96K_MONO", 96.0

    # Post-profile size & time math (re-downgrade to COPY_VIDEO if savings < 20%)
    if preset in PROFILE_EST:
        spec = PROFILE_EST[preset]
        target_fps = min(spec["fps"], info["fps"]) if info["fps"] >= spec["fps"] else info["fps"]
        target_crf = spec["crf"]
        mult = spec["crf_mult"]
        if target_fps > test_fps and test_fps > 0:
            mult *= (target_fps / test_fps) ** 0.5
        est_v_kbps = (s_kbps if s_kbps is not None else info["v_kbps"] * 0.35) * mult
        if info["v_kbps"] > 0 and est_v_kbps >= info["v_kbps"] * 0.80:
            reason_fa = f"تغییر خودکار از {preset} به COPY_VIDEO (تخمین {est_v_kbps:.0f}k ≥ ۸۰٪ اصل {info['v_kbps']:.0f}k)"
            preset = "COPY_VIDEO"
            target_fps = info["fps"]
            target_crf = ""
            est_v_kbps = info["v_kbps"]
            est_enc_min = (dur / 60.0) / 80.0
        else:
            eff_spd = (s_spd or 3.5) * (test_fps / max(target_fps, 1.0)) * spec["spd_mult"]
            est_enc_min = (dur / 60.0) / max(eff_spd, 0.5)
    else:
        target_fps = info["fps"]
        target_crf = ""
        est_v_kbps = info["v_kbps"]
        est_enc_min = (dur / 60.0) / 80.0

    est_total_mb = (est_v_kbps + est_a_kbps) * 1000.0 * dur / 8.0 / 1048576.0
    orig_mb = info["size_mb"]
    if preset == "COPY_VIDEO" and audio_action in ("COPY", "NONE"):
        preset = "SKIP"
        est_total_mb = orig_mb
        est_enc_min = 0.0
    elif preset == "COPY_VIDEO" and orig_mb > 0 and (1.0 - est_total_mb / orig_mb) < 0.05:
        preset = "SKIP"
        est_total_mb = orig_mb
        est_enc_min = 0.0
    if est_total_mb > orig_mb:
        est_total_mb = orig_mb

    est_saved_mb = orig_mb - est_total_mb
    est_saved_pct = (est_saved_mb / orig_mb * 100.0) if orig_mb > 0 else 0.0

    return {
        "idx": idx,
        "group": item["group"],
        "drive": item["drive"],
        "name": p.name,
        "path": str(p),
        "thumb": thumb_rel,
        "clip": clip_rel,
        "orig_mb": round(orig_mb, 2),
        "duration_min": round(dur / 60.0, 2),
        "res": f"{info['width']}x{info['height']}",
        "src_v_codec": info["v_codec"],
        "src_fps": round(info["fps"], 2),
        "src_v_kbps": round(info["v_kbps"]),
        "src_a_codec": info["a_codec"],
        "src_a_ch": info["a_ch"],
        "src_a_kbps": round(info["a_kbps"]),
        "flat_ratio": round(flat_avg, 2),
        "white_ratio": round(white_avg, 2),
        "edge_ratio": round(edge_avg, 3),
        "sample_3x5_kbps_crf28": round(s_kbps) if s_kbps is not None else "",
        "sample_3x5_parts": str(s_parts),
        "sample_speed_x": round(s_spd, 1) if s_spd is not None else "",
        "motion": "pending",
        "has_whiteboard": preset == "WHITEBOARD_FAINT",
        "has_small_text": True if flat_avg >= 0.55 else False,
        "visual_desc": "",
        "audio_note": "",
        "preset": preset,
        "target_fps": round(target_fps, 2),
        "target_crf": target_crf,
        "audio_action": audio_action,
        "est_mb": round(est_total_mb, 2),
        "est_saved_mb": round(est_saved_mb, 2),
        "est_saved_pct": round(est_saved_pct, 1),
        "est_encode_min": round(est_enc_min, 1),
        "reason_fa": reason_fa,
    }


def analyze_video_library(
    root_dir: Path,
    follow_shortcuts: bool = True,
    workers: int = 2,
    stop_event: Optional[threading.Event] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    on_log: Optional[Callable[[str], None]] = None,
    prevent_sleep: bool = True,
) -> dict:
    """Scan, sample (3x5s + 6-frame sheet + 15s reel), and write video_plan.{json,csv,html}."""
    ev = stop_event or threading.Event()
    plan_dir = config.PLAN_DIR
    staging_dir = config.STAGING_DIR
    plan_dir.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    if not _acquire_lock(config.LOCK_FILE):
        raise RuntimeError("Another job (video/audio/planner) currently holds run.lock.")

    if prevent_sleep:
        set_prevent_sleep(True)
    t0 = time.time()
    try:
        items = discover_media_files(root_dir, VIDEO_EXTS, follow_shortcuts=follow_shortcuts)
        total = len(items)
        if on_log:
            on_log(f"کشف شد: {total} فایل ویدئویی یکتا (follow_shortcuts={follow_shortcuts})")

        results: List[dict] = []
        errors: List[dict] = []
        done = 0
        with ThreadPoolExecutor(max_workers=max(1, min(4, int(workers)))) as ex:
            futs = {ex.submit(_analyze_one, i + 1, it, plan_dir, staging_dir, ev): (i + 1, it) for i, it in enumerate(items)}
            for fut in as_completed(futs):
                idx, it = futs[fut]
                done += 1
                try:
                    r = fut.result()
                except Exception as e:
                    r = {"idx": idx, "path": str(it["path"]), "error": str(e)}
                if r is None:
                    continue
                if "error" in r:
                    errors.append(r)
                    if on_log:
                        on_log(f"  ✖ #{idx:03d} خطا: {r['error']}")
                else:
                    results.append(r)
                    if on_log:
                        on_log(f"  [{done}/{total}] #{idx:03d} {r['preset']} | {r['orig_mb']:.1f}→{r['est_mb']:.1f} MB (-{r['est_saved_pct']:.1f}%) | {r['name']}")
                if on_progress:
                    on_progress(done, total, it["path"].name)

        results.sort(key=lambda x: x["idx"])
        cancelled = ev.is_set()

        if not cancelled:
            json_tmp = config.PLAN_JSON.with_suffix(".tmp.json")
            json_tmp.write_text(json.dumps({"videos": results, "errors": errors}, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(json_tmp, config.PLAN_JSON)

            csv_path = plan_dir / "video_plan.csv"
            csv_fields = [
                "idx", "group", "drive", "name", "path", "orig_mb", "duration_min", "res",
                "src_v_codec", "src_fps", "src_v_kbps", "src_a_codec", "src_a_ch", "src_a_kbps",
                "flat_ratio", "white_ratio", "edge_ratio",
                "sample_3x5_kbps_crf28", "sample_3x5_parts", "sample_speed_x",
                "motion", "has_whiteboard", "has_small_text",
                "preset", "target_fps", "target_crf", "audio_action",
                "est_mb", "est_saved_mb", "est_saved_pct", "est_encode_min",
                "reason_fa", "audio_note", "visual_desc",
            ]
            csv_tmp = csv_path.with_suffix(".tmp.csv")
            with csv_tmp.open("w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
                w.writeheader()
                w.writerows(results)
            os.replace(csv_tmp, csv_path)

            html_path = plan_dir / "video_plan.html"
            _build_html(results, html_path)

        tot_orig_gb = sum(r["orig_mb"] for r in results) / 1024.0
        tot_est_gb = sum(r["est_mb"] for r in results) / 1024.0
        return {
            "cancelled": cancelled,
            "discovered": total,
            "analyzed": len(results),
            "errors": len(errors),
            "total_orig_gb": round(tot_orig_gb, 2),
            "total_est_gb": round(tot_est_gb, 2),
            "est_saved_gb": round(tot_orig_gb - tot_est_gb, 2),
            "elapsed_s": round(time.time() - t0, 1),
            "plan_json": str(config.PLAN_JSON),
            "plan_html": str(plan_dir / "video_plan.html"),
            "plan_csv": str(plan_dir / "video_plan.csv"),
        }
    finally:
        try:
            if staging_dir.exists() and not any(staging_dir.iterdir()):
                staging_dir.rmdir()
        except OSError:
            pass
        if prevent_sleep:
            set_prevent_sleep(False)
        _release_lock(config.LOCK_FILE)
