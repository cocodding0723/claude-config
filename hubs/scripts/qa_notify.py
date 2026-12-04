"""수정 결과 알림 + 코디네이터가 부르는 명령.

명령: qa_notify.py --ticket <키> --summary "<무엇을 왜 고쳤나>" --pr <https URL> [--image <경로>…]
  draft PR 이 열린 뒤 기능 코디네이터가 한 번 부름. 큐(qa/fix-queue.jsonl)에서 티켓 키로 채널·글 ts·제보자를 찾아
  QA 글 스레드와 Jira 에 알리고, 같은 티켓의 수정 허브를 closed 로 기록함(동시 허브 수에서 빠짐).
  같은 (티켓, PR) 재호출은 무시. 토큰은 프로세스가 환경 파일에서 읽고 출력하지 않음.
환경: LRM_HUB_DIR 작업 폴더 · LRM_QA_FIX_POLICY 정책 표 · LRM_QA_CONF 설정 파일(qa_bot 과 같음)
종료 코드: 0 성공(중복 무시 포함), 1 환경 오류(토큰·설정 읽기 실패), 2 인자 오류·큐에 없는 티켓

수정 결과 알림 클래스: QA 글 스레드에 제보자 멘션과 함께 올리고 트래커(Jira·GitHub)에 댓글을 남김.
큐 줄의 chat 이 discord 면 Discord 스레드(channel = 스레드 ID)로, 없으면 Slack(channel·ts)으로 보냄.

알림에 싣는 값은 수정 작업 결과(요약·PR 주소·이미지)와 사유 종류뿐. 제보 본문·내부 경로·토큰은 싣지 않음.
수정 요약은 모델이 쓴 값이라 멘션·링크 문법을 무력화하고 길이를 자름. 이미지는 실제 파일일 때만 올림.
채팅·트래커 실패는 로그(종류만)에 남기고 호출자를 멈추지 않음.
"""
import argparse
import fcntl
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import qa_core  # noqa: E402
import qa_policy  # noqa: E402

KEY_RE = qa_core.KEY_RE
QUEUE, SENT = "fix-queue.jsonl", "notify-log.jsonl"
EXIT_ENV, EXIT_ARG = 1, 2

PR_RE = re.compile(r"^https://[A-Za-z0-9.-]+/[^\s<>|]+$")
NO_IMAGE = "이미지 없음"


