"""Slack 발송 받는 곳 판정(slack-send-guard.sh 가 부름). stdin: hook JSON.
막는 것(사용자 12-04): 사장님 외 사람에게 가는 DM, 허용 표에 없는 채널의 새 글. 나머지 발송은 그대로 통과.
통과: 사장님 본인 DM, 스레드 답글(orca bot reply 포함), 표의 채널, hub_report.py·slack_notify.sh 의 채널 표 발송.
막힌 글은 내용 해시로 결정 번호 D-SLK<해시>를 만들고 Orca 항목 승인 질문을 올림(approval_request). 승인되면 그 글 1건만 통과,
통과 뒤 사용 기록(slack-send-used.json)에 남겨 같은 승인으로 두 번 못 보냄.
표: hubs/slack_send_allow.tsv(훅과 같은 저장소에서 읽어 표 변경도 병합을 거침). 표를 못 읽으면 사장님 DM 도 모르므로 전부 승인 대상.
출력: deny hook JSON 한 줄, 통과면 빈 출력."""
import hashlib
import json
import os
import re
import sys
import time
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import push_targets as pt  # noqa: E402  따옴표·heredoc 해석 재사용

TABLE = os.environ.get("SLACK_ALLOW_TABLE") or os.path.join(HERE, "..", "..", "..", "hubs", "slack_send_allow.tsv")
USED = "slack-send-used.json"
MCP_PREFIX = "mcp__claude_ai_Slack__"
MCP_SEND = {"slack_send_message", "slack_schedule_message"}  # 초안(send_message_draft)은 사람이 직접 보내므로 제외
ORCA_NAMES = {"orca", "$ORCA_CLI_COMMAND", "${ORCA_CLI_COMMAND}"}
ORCA_SUBS = {"post", "attach", "edit"}
NOTIFY = "slack_notify.sh"
SHELLS = {"bash", "sh", "zsh"}
SKIP = {"env", "command", "exec", "nohup", "time", "builtin", "!", "then", "do", "else"}
ASSIGN = re.compile(r"[A-Za-z_]\w*=")
OPT_VAL = {"--text", "--text-file", "--file", "--at", "--ref", "--environment", "--pairing-code"}
CARD_CTX = {"work": "Slack 발송", "pr": "없음", "yes": "이 글 1건만 보냄", "no": "보내지 않음"}


class Unknown(Exception):
    """받는 곳을 알 수 없음. 승인 대상으로 돌림"""


def load_table():
    """{'owner': {ID·이름…}, 'owner_dm': {D…}, 'channel': {ID·#이름…}}. 못 읽으면 빈 표"""
    t = {"owner": set(), "owner_dm": set(), "channel": set()}
    try:
        with open(TABLE, encoding="utf-8") as f:
            for ln in f:
                c = [x.strip() for x in ln.rstrip("\n").split("\t")]
                if ln.lstrip().startswith("#") or len(c) < 2 or c[0] not in t:
                    continue
                t[c[0]].update(v for v in (c[1], c[2] if len(c) > 2 else "") if v)
    except OSError:
        pass
    t["channel"] |= {"#" + n.lstrip("#") for n in t["channel"] if not re.fullmatch(r"[CGD][A-Z0-9]{6,}", n)}
    return t


def place_of(ref):
    """받는 곳 문자열 → (종류, 값, 스레드 여부). 종류: user|channel|name"""
    ref = ref.strip()
    if ref.startswith("slack:"):
        p = ref.split(":")
        if len(p) < 3:
            raise Unknown(f"Slack ref 형식 오류: {ref}")
        return "channel", p[2], len(p) > 3
    if ref.startswith(("https://", "http://")):
        u = urlparse(ref)
        m = re.match(r"/archives/([A-Z0-9]+)(/p\d+)?", u.path)
        if not m:
            raise Unknown(f"Slack 링크에서 채널을 못 읽음: {ref}")
        return "channel", m.group(1), bool(m.group(2)) or "thread_ts=" in u.query
    if ref.startswith("user:"):
        return "user", ref[5:], False
    if ref.startswith("@"):
        return "user", ref, False
    if ref.startswith("#"):
        return "name", ref, False
    if re.fullmatch(r"[UW][A-Z0-9]{6,}", ref):
        return "user", ref, False
    if re.fullmatch(r"[CGD][A-Z0-9]{6,}", ref):
        return "channel", ref, False
    raise Unknown(f"받는 곳을 해석 못 함: {ref}")


def blocked(kind, val, thread, t, edit=False):
    """막을 사유(빈 문자열 = 통과)"""
    # 사장님 본인: 사용자 ID·이름 또는 사장님 DM 채널이면 늘 통과
    if (kind == "user" and val in t["owner"]) or (kind == "channel" and val in t["owner_dm"]):
        return ""
    if kind == "user":
        return f"사장님 외 사람({val})에게 DM"
    # 다른 사람과의 DM 채널은 스레드 답글이어도 막음: 받는 사람이 사장님이 아님
    if kind == "channel" and val.startswith("D"):
        return f"사장님 DM 이 아닌 DM 채널({val})"
    # 스레드 답글은 새 글이 아니라 통과(사용자 12-04). 고치기(edit)는 받는 사람이 다시 보므로 채널로 판정
    if thread and not edit:
        return ""
    if val in t["channel"]:
        return ""
    return f"허용 채널 표에 없는 채널({val})의 새 글"


def words_after(toks, i):
    """i 다음의 위치 인자들(옵션과 그 값 제외)과 옵션 사전"""
    pos, opts, j = [], {}, i
    while j < len(toks):
        w = toks[j]
        if w in OPT_VAL and j + 1 < len(toks):
            opts[w] = toks[j + 1]; j += 2; continue
        if w.startswith("--"):
            opts[w] = True; j += 1; continue
        pos.append(w); j += 1
    return pos, opts


