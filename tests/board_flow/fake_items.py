#!/usr/bin/env python3
"""셸 시험용 결정 카드·owner 답 재료와 가짜 orca.
  fake_items.py card <허브 폴더> <결정 번호> <올린 시각(초)> <1번 선택지> [2번 선택지]
      보고 대기열(hub-reports.jsonl)에 결정 카드 기록, 주제 표(orca-items.json)에 card:<결정 번호> → 항목 <결정 번호>, 항목에 질문 이벤트
  fake_items.py ask <허브 폴더> <결정 번호> <시각(초)>
      대기열에 이미 있는 카드를 항목 질문으로만 올림(주제는 그 기록의 card 칸)
  fake_items.py reply <허브 폴더> <결정 번호> <owner|bot> <답 글>
      그 번호의 가장 최근 질문에 단 답
  ORCA_BIN=fake_items.py 로 두면 `bot item show <항목> --json` 에 <허브 폴더>/items/<항목>.json 을 돌려줌(허브 폴더는 LRM_HUB_DIR)"""
import json
import os
import sys


def items(hub, iid):
    path = os.path.join(hub, "items", f"{iid}.json")
    try:
        with open(path, encoding="utf-8") as f:
            return path, json.load(f)
    except (OSError, ValueError):
        return path, {"result": {"events": []}}


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def card(hub, did, at, first, second="고칠 점 있음"):
    with open(os.path.join(hub, "hub-reports.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "decide", "decision_id": did, "at": float(at), "card": did, "text": "t",
                            "options": f"1={first},2={second}"}, ensure_ascii=False) + "\n")
    ask(hub, did, at)


def ask(hub, did, at):
    """대기열에 이미 있는 카드(보고 도구가 쓴 것)를 항목 질문으로 올림. 항목 주제는 대기열 기록의 card 칸"""
    cards = [json.loads(l) for l in open(os.path.join(hub, "hub-reports.jsonl"), encoding="utf-8") if l.strip()]
    rec = next((r for r in reversed(cards) if r.get("decision_id") == did), {})
    # board_flow.item_id 와 같은 순서(card → task → hub)
    topic = (f"card:{rec['card']}" if rec.get("card") else f"task:{rec['task']}" if rec.get("task") and rec["task"] != "없음"
             else f"hub:{rec.get('hub', '')}")
    maps = os.path.join(hub, "orca-items.json")
    try:
        with open(maps, encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        m = {}
    m[topic] = did
    save(maps, m)
    path, data = items(hub, did)
    evs = data["result"]["events"]
    evs.append({"id": f"e{len(evs)}", "kind": "commented", "actor": {"kind": "bot"}, "at": float(at) * 1000,
                "data": {"text": f"{did}\nt", "ask": {"context": did}}})
    save(path, data)


def reply(hub, did, actor, text):
    path, data = items(hub, did)
    evs = data["result"]["events"]
    ask = next(e for e in reversed(evs) if (e.get("data") or {}).get("ask"))
    at = max(float(e["at"]) for e in evs) + 1
    evs.append({"id": f"e{len(evs)}", "kind": "commented", "actor": {"kind": actor}, "at": at,
                "data": {"text": text, "answers": ask["id"]}})
    save(path, data)


def main(argv):
    if argv[:3] == ["bot", "item", "show"]:
        hub = os.environ.get("LRM_HUB_DIR", "")
        path = os.path.join(hub, "items", f"{argv[3]}.json")
        if not os.path.isfile(path):
            return 1
        print(open(path, encoding="utf-8").read())
        return 0
    if argv and argv[0] == "card":
        card(*argv[1:])
        return 0
    if argv and argv[0] == "ask":
        ask(*argv[1:])
        return 0
    if argv and argv[0] == "reply":
        reply(*argv[1:])
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
