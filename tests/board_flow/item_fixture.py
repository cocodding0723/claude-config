"""결정 카드·owner 답 시험 재료. 카드는 보고 대기열(hub-reports.jsonl) 기록 + 항목 질문 이벤트, 답은 그 질문에 단 owner 댓글.
orca 를 부르지 않게 board_flow.item_events 를 바꿔 끼움."""
import json
import os
from unittest import mock

EPIC_ID = "lrm-spn"
ITEM = "item-1"
PLAN_OPTIONS = "1=승인 => 구현으로 간다,2=수정 요청 => 고친다"
REVIEW_OPTIONS = "1=통과 => 반영으로 간다,2=고칠 점 있음 => 고친다"


def card(did, at, options, epic=EPIC_ID, title="t"):
    """올린 결정 카드 한 장(at 초)"""
    return {"did": did, "at": at, "options": options, "card": epic, "title": title}


def answer(card_no, text, actor="owner", follow=False, at=None):
    """card_no 번째 카드(0부터) 질문에 단 답. follow=True 면 그 카드 뒤 번호 없이 이어 물은 질문에 단 답"""
    return {"card": card_no, "text": text, "actor": actor, "follow": follow, "at": at}


def events(cards, answers):
    out, n = [], 0
    for i, c in enumerate(cards):
        out.append({"id": f"q{i}", "kind": "commented", "actor": {"kind": "bot"}, "at": c["at"] * 1000,
                    "data": {"text": f"{c['did']}\n{c['title']}", "ask": {"context": c["did"]}}})
        out.append({"id": f"f{i}", "kind": "commented", "actor": {"kind": "bot"}, "at": c["at"] * 1000 + 1,
                    "data": {"text": "이어서 묻는 질문", "ask": {"context": "x"}}})
    base = max((c["at"] for c in cards), default=0) * 1000 + 10
    for a in answers:
        n += 1
        ask = ("f" if a["follow"] else "q") + str(a["card"])
        out.append({"id": f"a{n}", "kind": "commented", "actor": {"kind": a["actor"]}, "at": a["at"] * 1000 if a["at"] else base + n,
                    "data": {"text": a["text"], "answers": ask}})
    return out


def hub(d, cards, answers=()):
    """d 에 대기열·주제 표를 쓰고, item_events 를 바꿔 끼운 patch 를 돌려줌(with 로 씀)"""
    with open(os.path.join(d, "hub-reports.jsonl"), "w", encoding="utf-8") as f:
        for c in cards:
            f.write(json.dumps({"kind": "decide", "decision_id": c["did"], "at": c["at"], "options": c["options"],
                                "card": c["card"], "text": c["title"]}, ensure_ascii=False) + "\n")
        f.write("깨진 줄\n")
    with open(os.path.join(d, "orca-items.json"), "w", encoding="utf-8") as f:
        json.dump({f"card:{c['card']}": ITEM for c in cards}, f)
    evs = events(cards, list(answers))
    return mock.patch("board_flow.item_events", lambda iid: evs if iid == ITEM else [])
