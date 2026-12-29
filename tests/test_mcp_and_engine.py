"""Isolated unit tests for config, engine queue/command builders, and MCP tools."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))


class TestEngineAndMcp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vac_test_"))
        self.plan_dir = self.tmp / "plan"
        self.staging_dir = self.tmp / "staging"
        self.plan_dir.mkdir(parents=True)
        self.staging_dir.mkdir(parents=True)

        self.videos = [
            {
                "idx": 1,
                "group": "Course A",
                "drive": str(self.tmp.drive or "/"),
                "name": "lecture01.mp4",
                "path": str(self.tmp / "lecture01.mp4"),
                "orig_mb": 200.0,
                "duration_min": 30.0,
                "res": "1280x720",
                "src_v_codec": "h264",
                "src_fps": 24.0,
                "src_v_kbps": 300,
                "src_a_codec": "aac",
                "src_a_ch": 2,
                "src_a_kbps": 160,
                "preset": "COPY_VIDEO",
                "est_mb": 160.0,
                "est_saved_mb": 40.0,
                "est_saved_pct": 20.0,
                "est_encode_min": 0.5,
                "has_whiteboard": True,
                "has_small_text": True,
                "motion": "low",
                "reason_fa": "sample reason",
                "audio_note": "clear",
            },
            {
                "idx": 2,
                "group": "Course B",
                "drive": str(self.tmp.drive or "/"),
                "name": "lecture02.mp4",
                "path": str(self.tmp / "lecture02.mp4"),
                "orig_mb": 1000.0,
                "duration_min": 60.0,
                "res": "1920x1080",
                "src_v_codec": "h264",
                "src_fps": 24.0,
                "src_v_kbps": 1500,
                "src_a_codec": "aac",
                "src_a_ch": 2,
                "src_a_kbps": 128,
                "preset": "ROOM_MIXED",
                "est_mb": 250.0,
                "est_saved_mb": 750.0,
                "est_saved_pct": 75.0,
                "est_encode_min": 15.0,
                "has_whiteboard": False,
                "has_small_text": True,
                "motion": "medium",
                "reason_fa": "sample reason 2",
                "audio_note": "clear",
            },
            {
                "idx": 3,
                "group": "Course B",
                "drive": str(self.tmp.drive or "/"),
                "name": "lecture03.mp4",
                "path": str(self.tmp / "lecture03.mp4"),
                "orig_mb": 300.0,
                "duration_min": 45.0,
                "res": "1280x720",
                "src_v_codec": "h264",
                "src_fps": 30.0,
                "src_v_kbps": 400,
                "src_a_codec": "opus",
                "src_a_ch": 1,
                "src_a_kbps": 48,
                "preset": "TALKING_HEAD",
                "est_mb": 150.0,
                "est_saved_mb": 150.0,
                "est_saved_pct": 50.0,
                "est_encode_min": 10.0,
                "has_whiteboard": False,
                "has_small_text": False,
                "motion": "low",
                "reason_fa": "sample reason 3",
                "audio_note": "opus mono",
            },
        ]
        (self.plan_dir / "video_plan.json").write_text(
            json.dumps({"videos": self.videos}, ensure_ascii=False), encoding="utf-8"
        )

        # Redirect config/engine paths into isolated temp dir
        import config, engine
        self.config = config
        self.engine = engine
        self._orig_paths = (
            config.PLAN_DIR, config.STAGING_DIR, config.PLAN_JSON,
            config.STATE_JSON, config.REPORT_CSV, config.LOCK_FILE,
        )
        config.PLAN_DIR = self.plan_dir
        config.STAGING_DIR = self.staging_dir
        config.PLAN_JSON = self.plan_dir / "video_plan.json"
        config.STATE_JSON = self.plan_dir / "state.json"
        config.REPORT_CSV = self.plan_dir / "progress_report.csv"
        config.LOCK_FILE = self.plan_dir / "run.lock"

        engine.PLAN_DIR = config.PLAN_DIR
        engine.STAGING_DIR = config.STAGING_DIR
        engine.PLAN_JSON = config.PLAN_JSON
        engine.STATE_JSON = config.STATE_JSON
        engine.REPORT_CSV = config.REPORT_CSV
        engine.LOCK_FILE = config.LOCK_FILE

        import mcp_server
        self.mcp_server = mcp_server

    def tearDown(self):
        p = self._orig_paths
        (
            self.config.PLAN_DIR, self.config.STAGING_DIR, self.config.PLAN_JSON,
            self.config.STATE_JSON, self.config.REPORT_CSV, self.config.LOCK_FILE,
        ) = p
        (
            self.engine.PLAN_DIR, self.engine.STAGING_DIR, self.engine.PLAN_JSON,
            self.engine.STATE_JSON, self.engine.REPORT_CSV, self.engine.LOCK_FILE,
        ) = p
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_command_builder_profiles_and_audio(self):
        c1 = self.engine.build_ffmpeg_command(self.videos[0], "COPY_VIDEO", self.staging_dir / "o1.mp4")
        self.assertIn("copy", c1)
        self.assertIn("96k", c1)
        self.assertNotIn("libx265", c1)

        c2 = self.engine.build_ffmpeg_command(self.videos[1], "ROOM_MIXED", self.staging_dir / "o2.mp4")
        self.assertIn("libx265", c2)
        self.assertIn("fps=10", c2)
        self.assertIn("28", c2)
        self.assertIn("aq-mode=2:no-sao=1:keyint=200:log-level=error", c2)

        c3 = self.engine.build_ffmpeg_command(self.videos[2], "TALKING_HEAD", self.staging_dir / "o3.mp4")
        self.assertIn("fps=15", c3)
        self.assertIn("27", c3)
        # Opus 48k mono should be copied untouched
        idx_ca = c3.index("-c:a")
        self.assertEqual(c3[idx_ca + 1], "copy")

    def test_queue_scopes_and_orders(self):
        st = self.engine.default_state()
        q_p2 = self.engine.build_queue(self.videos, st, scope="PHASE2")
        self.assertEqual([v["idx"] for v in q_p2], [1])

        q_all_sav = self.engine.build_queue(self.videos, st, scope="ALL_PENDING", order="SAVINGS_FIRST")
        self.assertEqual([v["idx"] for v in q_all_sav], [2, 3, 1])

        q_grp = self.engine.build_queue(self.videos, st, scope="GROUP", group="Course B", order="INDEX")
        self.assertEqual([v["idx"] for v in q_grp], [2, 3])

        q_sel = self.engine.build_queue(self.videos, st, scope="SELECTED", indices=[3])
        self.assertEqual([v["idx"] for v in q_sel], [3])

    def test_mcp_read_override_retry_and_export(self):
        st = self.mcp_server.get_status()
        self.assertEqual(st["queue_state"], "IDLE")
        self.assertEqual(st["total_videos"], 3)
        self.assertEqual(st["counts"]["PENDING"], 3)

        lst = self.mcp_server.list_videos(has_whiteboard=True)
        self.assertEqual(lst["total_matched"], 1)
        self.assertEqual(lst["videos"][0]["idx"], 1)

        detail = self.mcp_server.get_video(2)
        self.assertEqual(detail["effective_preset"], "ROOM_MIXED")
        self.assertTrue(detail["planned_command"])

        summ = self.mcp_server.get_summary()
        self.assertEqual(summ["by_group"]["Course B"]["count"], 2)

        res = self.mcp_server.set_video_preset(2, "SKIP")
        self.assertEqual(res["status"], "SKIPPED")

        ret = self.mcp_server.retry_video(2)
        self.assertEqual(ret["status"], "PENDING")
        self.assertEqual(ret["preset"], "ROOM_MIXED")

        rep = self.mcp_server.export_report()
        self.assertTrue(Path(rep["report_path"]).exists())
        self.assertEqual(rep["total_rows"], 3)

        # Idle control calls fail gracefully
        self.assertFalse(self.mcp_server.toggle_pause()["ok"])
        self.assertFalse(self.mcp_server.stop_after_current()["ok"])
        self.assertFalse(self.mcp_server.cancel_current()["ok"])
        self.assertFalse(self.mcp_server.toggle_audio_pause()["ok"])
        self.assertFalse(self.mcp_server.stop_audio_batch()["ok"])

    def test_audio_command_scan_batch_and_mcp(self):
        import subprocess
        import time
        import audio_engine

        # Check exact approved MP3 64k mono command (no denoise/EQ/filters)
        cmd = audio_engine.build_audio_command(Path("in.aac"), Path("out.mp3"))
        self.assertIn("libmp3lame", cmd)
        self.assertIn("64k", cmd)
        self.assertIn("44100", cmd)
        self.assertIn("1", cmd)
        self.assertIn("3", cmd)
        self.assertIn("-vn", cmd)
        self.assertNotIn("-af", cmd)

        # Skip real ffmpeg integration if ffmpeg is unavailable
        ffmpeg_bin = shutil.which(self.config.FFMPEG) or (self.config.FFMPEG if Path(self.config.FFMPEG).exists() else None)
        if not ffmpeg_bin:
            return

        aroot = self.tmp / "audio_src"
        aroot.mkdir()
        hi_mp3 = aroot / "high_192k.mp3"
        lo_mp3 = aroot / "low_48k.mp3"
        vid_mp4 = aroot / "ignore_video.mp4"

        subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
             "-ac", "2", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "192k",
             "-metadata", "artist=TestArtist", str(hi_mp3)],
            check=True,
        )
        subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
             "-ac", "1", "-ar", "32000", "-c:a", "libmp3lame", "-b:a", "48k",
             str(lo_mp3)],
            check=True,
        )
        subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "color=c=black:s=160x120:d=1",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
             "-c:v", "libx264", "-c:a", "aac", "-shortest", str(vid_mp4)],
            check=True,
        )

        # Scan via MCP tool: must skip <=72k and ignore video
        scan_res = self.mcp_server.scan_audio(str(aroot))
        self.assertTrue(scan_res["ok"])
        self.assertEqual(scan_res["total_files"], 2)
        self.assertEqual(scan_res["counts"]["PENDING"], 1)
        self.assertEqual(scan_res["counts"]["SKIPPED_ALREADY_LOW"], 1)

        ast = self.mcp_server.get_audio_status()
        self.assertEqual(ast["queue_state"], "IDLE")
        lst = self.mcp_server.list_audio_files(status="PENDING")
        self.assertEqual(lst["total_matched"], 1)
        self.assertEqual(lst["files"][0]["rel"], "high_192k.mp3")

        # Run real batch with backup enabled
        started = self.mcp_server.start_audio_batch(workers=2, keep_backup=True, prevent_sleep=False)
        self.assertTrue(started["started"])
        t0 = time.time()
        while self.mcp_server._audio_engine.is_running and time.time() - t0 < 60:
            time.sleep(0.2)

        after = self.mcp_server.get_audio_status()
        self.assertEqual(after["counts"].get("DONE"), 1)
        self.assertEqual(after["counts"].get("SKIPPED_ALREADY_LOW"), 1)
        self.assertTrue((aroot / "_backup_originals" / "high_192k.mp3").exists())

        rep = self.mcp_server.export_audio_report()
        self.assertTrue(Path(rep["report_path"]).exists())
        self.assertEqual(rep["total_rows"], 2)


if __name__ == "__main__":
    unittest.main()
