"""봇 항목 대기 사유 형식 검사(12-07). 항목을 Waiting 으로 바꿀 때 사유에 세 칸이 있어야 함:
  조건: PR 병합(#번호)·작업자 종료(ctx_/작업자 id)·시각(HH:MM) 중 하나 / 깨울: 감시·자동화·작업자 id / 마감: 시각·날짜
세 칸이 없으면 무엇을 기다리는지, 누가 깨우는지, 언제 포기하는지 아무도 모름(12-07 대기 항목 점검: 24시간 넘게 멈춘 항목 다수).
CLI: stdin 원본 명령 → 위반이면 hook JSON(deny) 한 줄, 아니면 빈 출력."""
import json
import re
import shlex
import sys

FIELDS = ("조건", "깨울", "마감")
KINDS = re.compile(r"(PR|병합|#\d+|작업자|종료|ctx_|\d{1,2}:\d{2}|시각)", re.I)
FORMAT = "조건: <PR #번호 병합|작업자 ctx_… 종료|HH:MM> · 깨울: <감시·자동화·작업자 id> · 마감: <MM-DD HH:MM>"
NOTE_FLAGS = ("--note", "--reason", "--comment")


def fields(text):
    """사유 글에서 칸 값 {이름: 값}. '이름:' 뒤부터 다음 칸·구분자(·, 줄바꿈, |) 전까지"""
    out = {}
    for name in FIELDS:
        m = re.search(rf"{name}\s*[:：]\s*(.+?)(?=\s*(?:[·|\n]|$|(?:{'|'.join(FIELDS)})\s*[:：]))", text or "")
        if m and m.group(1).strip():
            out[name] = m.group(1).strip()
    return out


def missing(text):
    """빠진 칸 목록. 조건은 종류(PR 병합·작업자 종료·시각)가 드러나야 함"""
    f = fields(text)
    miss = [n for n in FIELDS if n not in f]
    if "조건" in f and not KINDS.search(f["조건"]):
        miss.append("조건 종류(PR 병합·작업자 종료·시각)")
    return miss


def waits(toks):
    """orca bot item set … --status waiting 인지와 사유 글(여러 플래그 합침). 사유를 파일로 주면 None"""
    if toks[:1] != ["orca"] or toks[1:4] != ["bot", "item", "set"]:
        return False, ""
    status, notes, from_file = "", [], False
    for i, t in enumerate(toks):
        val = toks[i + 1] if i + 1 < len(toks) else ""
        if t == "--status":
            status = val
        elif t.startswith("--status="):
            status = t.split("=", 1)[1]
        elif t in NOTE_FLAGS:
            notes.append(val)
        elif any(t.startswith(f + "=") for f in NOTE_FLAGS):
            notes.append(t.split("=", 1)[1])
        elif t in tuple(f + "-file" for f in NOTE_FLAGS):
            from_file = True
    if status != "waiting":
        return False, ""
    return True, None if from_file and not notes else "\n".join(notes)


def check(cmd):
    """위반 사유 또는 None"""
    for part in re.split(r"&&|\|\||;|\n", cmd):
        try:
            toks = shlex.split(part)
        except ValueError:
            continue
        while toks and re.match(r"^[A-Za-z_]\w*=", toks[0]):
            toks = toks[1:]
        hit, note = waits(toks)
        if not hit:
            continue
        if note is None:
            return "대기 사유를 파일로 주면 형식을 확인할 수 없음 — --note 로 직접 적음. 형식: " + FORMAT
        miss = missing(note)
        if miss:
            return (f"Waiting 사유에 {', '.join(miss)} 칸이 없음. 형식: {FORMAT}. "
                    "헬퍼: python3 ~/orca/claude-config/hubs/scripts/orca_item.py wait <항목> --until … --waker … --due …")
    return None


def main():
    why = check(sys.stdin.read())
    if why:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": why}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
