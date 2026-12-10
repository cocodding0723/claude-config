"""작업 흐름 규칙(board_flow) 시험. 경우는 표 한 줄씩. 작업판·orca 를 부르지 않음(카드·답은 임시 파일과 바꿔 끼운 항목 이벤트).
규칙: 새 흐름을 쓰는 기능(label flow:v1)은 크기를 정해야 하고, 계획 승인 관문은 없음(12-10 삭제)."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "board", "lib"))
import board_flow as bf  # noqa: E402
import item_fixture as fx  # noqa: E402

os.environ.pop("LRM_REPORT_OUTBOX", None)  # 대기열은 시험 폴더 것만

EPIC = {"id": "lrm-spn", "issue_type": "epic", "labels": ["feature:mail", "flow:v1", "size:normal"]}


def epic(*labels, drop=()):
    return {**EPIC, "labels": [x for x in EPIC["labels"] if x not in drop] + list(labels)}


def card(**over):
    return {"id": "lrm-spn.1", "issue_type": "task", "status": "open", "parent": "lrm-spn", **over}


# (설명, 집으려는 카드, 그 기능 카드, 막혀야 하나)
GATE_CASES = [
    ("보통 크기는 바로 구현", card(), epic(), False),
    ("큰 일도 바로 구현", card(), epic("size:large", drop=("size:normal",)), False),
    ("작은 일도 바로 구현", card(), epic("size:small", drop=("size:normal",)), False),
    ("크기를 안 정했으면 접수부터", card(), epic(drop=("size:normal",)), True),
    ("옛 방식 기능(flow:v1 없음)은 막지 않음", card(), epic(drop=("flow:v1",)), False),
    ("기능에 속하지 않은 카드는 막지 않음", card(parent=None), None, False),
    ("기능 카드 자신을 집는 것은 막지 않음(코디네이터가 맡음)", {**EPIC, "status": "open"}, epic(), False),
    ("이미 집은 카드를 다시 집는 것은 막지 않음", card(status="in_progress"), epic(), False),
]

A = fx.answer

INTAKE = "- 목표: 마지막 날 시작해도 결말이 열린다\n- 확인 방법: 마지막 날 세이브로 시작해 그 장면이 열리는 캡처\n- 확인하는 사람: 사용자\n- 작업 종류: 기능\n- 범위 밖: 다른 결말"


def feature(*labels, drop=(), desc=INTAKE):
    return {**epic(*labels, drop=drop), "description": desc}


# (설명, 기능 카드, 옮기려는 단계, 막혀야 하나)
STAGE_CASES = [
    ("접수로 되돌리기는 언제나 됨", feature(desc=""), "intake", False),
    ("목표·확인 방법 없이 이해로 넘어가기", feature(desc="- 범위 밖: 없음"), "understand", True),
    ("확인 방법만 빠짐", feature(desc="- 목표: 결말이 열린다"), "understand", True),
    ("칸 이름만 있고 내용이 빔", feature(desc="- 목표:\n- 확인 방법: "), "understand", True),
    ("접수를 채우면 이해로", feature(), "understand", False),
    ("굵게 쓴 칸 이름·전각 쌍점·붙여 쓴 '확인방법'도 채운 것으로 봄", feature(desc="**목표**: 결말이 열린다\n확인방법：세이브로 시작해 캡처\n**확인하는 사람**: 사용자\n작업종류：버그"), "understand", False),
    ("모르는 작업 종류는 막음", feature(desc="- 목표: 가\n- 확인 방법: 나\n- 확인하는 사람: 사용자\n- 작업 종류: 아무거나"), "understand", True),
    ("크기를 안 정하고 넘어가기", feature(drop=("size:normal",)), "understand", True),
    ("설계로", feature(), "design", False),
    ("보통 크기는 구현으로", feature(), "build", False),
    ("큰 일도 구현으로", feature("size:large", drop=("size:normal",)), "build", False),
    ("큰 일도 검증으로", feature("size:large", drop=("size:normal",)), "verify", False),
    ("작은 일은 접수에서 바로 구현으로", feature("size:small", drop=("size:normal",)), "build", False),
    ("검수 단계는 완료 검사가 옮김(손으로 못 옮김)", feature(), "review", True),
    ("반영 단계도 손으로 못 옮김", feature(), "ship", True),
    ("모르는 단계", feature(), "coding", True),
    ("옛 방식 기능도 단계 표시는 할 수 있고 막지 않음", feature(drop=("flow:v1", "size:normal"), desc=""), "build", False),
]

REVIEW = "D-REVWLRMSPN"
REVIEW_SENT = fx.card(REVIEW, 100, fx.REVIEW_OPTIONS)
REVIEW_AGAIN = fx.card(REVIEW, 200, fx.REVIEW_OPTIONS)

# (설명, 올린 카드들, owner 답들, 통과로 보나)
REVIEW_CASES = [
    ("1번(통과)", [REVIEW_SENT], [A(0, "검수: 통과로 볼까요? → 통과 — 반영으로 간다\n덧붙인 말")], True),
    ("답 없음", [REVIEW_SENT], [], False),
    ("2번(고칠 점 있음)", [REVIEW_SENT], [A(0, "고칠 점 있음")], False),
    ("통과 뒤 고칠 점으로 바꿈(최근 답이 기준)", [REVIEW_SENT], [A(0, "통과"), A(0, "2번")], False),
    ("다시 올린 카드에는 옛 카드의 통과를 쓰지 않음", [REVIEW_SENT, REVIEW_AGAIN], [A(0, "통과")], False),
    ("다시 올린 카드에 통과", [REVIEW_SENT, REVIEW_AGAIN], [A(0, "통과"), A(1, "통과")], True),
    ("owner 가 아닌 답", [REVIEW_SENT], [A(0, "통과", actor="bot")], False),
    ("1번이 '통과'가 아닌 카드는 검수 카드가 아님", [fx.card(REVIEW, 100, "1=승인,2=통과")], [A(0, "1")], False),
]

# 하위 카드에 복사된 기능 표시는 기능 판정에서 무시함. (설명, 카드, 단계 key 또는 None, 크기, 잘못 붙은 표시)
COPIED = ["stage:review", "size:normal", "flow:v1", "review:v1", "kind:fix"]
FEATURE_MARK_CASES = [
    ("기능 카드의 표시는 그대로", epic("stage:review"), "review", "normal", []),
    ("하위 카드의 복사된 표시는 무시", card(labels=COPIED), None, "", COPIED[:4]),
    ("상위 없는 일반 카드도 기능이 아님", card(parent=None, labels=["stage:build", "size:small"]), None, "", ["stage:build", "size:small"]),
    ("표시 없는 하위 카드는 경고 없음", card(labels=["kind:fix"]), None, "", []),
]


class FlowTest(unittest.TestCase):
    def test_child_cards_with_copied_marks_are_not_features(self):
        for name, c, st, size, stray in FEATURE_MARK_CASES:
            with self.subTest(name):
                self.assertEqual(getattr(bf.current(c), "key", None), st)
                self.assertEqual(bf.size_of(c), size)
                self.assertEqual(bf.stray_marks(c), stray)

    def test_copied_flow_mark_on_parent_like_child_does_not_block_claims(self):
        self.assertEqual(bf.claim_block(card(), card(labels=COPIED)), "")

    def test_which_stage_moves_are_blocked(self):
        for name, e, target, want in STAGE_CASES:
            with self.subTest(name):
                self.assertEqual(bool(bf.stage_block(e, target)), want)

    def test_stage_can_be_named_by_number_or_korean(self):
        self.assertEqual([bf.stage(x).key for x in ("3", "구현", "build")], ["build"] * 3)

    def test_which_cards_are_blocked(self):
        for name, c, e, want in GATE_CASES:
            with self.subTest(name):
                self.assertEqual(bool(bf.claim_block(c, e)), want)

    def test_screen_work_needs_baseline_before_claim(self):
        with tempfile.TemporaryDirectory() as d:
            shot = os.path.join(d, "before.png")
            screen = epic("play:화면")
            msg = bf.claim_block(card(), screen)
            self.assertIn("baseline", msg, "baseline 없는 화면 작업은 집기 막힘")
            self.assertEqual(bf.claim_block(card(), epic("play:기능")), "", "다른 종류는 baseline 불필요")
            with open(shot, "wb") as f:
                f.write(b"png")
            with_base = {**screen, "notes": f"evidence:baseline={shot}"}
            self.assertEqual(bf.claim_block(card(), with_base), "")

    def test_block_message_says_what_to_do_next(self):
        self.assertIn("size:", bf.claim_block(card(), epic(drop=("size:normal",))))

    def test_review_decision_id_is_derived_from_the_feature_card(self):
        self.assertEqual(bf.review_id("lrm-spn"), REVIEW)
        long_id = "tutorial-coaching-off-1-2"
        self.assertLessEqual(len(bf.review_id(long_id)) - 2, 16)
        self.assertNotEqual(bf.review_id(long_id), bf.review_id(long_id + "x"))

    def test_what_counts_as_review_pass(self):
        for name, cards, answers, want in REVIEW_CASES:
            with self.subTest(name), tempfile.TemporaryDirectory(prefix="cc-flow-") as d, fx.hub(d, cards, answers):
                self.assertEqual(bf.review_passed(d, REVIEW), want)

    def test_only_marked_features_need_the_review_card(self):
        with tempfile.TemporaryDirectory(prefix="cc-flow-") as d:
            why = bf.review_block(epic(bf.REVIEW_LABEL), d)
            self.assertIn(REVIEW, why)
            self.assertIn("--user-ok-typed", why)
            self.assertEqual(bf.review_block(epic(), d), "")  # 표시 없는 옛 기능은 막지 않음

    def test_stage_names_are_in_order_and_review_keeps_its_old_label(self):
        self.assertEqual([s.key for s in bf.STAGES], ["intake", "understand", "design", "build", "verify", "review", "ship"])
        self.assertEqual(bf.stage("review").label, "stage:review")  # 검수 대기 상한이 이 이름을 셈
        self.assertIsNone(bf.stage("없는 단계"))


if __name__ == "__main__":
    unittest.main()