def clean(text: str, limit: int) -> str:
    """Slack 멘션·링크 문법(< > &)을 풀어 알림 본문이 멘션을 만들지 못하게 함"""
    t = (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return " ".join(t.split())[:limit]


def plain(text: str, limit: int) -> str:
    """Discord 용: 멘션(@)·마크다운 링크 문법을 무력화해 요약이 멘션·링크를 만들지 못하게 함"""
    t = (text or "").replace("@", "@\u200b").replace("[", "(").replace("]", ")")
    return " ".join(t.split())[:limit]


class Notifier:
    def __init__(self, web, jira, summary_max: int, images_max: int, log, discord=None) -> None:
        """jira: 트래커 계약(qa_core 머리말)을 따르는 아무 트래커. discord: qa_discord.Rest(없으면 Discord 줄은 생략)"""
        self.web, self.jira, self.summary_max, self.images_max, self.log = web, jira, summary_max, images_max, log
        self.discord = discord

    def _discord(self, row: dict) -> bool:
        return row.get("chat") == "discord"

    def done(self, row: dict, summary: str, pr_url: str, images: list) -> None:
        key = row["key"]
        dc = self._discord(row)
        text = (plain if dc else clean)(summary, self.summary_max) or "(요약 없음)"
        pr = pr_url if PR_RE.match(pr_url or "") else ""
        link = (f"[{key}]({pr})" if dc else f"<{pr}|{key}>") if pr else ""
        pr_line = f"수정 PR(draft): {link}" if pr else "PR 링크 없음 — 확인 필요"
        files = [p for p in (images or []) if isinstance(p, str) and os.path.isfile(p)][:self.images_max]
        msg = f"<@{row.get('reporter', '')}> {key} 자동 수정 완료\n{text}\n{pr_line}" + ("" if files else f"\n{NO_IMAGE}")
        self.post(row, msg)
        for i, path in enumerate(files, 1):
            self.upload(row, path, f"수정 화면 {i}")
        self.comment(key, f"자동 수정 완료 — {text}\n" + (f"draft PR: {pr}" if pr else "PR 링크 없음"))

    def started(self, row: dict) -> None:
        """수정 담당(기능 코디네이터)이 열린 시점. 허브 이름·경로는 싣지 않음"""
        self.post(row, f"<@{row.get('reporter', '')}> {row['key']} 수정 담당이 배정됨 — 검수를 거쳐 draft PR 로 알림")
        self.comment(row["key"], "자동 수정 시작 — 수정 담당(기능 코디네이터)이 배정됨. 검수를 거침")

    def failed(self, row: dict, kind: str, note: str = "") -> None:
        """kind: 사유 종류(제한 시간 초과·예외 이름 등). 상세는 호출자가 로그에만 남김. note: 정책 표의 조치 문구(timeout_note)"""
        k = clean(kind, 60) or "알 수 없음"
        tail = f"\n{clean(note, self.summary_max)}" if note else ""
        self.post(row, f"<@{row.get('reporter', '')}> {row['key']} 자동 수정 실패 ({k}) — 사람이 확인 필요{tail}")
        self.comment(row["key"], f"자동 수정 실패 ({k}) — 사람 확인 필요{tail}")

    def excluded(self, row: dict, why: str) -> None:
        w = clean(why, 60)
        self.post(row, f"{row['key']} 자동 수정 대상 아님 ({w}) — 사람 확인 필요")
        self.comment(row["key"], f"자동 수정 대상 아님 ({w}) — 사람 확인 필요")

    def stopped(self, row: dict, why: str, note: str) -> None:
        """상한 정지로 기다리는 티켓 스레드에 알림. note 는 정책 표 문구(stop_note). Jira 댓글은 남기지 않음(착수 전 상태)"""
        self.post(row, f"{row['key']} {clean(note, self.summary_max) or clean(why, 60)}")

    def post(self, row: dict, text: str) -> None:
        if self._discord(row):
            if not (row.get("channel") and self.discord):
                self.log(f"{row['key']} 스레드 알림 생략 — 스레드·Discord 설정 없음")
                return
            try:
                self.discord.call("POST", f"/channels/{row['channel']}/messages",
                                  {"content": text[:2000], "allowed_mentions": {"users": [u for u in [row.get("reporter")] if u]}})
            except Exception as err:
                self.log(f"{row['key']} 스레드 알림 실패 {type(err).__name__}")
            return
        if not (row.get("channel") and row.get("ts")):
            self.log(f"{row['key']} 스레드 알림 생략 — 채널·글 정보 없음")
            return
        try:
            self.web.chat_postMessage(channel=row["channel"], thread_ts=row["ts"], text=text,
                                      blocks=[{"type": "section", "text": {"type": "mrkdwn", "text": text}}])
        except Exception as err:
            self.log(f"{row['key']} 스레드 알림 실패 {type(err).__name__}")

    def upload(self, row: dict, path: str, title: str) -> None:
        if self._discord(row):
            if row.get("channel") and self.discord:
                try:
                    self.discord.upload(row["channel"], path, title)
                except Exception as err:
                    self.log(f"{row['key']} 이미지 올리기 실패 {type(err).__name__}")
            return
        if not (row.get("channel") and row.get("ts")):
            return
        try:
            self.web.files_upload_v2(channel=row["channel"], thread_ts=row["ts"], file=path, title=title)
        except Exception as err:
            self.log(f"{row['key']} 이미지 올리기 실패 {type(err).__name__}")

    def comment(self, key: str, text: str) -> None:
        try:
            self.jira.comment(key, text)
        except Exception as err:
            self.log(f"{key} 트래커 댓글 실패 {type(err).__name__}")


# ---- 명령 ------------------------------------------------------------------


class NotifyError(Exception):
    pass


def load_env(path: str) -> dict:
    """qa_socket.load_env 와 같은 파싱. 그쪽은 slack_sdk 를 import 하므로 복제함"""
    values = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.removeprefix("export ").strip()] = value.strip().strip('"').strip("'")
    return values


