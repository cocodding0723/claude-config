import json
import os
import unittest

from common import Env
from test_server import ServerBase

ROWS = [
    {"id": "b-1", "issue_type": "epic", "status": "open", "title": "[LRM-9] 가 기능", "updated_at": "2026-12-01T01:00:00Z",
     "labels": ["flow:v1", "project:lrm", "size:normal", "stage:intake", "stage:build", "branch:feat/a"]},
    {"id": "b-1.1", "issue_type": "task", "status": "in_progress", "parent": "b-1", "heartbeat_at": "2026-12-01T02:00:00Z",
     "metadata": {"beat_note": "새 보고"}, "labels": ["pr:12", "stage:verify"]},
    {"id": "b-1.2", "issue_type": "task", "status": "closed", "parent": "b-1", "heartbeat_at": "2026-12-01T01:30:00Z",
     "metadata": {"beat_note": "옛 보고"}, "labels": []},
    {"id": "b-2", "issue_type": "epic", "status": "open", "title": "나 기능", "external_ref": "jira-LRM-7",
     "updated_at": "2026-12-01T03:00:00Z", "labels": ["stage:design"]},
    {"id": "b-3", "issue_type": "epic", "status": "closed", "title": "끝난 기능", "labels": ["stage:ship"]},
    {"id": "b-4", "issue_type": "epic", "status": "open", "title": "단계 없음", "labels": ["project:lrm"]},
]


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        import doc_flow
        self.out = doc_flow.build(ROWS)
        self.by = {f["id"]: f for f in self.out["features"]}

    def tearDown(self):
        self.env.close()

    def test_only_open_features_with_stage(self):
        self.assertEqual(set(self.by), {"b-1", "b-2"})
        self.assertEqual([s["name"] for s in self.out["stages"]], ["접수", "이해", "설계", "구현", "검증", "검수", "반영"])

    def test_latest_stage_and_detail(self):
        a = self.by["b-1"]
        self.assertEqual((a["stage"], a["project"], a["size"], a["ticket"], a["title"]), ("build", "lrm", "보통", "LRM-9", "가 기능"))
        self.assertEqual((a["branches"], a["prs"], a["report"]["text"]), (["feat/a"], ["12"], "새 보고"))

    def test_missing_data_stays_empty(self):
        b = self.by["b-2"]
        self.assertEqual((b["project"], b["ticket"], b["prs"], b["report"]), ("", "LRM-7", [], None))


class FlowApiTest(ServerBase):
    def prepare(self):
        bd = os.path.join(self.env.hub, "fake_bd.sh")
        with open(os.path.join(self.env.hub, "rows.json"), "w") as f:
            json.dump(ROWS, f)
        with open(bd, "w") as f:
            f.write('#!/bin/bash\n[ "${FAKE_BD_RC:-0}" = 0 ] || exit 3\ncat "$LRM_HUB_DIR/rows.json"\n')
        os.chmod(bd, 0o755)
        os.environ.update({"LRM_FLOW_BD": bd, "LRM_FLOW_BOARD": self.env.hub})

    def flow(self):
        s, _, b = self.req("GET", "/api/flow")
        self.assertEqual(s, 200)
        return json.loads(b)

    def test_api_reads_board(self):
        self.app.flow.refresh()
        j = self.flow()
        self.assertEqual((len(j["features"]), j["error"]), (2, ""))

    def test_failure_keeps_previous(self):
        self.app.flow.refresh()
        os.environ["FAKE_BD_RC"] = "1"
        self.app.flow.refresh()
        j = self.flow()
        self.assertEqual(len(j["features"]), 2)
        self.assertIn("작업판 읽기 실패", j["error"])

    def test_ui_chip_limit_keeps_open_state(self):
        ui = open(os.path.join(os.path.dirname(self.db.__file__), "doc_browser_ui.html"), encoding="utf-8").read()
        self.assertEqual(ui.count("const FLOW_CHIP_LIMIT = 8;"), 1)
        self.assertIn("flowOpen.has(s.key)", ui)  # 갱신 때 펼친 단계 유지
        self.assertIn("개 더 보기", ui)

    def test_bad_host_denied(self):
        self.assertEqual(self.req("GET", "/api/flow", host="evil.example")[0], 403)


if __name__ == "__main__":
    unittest.main()
