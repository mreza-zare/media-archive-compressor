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

    def test_windows_lnk_shortcut_discovery_and_exclusions(self):
        import subprocess
        import audio_engine
        import planner

        if sys.platform != "win32":
            return

        root = self.tmp / "sc_root"
        ext_dir = self.tmp / "sc_external"
        root.mkdir()
        ext_dir.mkdir()
        (root / "direct.mp4").write_bytes(b"v")
        (root / "direct.mp3").write_bytes(b"a")
        (ext_dir / "linked.mp4").write_bytes(b"v2")
        (ext_dir / "linked.mp3").write_bytes(b"a2")

        # Excluded folders must never appear in discovery
        for ex_name in ("_backup_originals", "_test_comparison", "_profile_samples"):
            d = root / ex_name
            d.mkdir()
            (d / "skip.mp4").write_bytes(b"x")
            (d / "skip.mp3").write_bytes(b"x")

        # Create real Windows .lnk pointing to ext_dir + duplicate .lnk to same dir
        ps = (
            "$sh = New-Object -ComObject WScript.Shell;"
            f"$s1 = $sh.CreateShortcut('{root / 'ext - Shortcut.lnk'}'); $s1.TargetPath = '{ext_dir}'; $s1.Save();"
            f"$s2 = $sh.CreateShortcut('{root / 'dup - Shortcut.lnk'}'); $s2.TargetPath = '{ext_dir}'; $s2.Save();"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)

        v_with = planner.discover_media_files(root, planner.VIDEO_EXTS, follow_shortcuts=True)
        self.assertEqual(sorted(x["path"].name for x in v_with), ["direct.mp4", "linked.mp4"])
        self.assertTrue(any(x["via_shortcut"] for x in v_with))

        v_without = planner.discover_media_files(root, planner.VIDEO_EXTS, follow_shortcuts=False)
        self.assertEqual([x["path"].name for x in v_without], ["direct.mp4"])

        a_with = planner.discover_media_files(root, audio_engine.AUDIO_EXTS, follow_shortcuts=True)
        self.assertEqual(sorted(x["path"].name for x in a_with), ["direct.mp3", "linked.mp3"])

        # Audio scan with real ffprobe if available
        ffmpeg_bin = shutil.which(self.config.FFMPEG) or (self.config.FFMPEG if Path(self.config.FFMPEG).exists() else None)
        if ffmpeg_bin:
            a_real_root = self.tmp / "a_lnk_root"
            a_real_ext = self.tmp / "a_lnk_ext"
            a_real_root.mkdir()
            a_real_ext.mkdir()
            subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                 "-ac", "2", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "128k",
                 str(a_real_root / "local.mp3")],
                check=True,
            )
            subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "sine=frequency=520:duration=2",
                 "-ac", "2", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "128k",
                 str(a_real_ext / "remote.mp3")],
                check=True,
            )
            ps2 = (
                "$sh = New-Object -ComObject WScript.Shell;"
                f"$s = $sh.CreateShortcut('{a_real_root / 'linked.lnk'}'); $s.TargetPath = '{a_real_ext}'; $s.Save();"
            )
            subprocess.run(["powershell", "-NoProfile", "-Command", ps2], check=True)
            res_on = self.mcp_server.scan_audio(str(a_real_root), follow_shortcuts=True)
            self.assertEqual(res_on["total_files"], 2)
            res_off = self.mcp_server.scan_audio(str(a_real_root), follow_shortcuts=False)
            self.assertEqual(res_off["total_files"], 1)

    def test_planner_pipeline_and_outputs(self):
        import subprocess
        import planner

        ffmpeg_bin = shutil.which(self.config.FFMPEG) or (self.config.FFMPEG if Path(self.config.FFMPEG).exists() else None)
        if not ffmpeg_bin:
            return

        vroot = self.tmp / "vid_src"
        vroot.mkdir()
        normal_mp4 = vroot / "normal_25s.mp4"
        low_mp4 = vroot / "low_br_25s.mp4"
        odd_mp4 = vroot / "odd_width.mkv"

        # 25s flat bright slide-like video with audio (exercises 3x5s sample, sheet, reel, metrics)
        subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "color=c=white:s=640x360:r=24:d=25",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=25",
             "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "900k",
             "-c:a", "aac", "-b:a", "128k", "-shortest", str(normal_mp4)],
            check=True,
        )
        # 25s very low-bitrate video (exercises COPY_VIDEO rule)
        subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "color=c=black:s=320x180:r=20:d=25",
             "-f", "lavfi", "-i", "sine=frequency=330:duration=25",
             "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "120k", "-maxrate", "180k", "-bufsize", "360k",
             "-c:a", "aac", "-b:a", "128k", "-shortest", str(low_mp4)],
            check=True,
        )
        # Odd-width video (tests preview reel even-dimension filter fix)
        subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "color=c=gray:s=321x240:r=20:d=22",
             "-c:v", "libx264", "-pix_fmt", "yuv444p", "-preset", "ultrafast", "-crf", "28",
             str(odd_mp4)],
            check=True,
        )

        # Idle MCP planner endpoints
        ps0 = self.mcp_server.get_plan_status()
        self.assertFalse(ps0["running"])
        self.assertFalse(self.mcp_server.stop_plan_scan()["ok"])
        with self.assertRaises(FileNotFoundError):
            self.mcp_server.plan_videos(str(self.tmp / "missing_dir"))

        res = planner.analyze_video_library(vroot, follow_shortcuts=True, workers=2, prevent_sleep=False)
        self.assertFalse(res["cancelled"])
        self.assertEqual(res["discovered"], 3)
        self.assertEqual(res["analyzed"], 3)
        self.assertEqual(res["errors"], 0)

        plan_json = Path(res["plan_json"])
        plan_csv = Path(res["plan_csv"])
        plan_html = Path(res["plan_html"])
        self.assertTrue(plan_json.exists())
        self.assertTrue(plan_csv.exists())
        self.assertTrue(plan_html.exists())
        self.assertIn("گزارش برنامه فشرده‌سازی", plan_html.read_text(encoding="utf-8"))

        data = json.loads(plan_json.read_text(encoding="utf-8"))["videos"]
        by_name = {v["name"]: v for v in data}

        for v in data:
            self.assertTrue((self.plan_dir / v["thumb"]).exists())
            self.assertTrue((self.plan_dir / v["clip"]).exists())
            self.assertGreaterEqual(v["flat_ratio"], 0.0)
            self.assertLessEqual(v["flat_ratio"], 1.0)
            self.assertGreaterEqual(v["white_ratio"], 0.0)
            self.assertLessEqual(v["white_ratio"], 1.0)
            self.assertGreaterEqual(v["edge_ratio"], 0.0)
            self.assertLessEqual(v["edge_ratio"], 1.0)

        # Low-bitrate source must be COPY_VIDEO (or SKIP if audio also tiny)
        self.assertIn(by_name["low_br_25s.mp4"]["preset"], ("COPY_VIDEO", "SKIP"))
        # Solid white frame should report high white_ratio & flat_ratio
        self.assertGreater(by_name["normal_25s.mp4"]["white_ratio"], 0.8)
        self.assertGreater(by_name["normal_25s.mp4"]["flat_ratio"], 0.8)

    def test_cleanup_temp_files_safety(self):
        scan_root = self.tmp / "archive"
        backup_dir = scan_root / "_backup_originals"
        comp_dir = scan_root / "_test_comparison"
        prof_dir = scan_root / "_profile_samples"
        for d in (backup_dir, comp_dir, prof_dir):
            d.mkdir(parents=True)
        orig_media = scan_root / "keep.mp4"
        backup_file = backup_dir / "keep_orig.mp4"
        comp_file = comp_dir / "sample.mp4"
        prof_file = prof_dir / "pair.mp4"
        for f in (orig_media, backup_file, comp_file, prof_file):
            f.write_bytes(b"0" * 1024)

        stale_tmp = self.staging_dir / "v001.tmp.mp4"
        stale_tmp2 = self.staging_dir / "state.123.tmp"
        keep_in_staging = self.staging_dir / "notes.txt"
        empty_thumb = self.staging_dir / "thumb_1"
        empty_thumb.mkdir()
        stale_tmp.write_bytes(b"x" * 2048)
        stale_tmp2.write_bytes(b"y" * 512)
        keep_in_staging.write_bytes(b"keep")

        # Live PID lock must protect staging and lock file
        self.config.LOCK_FILE.write_text(json.dumps({"pid": os.getpid(), "started_at": 0}), encoding="utf-8")
        locked_res = self.mcp_server.cleanup_temp_files(scan_roots=[str(scan_root)], dry_run=False)
        self.assertTrue(locked_res["skipped_locked"])
        self.assertTrue(self.config.LOCK_FILE.exists())
        self.assertTrue(stale_tmp.exists())

        # Re-create sample dirs removed above and replace lock with dead PID
        comp_dir.mkdir(parents=True, exist_ok=True)
        prof_dir.mkdir(parents=True, exist_ok=True)
        comp_file.write_bytes(b"0" * 1024)
        prof_file.write_bytes(b"0" * 1024)
        self.config.LOCK_FILE.write_text(json.dumps({"pid": 999999, "started_at": 0}), encoding="utf-8")

        dry = self.mcp_server.cleanup_temp_files(scan_roots=[str(scan_root)], dry_run=True)
        self.assertTrue(dry["dry_run"])
        self.assertFalse(dry["skipped_locked"])
        self.assertEqual(len(dry["deleted_files"]), 0)
        self.assertEqual(len(dry["deleted_dirs"]), 0)
        self.assertGreaterEqual(len(dry["files_found"]), 3)
        self.assertGreaterEqual(len(dry["dirs_found"]), 3)
        self.assertTrue(stale_tmp.exists())
        self.assertTrue(comp_dir.exists())

        real = self.mcp_server.cleanup_temp_files(scan_roots=[str(scan_root)], dry_run=False)
        self.assertFalse(real["dry_run"])
        self.assertFalse(stale_tmp.exists())
        self.assertFalse(stale_tmp2.exists())
        self.assertFalse(self.config.LOCK_FILE.exists())
        self.assertFalse(empty_thumb.exists())
        self.assertFalse(comp_dir.exists())
        self.assertFalse(prof_dir.exists())
        # Safety invariants: NEVER delete backups, originals, or non-tmp files
        self.assertTrue(orig_media.exists())
        self.assertTrue(backup_file.exists())
        self.assertTrue(keep_in_staging.exists())


if __name__ == "__main__":
    unittest.main()
