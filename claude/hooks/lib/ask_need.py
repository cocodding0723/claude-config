#!/usr/bin/env python3
"""오너 질문 필요 검사(경고만, 항목 783 결정2). stdin: 명령 원문. 출력: 경고 hook JSON 한 줄 또는 빈 출력.
대상: `orca bot item set … --ask "질문"`. 질문·선택지가 아래 종류에 하나도 안 걸리면 "진행 후 항목에 보고" 안내.
거부하지 않음(야간 자율 작업 포함). 분해 실패는 통과."""
import json
import re
import shlex
import sys

NEED = {  # 오너 결정이 필요한 종류 → 걸리는 말
    "병합": r"병합|(?<!나)머지|합칠|합치|합쳐|합친|반영|운영 서버|라이브|merge|배포|출시|릴리스|release|푸시|push",
    "외부 전달": r"보내|보낼|보냅|전달|전송|발송|올리|올릴|올려|업로드|upload|제출|심사|Slack|슬랙|공지|게시|공유|메일|(?<![A-Za-z])DM(?![A-Za-z])|팀원|외부|고객|님께",
    "비용": r"비용|결제|구독|구매|요금|유료|계정|한도|크레딧|가격",
    "되돌리기 어려움": r"삭제|제거|덮어쓰|덮어쓸|덮어써|덮어씌|해지|환불|비우|비울|비워|drop|delete|지우|지울|지워|지웁|없앨|없애|폐기|되돌릴 수 없|되돌리기 어려|영구|강제|초기화|마이그레이션|데이터 이전|리베이스|rebase|이력|force|권한|시크릿",
    "취향": r"시안|디자인|색상|색깔|배색|모양|느낌|취향|톤앤|어조|말투|문구|이름|표정|연출|어느 쪽이 좋",
}


def commands(cmd):
    lex = shlex.shlex(cmd.replace("\\\n", " "), posix=True, punctuation_chars=";&|\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    parts, cur = [], []
    for t in lex:
        if t and set(t) <= set(";&|\n"):
            parts.append(cur)
            cur = []
        else:
            cur.append(t)
    return parts + [cur]


def asks(cmd):
    out = []
    try:
        parts = commands(cmd)
    except ValueError:
        return out
    for toks in parts:
        if "item" not in toks or "--ask" not in toks:
            continue
        n = next((toks[i + 3] for i in range(len(toks) - 3) if toks[i:i + 3] == ["bot", "item", "set"]), "?")
        text = " ".join(toks[i + 1] for i, t in enumerate(toks[:-1]) if t in ("--ask", "--option", "--context", "--comment", "--note", "--title", "--description", "--reason", "--text", "--done-means"))
        text = re.sub(r"https?://\S+", " ", text)
        if "$" in text or "`" in text:
            continue
        out.append((n, text))
    return out


def main():
    loose = [n for n, text in asks(sys.stdin.read()) if not any(re.search(p, text, re.I) for p in NEED.values())]
    if not loose:
        return
    kinds = "·".join(NEED)
    nums = ", ".join(loose)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext":
          f"ask-need: 항목 {nums} 의 질문은 오너 결정이 필요한 종류({kinds})에 안 걸림. 되돌리기 쉬운 일이면 "
          f"질문을 거두고(`orca bot item set <n> --status in-progress`) 추천안으로 진행한 뒤 항목에 "
          "'무엇을 왜 골랐나' 를 댓글로 보고. 병합·외부 전달·비용·되돌리기 어려운 일·취향인데 낱말이 안 걸린 것이면 진행하지 말고 그대로 둠"}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
