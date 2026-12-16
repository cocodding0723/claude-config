#!/usr/bin/env python3
"""pr_smoke_report 시험: 페이지(이스케이프·실패 먼저·영상 상대 경로·티켓 표시)·files.json·3줄 보고(상한·dry·on 전송)."""
import os
import unittest
from unittest import mock

import helpers
import hub_report
import pr_smoke_core as core
import pr_smoke_report as rep


def verdict(pr, v, title="t", video=True):
    dev = {"device": "S24", "verdict": v, "why": ["튕김"] if v == "fail" else [], "excerpt": ["<script>x</script>"] if v == "fail" else [],
           "files": {"video": "video.mp4"} if video else {}, "seed": pr, "route": "explore"}
    return {"pr": pr, "title": title, "url": f"https://example.invalid/pull/{pr}", "area": "매점", "entry": "", "route": "explore",
            "verdict": v, "devices": [dev], "items": [{"text": "칸 보임", "state": "unverified"}]}


class Report(unittest.TestCase):
    def setUp(self):
        self.root = helpers.hub(self)
        self.day = "2026-12-09"
        self.path = core.day_dir(self.root, self.day)
        core.write_json(os.path.join(self.path, "verdicts.json"),
                        {"day": self.day, "verdicts": [verdict(1, "pass", "<b>제목</b>"), verdict(2, "fail"), verdict(3, "skip", video=False)]})
        core.write_json(os.path.join(self.path, "filed.json"), {"2": {"key": "LRM-901", "state": "filed"}})

    def fake_compress(self, pol, src, dst, run=None):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, "w").close()
        return dst

    def test_build_page_and_files(self):
        with mock.patch.object(core, "compress", self.fake_compress):
            res = rep.build(self.root, self.day)
        with open(res["page"], encoding="utf-8") as f:
            text = f.read()
        self.assertIn("&lt;b&gt;제목&lt;/b&gt;", text)
        self.assertIn("&lt;script&gt;", text)
        self.assertNotIn("<script>", text)
        self.assertLess(text.index("#2 "), text.index("#1 "))  # 실패 먼저
        self.assertIn('src="videos/pr2-S24.mp4"', text)
        self.assertIn("티켓 LRM-901", text)
        self.assertEqual(sorted(res["files"]), ["videos/pr1-S24.mp4", "videos/pr2-S24.mp4"])
        self.assertIn("<title>PR 스모크 2026-12-09</title>", text)

    def test_common_errors_section(self):
        data = core.read_json(os.path.join(self.path, "verdicts.json"))
        core.write_json(os.path.join(self.path, "verdicts.json"), dict(data, common={"S24": ["E <boot>"], "A42": []}))
        with mock.patch.object(core, "compress", lambda *a, **k: ""):
            res = rep.build(self.root, self.day)
        with open(res["page"], encoding="utf-8") as f:
            text = f.read()
        self.assertIn("S24 빌드 공통 오류 1종", text)
        self.assertIn("E &lt;boot&gt;", text)
        self.assertNotIn("A42 빌드 공통 오류", text)

    def test_build_without_ffmpeg_has_no_video(self):
        with mock.patch.object(core, "compress", lambda *a, **k: ""):
            res = rep.build(self.root, self.day)
        self.assertEqual(res["files"], {})

    def test_compress_failure_leaves_no_partial(self):
        import subprocess
        pol = core.Policy(core.policy_path(self.root))
        src, dst = os.path.join(self.root, "v.mp4"), os.path.join(self.root, "out", "c.mp4")
        open(src, "w").close()

        def broken(cmd, **kw):
            open(cmd[-1], "w").close()  # ffmpeg 가 반쪽 파일을 남기고 실패
            raise subprocess.CalledProcessError(234, cmd)
        self.assertEqual(core.compress(pol, src, dst, run=broken), "")
        self.assertEqual(os.listdir(os.path.dirname(dst)), [])

    def test_send_dry_returns_three_lines(self):
        res = rep.send(self.root, self.day, "https://claude.ai/artifact/x", core.DRY)
        lines = res["report"].splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("통과 1 · 실패 1 · 확인 불가 0 · 건너뜀 1", lines[0])
        self.assertEqual(lines[1], "실패: #2(LRM-901)")
        self.assertTrue(lines[2].endswith("https://claude.ai/artifact/x"))
        self.assertLessEqual(len(res["report"]), hub_report.MAX_CHARS)
        self.assertEqual(res["sent"], "dry")

    def test_missing_phone_in_report_and_page(self):
        data = core.read_json(os.path.join(self.path, "verdicts.json"))
        missing = {"A42": {"why": "설치 실패: <끊김>", "lost": 2, "total": 2}}
        core.write_json(os.path.join(self.path, "verdicts.json"), dict(data, missing=missing))
        lines = rep.send(self.root, self.day, "u", core.DRY)["report"].splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].endswith("· 빠진 폰 A42(2/2건 못 돎)"))
        with mock.patch.object(core, "compress", lambda *a, **k: ""):
            res = rep.build(self.root, self.day)
        with open(res["page"], encoding="utf-8") as f:
            self.assertIn("빠진 폰 A42(2/2건 못 돎) — 설치 실패: &lt;끊김&gt;", f.read())

    def test_send_on_uses_sender(self):
        got = []
        res = rep.send(self.root, self.day, "u", core.ON, sender=got.append)
        self.assertEqual(res["sent"], "ok")
        self.assertEqual(got, [res["report"]])

    def test_send_requires_url(self):
        self.assertEqual(rep.main(["send"]), 2)


if __name__ == "__main__":
    unittest.main()
