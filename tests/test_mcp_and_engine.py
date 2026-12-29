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
        self._orig_cooldown_env = os.environ.get("MEDIA_SUITE_COOLDOWN_FILE")
        os.environ["MEDIA_SUITE_COOLDOWN_FILE"] = str(self.tmp / "cooldown_state.json")

    def tearDown(self):
        if self._orig_cooldown_env is None:
            os.environ.pop("MEDIA_SUITE_COOLDOWN_FILE", None)
        else:
            os.environ["MEDIA_SUITE_COOLDOWN_FILE"] = self._orig_cooldown_env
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

        # Excluded folders and meeting-silence-tool '- old' backups must never appear in discovery
        for ex_name in ("_backup_originals", "_test_comparison", "_profile_samples"):
            d = root / ex_name
            d.mkdir()
            (d / "skip.mp4").write_bytes(b"x")
            (d / "skip.mp3").write_bytes(b"x")
        (root / "direct - old.mp4").write_bytes(b"old")
        (root / "direct - old2.mp3").write_bytes(b"old2")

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

    def test_unattended_reliability_fixes(self):
        import subprocess
        import time
        from unittest import mock

        # 1. Retry helper survives transient PermissionError (WinError 5/32 simulation)
        attempts = {"n": 0}

        def flaky():
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise PermissionError(13, "transient lock")
            return "ok"

        self.assertEqual(self.engine._retry_fs(flaky, retries=5, base_delay=0.005), "ok")
        self.assertEqual(attempts["n"], 3)

        # 2. probe_media returns None cleanly on TimeoutExpired
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["ffprobe"], 60)):
            self.assertIsNone(self.engine.probe_media(self.tmp / "slow.mp4"))

        # 3. _run_loop survives an unexpected per-item exception and processes remaining items
        v1 = dict(self.videos[0], path=str(self.tmp / "bad.mp4"))
        v2 = dict(self.videos[1], path=str(self.tmp / "missing_ok.mp4"))
        Path(v1["path"]).write_bytes(b"abc")
        logs = []
        done_summaries = []
        eng = self.engine.CompressionEngine(
            on_log=logs.append,
            on_item_update=lambda idx, st, e: None,
            on_progress=lambda *a: None,
            on_queue_state=lambda s: None,
            on_finished=done_summaries.append,
        )
        caller_state = self.engine.default_state()
        real_probe = self.engine.probe_media

        def boom_on_first(path, timeout=60):
            if Path(path).name == "bad.mp4":
                raise RuntimeError("simulated disk hiccup")
            return real_probe(path, timeout=timeout)

        with mock.patch.object(self.engine, "probe_media", side_effect=boom_on_first):
            ok = eng.start([v1, v2], caller_state, [v1, v2], self.engine.RunOptions(prevent_sleep=False))
            self.assertTrue(ok)
            t0 = time.time()
            while eng.is_running and time.time() - t0 < 15:
                time.sleep(0.05)

        self.assertEqual(len(done_summaries), 1)
        self.assertEqual(done_summaries[0]["failed"], 2)
        # Caller dict was never mutated by the worker thread (deep-copied on start)
        self.assertEqual(caller_state["items"], {})
        persisted = self.engine.load_state(recover=False)
        self.assertEqual(persisted["items"]["1"]["status"], "FAILED")
        self.assertEqual(persisted["items"]["2"]["status"], "FAILED")

        # 4. Gate 5 COPY_VIDEO compares pre-existing warnings against source
        src_c = self.tmp / "copy_warn.mp4"
        src_c.write_bytes(b"0" * 5000)
        vc = dict(self.videos[0], idx=10, path=str(src_c), preset="COPY_VIDEO")

        def run_gate5(src_err_text, new_err_text):
            eng2 = self.engine.CompressionEngine(
                on_log=lambda m: None,
                on_item_update=lambda *a: None,
                on_progress=lambda *a: None,
                on_queue_state=lambda s: None,
                on_finished=lambda s: results.append(s),
            )
            results = []
            fake_info = {
                "duration": 10.0, "size": 5000, "has_video": True, "v_codec": "h264",
                "width": 1280, "height": 720, "has_audio": True, "a_codec": "aac", "a_ch": 2,
                "audio_streams": [{"pos": 0, "index": 1, "codec": "aac", "channels": 2, "sample_rate": 44100, "bitrate_kbps": 128.0, "language": "", "title": ""}],
            }

            def fake_run(cmd, idx, stage_fa, total_dur_s, opts, parse_progress):
                if stage_fa == "انکود":
                    Path(cmd[-1]).write_bytes(b"1" * 3000)
                    return 0, ""
                if stage_fa == "بررسی سلامت (دیکود کامل)":
                    return 0, new_err_text
                if stage_fa == "مقایسه هشدار با فایل منبع":
                    return 0, src_err_text
                return 0, ""

            with (
                mock.patch.object(self.engine, "probe_media", return_value=fake_info),
                mock.patch.object(eng2, "_run_subprocess_monitored", side_effect=fake_run),
            ):
                eng2.start([vc], self.engine.default_state(), [vc], self.engine.RunOptions(prevent_sleep=False))
                t0 = time.time()
                while eng2.is_running and time.time() - t0 < 15:
                    time.sleep(0.05)
            return results[0]

        # Same warning already in source (even with different FFmpeg heap pointer) -> passes (DONE)
        r_same = run_gate5(
            "[null @ 00000257b1193c00] Application provided invalid, non monotonically increasing dts to muxer in stream 0: 158930 >= 158930\n",
            "[null @ 00000144ca3bea80] Application provided invalid, non monotonically increasing dts to muxer in stream 0: 158930 >= 158930\n",
        )
        self.assertEqual(r_same["done"], 1)
        self.assertEqual(r_same["hold"], 0)
        # Restore source (since DONE replaced it) and test brand-new decode error -> HOLD
        src_c.write_bytes(b"0" * 5000)
        r_new = run_gate5(
            "[null @ 00000257b1193c00] mmco: unref short failure\n",
            "[null @ 00000144ca3bea80] brand new corrupt frame\n",
        )
        self.assertEqual(r_new["done"], 0)
        self.assertEqual(r_new["hold"], 1)

    def test_multi_audio_preview_command_and_engine(self):
        import subprocess
        import time

        ffmpeg_bin = shutil.which(self.config.FFMPEG) or (self.config.FFMPEG if Path(self.config.FFMPEG).exists() else None)
        if not ffmpeg_bin:
            return

        # Create a 6s COPY_VIDEO-friendly H.264 video with 2 distinct active audio tracks
        # (track 0: mono 160k, track 1: stereo 192k -> both shrink under AAC 96k mono)
        def make_two_track(out_path: Path):
            subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=15:duration=6",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                 "-f", "lavfi", "-i", "sine=frequency=880:duration=6",
                 "-map", "0:v:0", "-map", "1:a:0", "-map", "2:a:0",
                 "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24",
                 "-c:a:0", "aac", "-ac:a:0", "1", "-b:a:0", "160k",
                 "-c:a:1", "aac", "-ac:a:1", "2", "-b:a:1", "192k",
                 "-shortest", str(out_path)],
                check=True,
            )

        src_keep_both = self.tmp / "multi_both.mp4"
        make_two_track(src_keep_both)
        info = self.engine.probe_media(src_keep_both)
        self.assertIsNotNone(info)
        self.assertEqual(len(info["audio_streams"]), 2)
        self.assertEqual(info["audio_streams"][0]["channels"], 1)
        self.assertEqual(info["audio_streams"][1]["channels"], 2)

        # Preview extraction works for both tracks
        for pos in (0, 1):
            prev = self.staging_dir / f"prev_{pos}.tmp.mp3"
            self.assertTrue(self.engine.extract_audio_preview(src_keep_both, pos, info["duration"], prev, preview_s=3.0))
            self.assertGreater(prev.stat().st_size, 1000)

        # Per-stream command builder checks
        cmd_both = self.engine.build_ffmpeg_command(
            {"path": str(src_keep_both), "src_fps": 15.0, "src_a_codec": "aac", "src_a_ch": 1, "src_a_kbps": 160},
            "COPY_VIDEO",
            self.staging_dir / "out_both.mp4",
            audio_tracks=[0, 1],
            audio_streams=info["audio_streams"],
        )
        self.assertIn("0:a:0", cmd_both)
        self.assertIn("0:a:1", cmd_both)
        self.assertIn("-c:a:0", cmd_both)
        self.assertIn("-c:a:1", cmd_both)

        # Engine run keeping BOTH tracks -> Gate 4 verifies 2 output audio streams
        v_both = dict(self.videos[0], idx=20, path=str(src_keep_both), preset="COPY_VIDEO")
        res_both = []
        eng_both = self.engine.CompressionEngine(
            on_log=lambda m: None,
            on_item_update=lambda *a: None,
            on_progress=lambda *a: None,
            on_queue_state=lambda s: None,
            on_finished=res_both.append,
            on_choose_audio_tracks=lambda idx, name, p, dur, st: ([0, 1], False),
        )
        eng_both.start([v_both], self.engine.default_state(), [v_both], self.engine.RunOptions(prevent_sleep=False))
        t0 = time.time()
        while eng_both.is_running and time.time() - t0 < 30:
            time.sleep(0.1)
        self.assertEqual(res_both[0]["done"], 1)
        after_both = self.engine.probe_media(src_keep_both)
        self.assertEqual(len(after_both["audio_streams"]), 2)
        self.assertTrue(all(s["channels"] == 1 for s in after_both["audio_streams"]))
        self.assertIn("[1, 2]", self.engine.load_state(recover=False)["items"]["20"]["note"])

        # Engine run simulating 30s timeout -> applies default [0] (1 track) and records note
        src_timeout = self.tmp / "multi_timeout.mp4"
        make_two_track(src_timeout)
        v_to = dict(self.videos[0], idx=21, path=str(src_timeout), preset="COPY_VIDEO")
        res_to = []
        eng_to = self.engine.CompressionEngine(
            on_log=lambda m: None,
            on_item_update=lambda *a: None,
            on_progress=lambda *a: None,
            on_queue_state=lambda s: None,
            on_finished=res_to.append,
            on_choose_audio_tracks=lambda idx, name, p, dur, st: ([0], True),
        )
        eng_to.start([v_to], self.engine.default_state(), [v_to], self.engine.RunOptions(prevent_sleep=False))
        t0 = time.time()
        while eng_to.is_running and time.time() - t0 < 30:
            time.sleep(0.1)
        self.assertEqual(res_to[0]["done"], 1)
        after_to = self.engine.probe_media(src_timeout)
        self.assertEqual(len(after_to["audio_streams"]), 1)
        self.assertIn("پیش‌فرض پس از ۳۰ ثانیه", self.engine.load_state(recover=False)["items"]["21"]["note"])

    def test_periodic_cooldown_suspend_resume_and_cancel(self):
        import subprocess
        import time

        ffmpeg_bin = shutil.which(self.config.FFMPEG) or (self.config.FFMPEG if Path(self.config.FFMPEG).exists() else None)
        if not ffmpeg_bin:
            return

        # Test 1: real short libx265 encode with tiny cooldown triggers COOLDOWN -> RUNNING -> DONE
        src = self.tmp / "cool_test.mp4"
        subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=8",
             "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "1800k", str(src)],
            check=True,
        )
        v = dict(self.videos[1], idx=30, path=str(src), src_fps=24.0, preset="ROOM_MIXED")
        states = []
        done = []
        eng = self.engine.CompressionEngine(
            on_log=lambda m: None,
            on_item_update=lambda *a: None,
            on_progress=lambda *a: None,
            on_queue_state=states.append,
            on_finished=done.append,
        )
        opts = self.engine.RunOptions(
            prevent_sleep=False,
            cooldown_work_min=0.005,   # 0.3s
            cooldown_rest_min=0.015,   # 0.9s
        )
        self.assertTrue(eng.start([v], self.engine.default_state(), [v], opts))
        t0 = time.time()
        while eng.is_running and time.time() - t0 < 40:
            time.sleep(0.1)
        self.assertIn("COOLDOWN", states)
        self.assertEqual(done[0]["done"], 1)

        # Test 2: cancel_current() during a long cooldown exits promptly instead of blocking
        src2 = self.tmp / "cool_cancel.mp4"
        subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=12",
             "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "1800k", str(src2)],
            check=True,
        )
        v2 = dict(self.videos[1], idx=31, path=str(src2), src_fps=24.0, preset="ROOM_MIXED")
        states2 = []
        done2 = []
        eng2 = self.engine.CompressionEngine(
            on_log=lambda m: None,
            on_item_update=lambda *a: None,
            on_progress=lambda *a: None,
            on_queue_state=states2.append,
            on_finished=done2.append,
        )
        opts2 = self.engine.RunOptions(
            prevent_sleep=False,
            cooldown_work_min=0.005,  # 0.3s
            cooldown_rest_min=10.0,   # 10 min (must abort instantly!)
        )
        self.assertTrue(eng2.start([v2], self.engine.default_state(), [v2], opts2))
        t0 = time.time()
        while "COOLDOWN" not in states2 and time.time() - t0 < 15:
            time.sleep(0.05)
        self.assertIn("COOLDOWN", states2)
        t_cancel = time.time()
        eng2.request_cancel_current()
        while eng2.is_running and time.time() - t_cancel < 10:
            time.sleep(0.05)
        self.assertFalse(eng2.is_running)
        self.assertLess(time.time() - t_cancel, 5.0)
        self.assertTrue(done2[0]["cancelled"])
        self.assertTrue(src2.exists())

    def test_cross_app_cooldown_coordination(self):
        import time
        import cooldown_sync

        # 1. Recent cooldown ended by thermal-guard skips redundant rest and resets clock
        logs = []
        eng = self.engine.CompressionEngine(
            on_log=logs.append,
            on_item_update=lambda *a: None,
            on_progress=lambda *a: None,
            on_queue_state=lambda s: None,
            on_finished=lambda s: None,
        )
        now = time.time()
        cooldown_sync.mark_cooldown_ended("thermal-guard", now=now - 60.0)
        opts = self.engine.RunOptions(prevent_sleep=False, cooldown_work_min=45.0, cooldown_rest_min=5.0)
        slept = eng._maybe_run_cooldown(1, 2700.0, 300.0, opts, 10.0, 10.0, 5.0)
        self.assertEqual(slept, 0.0)
        self.assertGreaterEqual(eng._work_since_cool_s, 59.0)
        self.assertLess(eng._work_since_cool_s, 75.0)
        self.assertTrue(any("thermal-guard" in m for m in logs))

        # 2. Active cooldown owned by thermal-guard waits only remaining time (never overwrites owner)
        logs2 = []
        eng2 = self.engine.CompressionEngine(
            on_log=logs2.append,
            on_item_update=lambda *a: None,
            on_progress=lambda *a: None,
            on_queue_state=lambda s: None,
            on_finished=lambda s: None,
        )
        cooldown_sync.mark_cooldown_started("thermal-guard", "duty", 0.5)
        t0 = time.time()
        waited = eng2._maybe_run_cooldown(1, 2700.0, 300.0, opts, 10.0, 10.0, 5.0)
        self.assertGreaterEqual(waited, 0.4)
        self.assertLess(time.time() - t0, 3.0)
        self.assertEqual(cooldown_sync.read_cooldown().get("owner"), "thermal-guard")
        self.assertTrue(any("هم‌زمان" in m for m in logs2))


if __name__ == "__main__":
    unittest.main()
