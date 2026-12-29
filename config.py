"""Runtime configuration loader.

Resolution order (highest priority first):
1. Environment variables: VAC_PLAN_DIR, VAC_STAGING_DIR, VAC_FFMPEG, VAC_FFPROBE
2. Local gitignored file: config.local.json next to this script
3. Portable defaults (./data, ./staging, ffmpeg/ffprobe on PATH)
"""

import json
import os
import shutil
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent
LOCAL_CONFIG_PATH = APP_ROOT / "config.local.json"


def _load_local_json() -> dict:
    if not LOCAL_CONFIG_PATH.exists():
        return {}
    try:
        data = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_LOCAL = _load_local_json()


def _resolve_path(env_key: str, json_key: str, default: str) -> Path:
    val = os.environ.get(env_key) or _LOCAL.get(json_key) or default
    p = Path(val)
    if not p.is_absolute():
        p = (APP_ROOT / p).resolve()
    return p


def _resolve_binary(env_key: str, json_key: str, name: str) -> str:
    val = os.environ.get(env_key) or _LOCAL.get(json_key) or ""
    if val:
        return str(val)
    found = shutil.which(name)
    return found if found else name


PLAN_DIR: Path = _resolve_path("VAC_PLAN_DIR", "plan_dir", "data")
STAGING_DIR: Path = _resolve_path("VAC_STAGING_DIR", "staging_dir", "staging")
PLAN_JSON: Path = PLAN_DIR / "video_plan.json"
STATE_JSON: Path = PLAN_DIR / "state.json"
REPORT_CSV: Path = PLAN_DIR / "progress_report.csv"
LOCK_FILE: Path = PLAN_DIR / "run.lock"

FFMPEG: str = _resolve_binary("VAC_FFMPEG", "ffmpeg", "ffmpeg")
FFPROBE: str = _resolve_binary("VAC_FFPROBE", "ffprobe", "ffprobe")
