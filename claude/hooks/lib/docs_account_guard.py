"""PreToolUse(Claude Docs·Artifact 게시): 세션 claude.ai 계정이 hubs/doc_accounts.tsv 에 없으면 거부.
개인 계정 프로필로 뜬 세션이 개인 계정에 문서를 올리고 회사 계정에서 열리지 않던 사고(12-16 항목 758)."""
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
TABLE = os.environ.get("DOC_ACCOUNTS", os.path.join(HERE, "..", "..", "..", "hubs", "doc_accounts.tsv"))
WRITE = ("batch", "create", "update", "delete")


def account():
    """세션 계정 메일. 못 읽으면 ''"""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~")
    try:
        with open(os.path.join(base, ".claude.json"), encoding="utf-8") as f:
            return str((json.load(f).get("oauthAccount") or {}).get("emailAddress") or "").lower()
    except (OSError, ValueError):
        return ""


def allowed(path=TABLE):
    try:
        with open(path, encoding="utf-8") as f:
            return [l.strip().lower() for l in f if l.strip() and not l.startswith("#")]
    except OSError:
        return []


def ok(mail, rows):
    return bool(mail) and any(mail == r or (r.startswith("@") and mail.endswith(r)) for r in rows)


def is_publish(tool):
    if tool == "Artifact" or tool.startswith("mcp__claude_ai_Claude_Docs__"):
        return tool == "Artifact" or tool.rsplit("__", 1)[-1] in WRITE
    return False


def main():
    try:
        tool = json.load(sys.stdin).get("tool_name") or ""
    except ValueError:
        return
    if not is_publish(tool):
        return
    mail, rows = account(), allowed()
    if ok(mail, rows):
        return
    why = (f"문서 게시 계정 {mail or '확인 불가'} 은 허용 표(hubs/doc_accounts.tsv) 밖 — 회사 계정 프로필 세션에서 게시할 것. "
           "이 세션에서는 문서 원본을 파일로 두고 코디네이터에게 '회사 계정 세션에서 게시 필요'로 넘김")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": why}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
