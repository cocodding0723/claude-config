#!/usr/bin/env python3
"""문서 사이트가 받은 한 줄(확인 완료·병합 승인)을 담당 허브에 전달. 허브를 모르거나 못 보내면 메인 받은 편지함에 남김.

결정 답은 Orca 항목에서 받으므로 여기서 다루지 않음(12-09). 전달 기록·재전달은 두지 않고 결과만 돌려줌(호출자가 감사 로그에 남김).
"""
from __future__ import annotations
import os
import sys
from dataclasses import dataclass
from typing import Callable

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import card_actions as actions  # noqa: E402
import main_inbox  # noqa: E402

DOCSITE = "문서 사이트"
HUB_LINE = "사용자 원문: {body} (출처: {source})"
MAIN_LINE = "[{source}→메인] {body} ({ref})"
MAIN_NOTE = "[{source}→메인 참고] {note}: {body} ({ref})"


@dataclass(frozen=True)
class Outcome:
    """ok: 허브·메인 중 어딘가에 도착. via: hub | main(허브 모름) | proxy(허브 실패, 메인 대리) | unknown(시간 초과) | lost"""
    ok: bool
    via: str
    hub: str = ""
    note: str = ""


def main_sender(hub_dir: str | None = None) -> Callable[[str], bool]:
    """메인 받은 편지함(main.jsonl)에 한 줄 남기는 전송. 메인 터미널 입력창에는 쓰지 않음"""
    return main_inbox.sender("hub_tell", "answer", hub=hub_dir)


class Teller:
    def __init__(self, to_main: Callable[[str], bool] | None = None, deliver: Callable = actions.deliver, source: str = DOCSITE) -> None:
        self.to_main, self.deliver, self.source = to_main or main_sender(), deliver, source

    def tell(self, hub: str, ref: str, body: str) -> Outcome:
        body, src = " ".join(body.split()), self.source
        if not hub:
            ok = self.to_main(MAIN_LINE.format(source=src, body=body, ref=ref))
            return Outcome(ok, "main", "", "" if ok else "메인 전달 실패")
        line = HUB_LINE.format(body=body, source=src)
        status, _tries, codes, _found = self.deliver(hub, line)
        if status == actions.SENT:
            ref_ok = self.to_main(MAIN_NOTE.format(source=src, note=f"{hub} 허브에 직접 전달함", body=body, ref=ref))
            return Outcome(True, "hub", hub, "" if ref_ok else "허브 전달은 됐고 메인 참고 한 줄만 실패")
        if status == actions.UNKNOWN:  # 도착했을 수 있어 다시 보내지 않음
            self.to_main(MAIN_NOTE.format(source=src, note=f"{hub} 허브 전달이 시간 초과로 도착 여부 불명 — 확인 필요", body=body, ref=ref))
            return Outcome(False, "unknown", hub, f"{hub} 허브 전달 시간 초과 — 도착 여부 불명")
        why = ", ".join(dict.fromkeys(codes)) or "코디네이터 터미널 없음"
        stuck = f" · {actions.block_note(hub)}" if status == actions.BLOCKED else ""
        ok = self.to_main(MAIN_LINE.format(source=src, body=f"({hub} 허브에 전달하지 못해 대리 전달: {why}{stuck}) " + line, ref=ref))
        return Outcome(ok, "proxy" if ok else "lost", hub, f"{hub} 허브 전송 실패({why}{stuck})" + ("" if ok else " · 메인 대리 전달도 실패"))