def build(root: str, log) -> "Notifier":
    """설정의 chat(slack 기본·discord)에 맞는 환경 파일 토큰으로 채팅·트래커 클라이언트를 만듦. 실패 사유는 종류만 담음(값 없음)"""
    try:
        with open(os.environ.get("LRM_QA_CONF", os.path.join(root, "qa-bot.json")), encoding="utf-8") as f:
            conf = json.load(f)
        discord = conf.get("chat") == "discord"
        env = load_env(os.path.join(root, "discord-bot.env" if discord else "slack-bot.env"))
        pol = qa_policy.Policy(qa_policy.default_path(root))
        limits = (pol.num("summary_max"), pol.num("images_max"))
    except (OSError, ValueError, qa_policy.PolicyError) as err:
        raise NotifyError(f"설정 읽기 실패 {type(err).__name__}") from None
    tracker = qa_core.make_tracker(conf, env)
    if discord:
        if not env.get("DISCORD_BOT_TOKEN"):
            raise NotifyError("DISCORD_BOT_TOKEN 없음")
        import qa_discord
        return Notifier(None, tracker, limits[0], limits[1], log, discord=qa_discord.Rest(env["DISCORD_BOT_TOKEN"]))
    if not env.get("QA_BOT_TOKEN"):
        raise NotifyError("QA_BOT_TOKEN 없음")
    try:
        os.environ.setdefault("SSL_CERT_FILE", "/etc/ssl/cert.pem")
        from slack_sdk import WebClient
    except ImportError:
        raise NotifyError("slack_sdk 없음") from None
    return Notifier(WebClient(token=env["QA_BOT_TOKEN"]), tracker, limits[0], limits[1], log)


def find_row(root: str, key: str) -> dict:
    """큐에서 티켓 키의 항목(마지막 줄 우선). 없으면 빈 dict"""
    found = {}
    try:
        with open(os.path.join(root, "qa", QUEUE), encoding="utf-8") as f:
            for ln in f:
                try:
                    row = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("key") == key:
                    found = row
    except OSError:
        pass
    return found


def first_call(root: str, key: str, pr: str, now: float) -> bool:
    """(티켓, PR) 첫 호출이면 기록하고 True. 보내기 전에 기록해 중복 알림보다 누락 쪽으로 안전하게 둠"""
    d = os.path.join(root, "qa")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, SENT)
    with open(path + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(path, encoding="utf-8") as f:
                seen = {(r.get("key"), r.get("pr")) for r in map(json.loads, f.read().splitlines()) if isinstance(r, dict)}
        except (OSError, ValueError):
            seen = set()
        if (key, pr) in seen:
            return False
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"key": key, "pr": pr, "at": int(now)}, ensure_ascii=False) + "\n")
    return True


def run(root: str, argv: list, factory=build, now: float | None = None) -> int:
    ap = argparse.ArgumentParser(description="수정 완료 알림(QA 스레드·트래커). 환경 변수는 파일 머리말 참고")
    ap.add_argument("--ticket", required=True)
    ap.add_argument("--summary", required=True, help="무엇을 왜 고쳤나(제보 본문 인용 금지)")
    ap.add_argument("--pr", required=True, help="draft PR https 주소")
    ap.add_argument("--image", action="append", default=[], help="전/후 캡처 파일 경로(여러 번 가능)")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return EXIT_ARG if e.code else 0
    err = lambda m: print(f"qa_notify: {m}", file=sys.stderr)  # noqa: E731
    if not KEY_RE.match(a.ticket):
        err("티켓 키 형식 아님")
        return EXIT_ARG
    if not PR_RE.match(a.pr):
        err("--pr 는 https 주소여야 함")
        return EXIT_ARG
    if not a.summary.strip():
        err("--summary 가 비어 있음")
        return EXIT_ARG
    row = find_row(root, a.ticket)
    if not row:
        err("큐에 없는 티켓")
        return EXIT_ARG
    now = now if now is not None else time.time()
    try:
        notifier = factory(root, err)
    except NotifyError as e:
        err(str(e))
        return EXIT_ENV
    if not first_call(root, a.ticket, a.pr, now):
        print(json.dumps({"ticket": a.ticket, "result": "중복 무시"}, ensure_ascii=False))
        return 0
    notifier.done(row, a.summary, a.pr, a.image)
    import qa_fix  # 순환 import 를 피하려 호출 때 불러옴
    qa_fix.close(root, a.ticket, now)  # 알림 시점에 허브 슬롯을 반환. PR 검토 대기는 수정 허브가 하는 일이 아님
    print(json.dumps({"ticket": a.ticket, "result": "알림 보냄", "images": sum(os.path.isfile(p) for p in a.image)}, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    root = os.environ.get("LRM_HUB_DIR") or os.path.expanduser("~/.config/lrm-hubs")
    return run(root, sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    sys.exit(main())
