"""사용자가 코디네이터 창에 직접 친 글 읽기(board_said)와 검수 통과 글 시험.
세션 기록은 임시 폴더에 만든 가짜 파일만 씀."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "board", "lib"))
import board_flow as bf  # noqa: E402
import board_said as said  # noqa: E402
import item_fixture as fx  # noqa: E402

os.environ.pop("LRM_REPORT_OUTBOX", None)

WS = "/w/coord-feat-x-hub"
T0 = 1795050000.0


def iso(at):
    import datetime
    return datetime.datetime.fromtimestamp(at, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def user(text, at, **over):
    return dict({"type": "user", "timestamp": iso(at), "cwd": WS, "message": {"role": "user", "content": text}}, **over)


class TypedTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.proj = os.path.join(self.dir, "projects", "-w-coord-feat-x-hub")
        os.makedirs(self.proj)

    def write(self, *recs, name="s1.jsonl"):
        with open(os.path.join(self.proj, name), "a", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def typed(self, since=0.0):
        return [t for _, t in said.typed(WS, since, dirs=[self.dir])]

    def test_only_what_the_user_typed_counts(self):
        """경우를 더할 때는 아래 목록에 한 줄"""
        cases = [
            ("직접 친 글", user("높이 조금만 더 낮추자", T0 + 1), True),
            ("작업 도중에 친 글(대기열)", {"type": "attachment", "timestamp": iso(T0 + 2), "attachment": {"type": "queued_command", "prompt": "스킵하고 진행"}}, True),
            ("도구 결과", user([{"type": "tool_result", "tool_use_id": "t", "content": "ok"}], T0 + 3), False),
            ("시스템 알림", user("<system-reminder>알림</system-reminder>", T0 + 4), False),
            ("세션을 띄울 때 붙여 넣은 역할 글", user("<pasted_content id=\"1\">역할: 기능 코디네이터</pasted_content>", T0 + 5), False),
            ("작업자 메시지 도착 알림", user("You have 1 orchestration message. Run `orca orchestration check --run r`.", T0 + 6), False),
            ("답 전달기의 입력창 알림", user("Slack 답 도착: bd show lrm-94k", T0 + 7), False),
            ("메타 줄", user("내부 기록", T0 + 8, isMeta=True), False),
            ("하위 에이전트 줄", user("하위 지시", T0 + 9, isSidechain=True), False),
            ("코디네이터가 쓴 글", {"type": "assistant", "timestamp": iso(T0 + 10), "message": {"role": "assistant", "content": [{"type": "text", "text": "승인"}]}}, False),
        ]
        self.write(*[rec for _, rec, _ in cases])
        want = [(rec["attachment"]["prompt"] if rec["type"] == "attachment" else rec["message"]["content"]) for _, rec, keep in cases if keep]
        self.assertEqual(self.typed(), want)

    def test_since_and_order_across_session_files(self):
        self.write(user("둘째", T0 + 20), name="b.jsonl")
        self.write(user("첫째", T0 + 10), user("셋째", T0 + 30), name="a.jsonl")
        self.assertEqual(self.typed(), ["첫째", "둘째", "셋째"])
        self.assertEqual(self.typed(since=T0 + 15), ["둘째", "셋째"])

    def test_same_text_recorded_twice_is_one(self):
        self.write({"type": "attachment", "timestamp": iso(T0 + 1), "attachment": {"type": "queued_command", "prompt": "승인"}}, user("승인", T0 + 20))
        self.assertEqual(self.typed(), ["승인"])

    def test_no_transcript_means_nothing_typed(self):
        self.assertEqual(said.typed("/w/none", 0.0, dirs=[self.dir]), [])


class TypedReviewTest(TypedTest):
    """코디네이터 창에 직접 친 검수 통과. 완료 검사가 기능 카드를 닫은 뒤(closed_at)에 친 글만 셈"""

    def review(self, rows):
        self.write(*[user(text, T0 + sec) for sec, text in rows])
        epic = {"id": "t-e", "created_at": iso(T0 - 500), "closed_at": iso(T0), "description": f"- 기능 코디네이터 허브: {WS}"}
        return bf.typed_review(epic, typed=lambda ws, since: said.typed(ws, since, dirs=[self.dir]))

    def test_table(self):
        cases = [
            ("'통과'", [(10, "통과")], "통과"),
            ("'통과, PR 올려'(11-19 실제 입력)", [(10, "통과, PR 올려")], "통과, PR 올려"),
            ("'통과 ㄱㄱ'", [(10, "통과 ㄱㄱ")], "통과 ㄱㄱ"),
            ("'검수 통과'·맞장구", [(10, "ㅇㅇ 검수 통과")], "ㅇㅇ 검수 통과"),
            ("여럿이면 가장 최근 것", [(10, "통과"), (20, "토스트는?"), (30, "통과 ㄱㄱ")], "통과 ㄱㄱ"),
            ("완료 검사 전에 친 통과는 세지 않음", [(-10, "통과")], ""),
            ("묻는 글·부정은 통과가 아님", [(10, "통과?"), (20, "통과 못 시킴"), (30, "통과는 보류")], ""),
            ("글 중간의 통과는 세지 않음", [(10, "이거 컴파일은 통과함?")], ""),
            ("'진행해'만으로는 통과가 아님", [(10, "진행해")], ""),
        ]
        for name, rows, want in cases:
            with self.subTest(name):
                self.setUp()
                self.assertEqual(self.review(rows), want)

    def test_needs_the_coordinator_workspace_and_a_closed_card(self):
        self.write(user("통과", T0 + 10))
        typed = lambda ws, since: said.typed(ws, since, dirs=[self.dir])
        self.assertEqual(bf.typed_review({"id": "t-e", "closed_at": iso(T0), "description": "- 목표: x"}, typed=typed), "", "코디네이터 작업 공간을 모름")
        self.assertEqual(bf.typed_review({"id": "t-e", "description": f"- 기능 코디네이터 허브: {WS}"}, typed=typed), "", "아직 닫히지 않은 기능")

    def test_typed_pass_is_not_logged_as_an_instruction(self):
        self.assertTrue(bf.is_control("통과"))
        self.assertFalse(bf.is_control("통과 못 시킴. 버튼 위치 고쳐"), "고칠 점이 붙은 글은 지시로 남김")


if __name__ == "__main__":
    unittest.main()