def bash_sends(cmd, depth=0):
    """명령 속 발송들 → [(받는 곳 해석 결과 또는 Unknown, 본문 열쇠, edit 여부)]"""
    out = []
    if depth > 3:
        return out
    for toks in pt.segments(pt.drop_heredoc(cmd)):
        i = 0
        while i < len(toks) and (ASSIGN.match(toks[i]) or toks[i] in SKIP):
            i += 1
        if i >= len(toks):
            continue
        head = toks[i]
        base = os.path.basename(head)
        if base in SHELLS:
            inner = pt.shell_payload(toks[i:])
            if inner:
                out += bash_sends(inner, depth + 1)
            elif i + 1 < len(toks) and os.path.basename(toks[i + 1]) == NOTIFY:
                out += notify_send(toks[i + 2:])
            continue
        if base == NOTIFY:
            out += notify_send(toks[i + 1:])
            continue
        if (head in ORCA_NAMES or base == "orca") and toks[i + 1:i + 2] == ["slack"] and len(toks) > i + 2 and toks[i + 2] in ORCA_SUBS:
            sub = toks[i + 2]
            pos, opts = words_after(toks, i + 3)
            if "--help" in opts:
                continue
            body = " ".join(str(v) for v in pos[1:]) + str(opts.get("--text", "")) + str(opts.get("--file", ""))
            try:
                if not pos:
                    raise Unknown("받는 곳 인자가 없음(#이름은 따옴표로 감쌀 것)")
                if "$" in pos[0] or "`" in pos[0]:
                    raise Unknown(f"받는 곳이 변수라 판정 못 함: {pos[0]}")
                out.append((place_of(pos[0]), f"{sub}|{pos[0]}|{body}", sub == "edit"))
            except Unknown as e:
                out.append((e, f"{sub}|{' '.join(pos)}|{body}", sub == "edit"))
    return out


def notify_send(args):
    """slack_notify.sh 는 채널 표·스레드 답글로만 보냄. --to-user 만 다른 사람 DM"""
    if "--to-user" in args:
        k = args.index("--to-user")
        uid = args[k + 1] if k + 1 < len(args) else ""
        return [(("user", uid, False), f"notify|{uid}|{' '.join(args)}", False)]
    return []


def mcp_send(name, inp):
    if name not in MCP_SEND:
        return []
    ch = str(inp.get("channel_id") or inp.get("channel") or "")
    key = f"mcp|{ch}|{inp.get('message') or inp.get('text') or ''}"
    try:
        if not ch:
            raise Unknown("channel_id 없음")
        kind, val, _ = place_of(ch)
        return [((kind, val, bool(inp.get("thread_ts"))), key, False)]
    except Unknown as e:
        return [(e, key, False)]


def did_of(key):
    return "D-SLK" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10].upper()


def used_path(hub):
    return os.path.join(hub, USED)


def load_used(hub):
    try:
        with open(used_path(hub), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def mark_used(hub, did):
    d = load_used(hub)
    d[did] = int(time.time())
    try:
        with open(used_path(hub) + ".tmp", "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(used_path(hub) + ".tmp", used_path(hub))
    except OSError:
        pass


def approved_once(did):
    """승인 기록이 있고 아직 안 쓴 결정 번호면 True. 기록을 못 읽으면 False(막음)"""
    try:
        import pr_guard as pg
        hub = pg.hub_dir()
        if did in load_used(hub):
            return False
        if pg.decided(did):
            mark_used(hub, did)
            return True
    except Exception:  # noqa: BLE001 승인 조회 실패는 막는 쪽
        pass
    return False


def request(did, why, cwd):
    """Orca 항목에 승인 질문을 올리고 안내문 반환(실패 시 '')"""
    try:
        import pr_guard as pg
        import approval_request as areq
        scripts = pg.store_module_dir()
        if not scripts:
            return ""
        ctx = dict(CARD_CTX, ws=os.path.basename(cwd or "") or "미상", why=why)
        return areq.request(did, f"Slack 발송 승인: {why}"[:40], why, pg.hub_dir(), scripts, ctx)
    except Exception:  # noqa: BLE001
        return ""


def main():
    try:
        h = json.load(sys.stdin)
    except ValueError:
        return
    tool, inp = h.get("tool_name", ""), h.get("tool_input") or {}
    if tool == "Bash":
        sends = bash_sends(str(inp.get("command") or ""))
    elif tool.startswith(MCP_PREFIX):
        sends = mcp_send(tool[len(MCP_PREFIX):], inp)
    else:
        return
    if not sends:
        return
    t = load_table()
    for place, key, edit in sends:
        why = str(place) if isinstance(place, Unknown) else blocked(*place, t, edit=edit)
        if not why:
            continue
        did = did_of(key)
        if approved_once(did):
            continue
        note = request(did, why, h.get("cwd", ""))
        msg = (f"Slack 발송 차단: {why}. 원인: 사장님 외 사람 DM·허용 표 밖 채널의 새 글은 사장님 승인 1건당 1회만 보냄(사용자 12-04). "
               f"조치: 보낼 글 초안을 작업 항목에 올려 승인받은 뒤 같은 명령을 다시 실행(결정 번호 {did}). "
               f"자주 쓰는 채널이면 hubs/slack_send_allow.tsv 에 행 추가를 사장님께 요청. {note}").strip()
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": msg}}, ensure_ascii=False))
        return


if __name__ == "__main__":
    main()
