#!/usr/bin/env python3
"""Sentry 새 오류 실행기: 미해결 이슈 중 처음 본 것만 GitHub 이슈 발급 → Discord 채널 글·스레드 → Sentry 전용 수정 큐 → qa_fix.py 1회차.

1회 실행(--once). 주기 실행은 launchd 가 맡음. 모드는 정책 표의 mode: off | dry | on. 값이 없거나 이상하면 off.
  off  아무것도 안 함(Sentry 도 읽지 않음).
  dry  Sentry 만 읽고 '보냈다면'(would_send)을 기록. GitHub·Discord·큐·qa_fix 는 건드리지 않음. dry 기록은 on 을 막지 않음.
  on   발급 → 알림 → 큐 → qa_fix.py(LRM_HUB_DIR=작업 폴더, LRM_QA_FIX_POLICY=같은 정책 표, LRM_QA_CONF=알림 설정). qa_fix 의 모드는 작업 폴더의 qa-fix.mode.
첫 실행은 지금 있는 이슈를 기준점으로만 기록하고 끝냄. 이후 처음 본 이슈라도 기준점 전에 생긴 것은 기준점으로 기록만 함.
중복 차단: Sentry 이슈 ID 별 진행 단계를 상태 파일에 남기고, 발급 전 GitHub 본문 표식(sentry-issue:<ID>)을 검색함(상태 파일 유실 대비).
중간 실패는 그 단계에서 멈추고 다음 실행이 남은 단계만 이음(발급을 되풀이하지 않음).
수준(levels)·환경(environments)이 안 맞으면 filtered 로 기록만 함. 하루 상한(daily_max)은 새 발급(dry 는 would_send)만 셈.
정책 값(전송·조직·프로젝트·수준·환경·채널·상한·제목 길이·저장소·label·알림 설정)은 정책 표 한 곳.
알림 자리(channel)가 채널이면 오류마다 스레드, 스레드(종류 11·12)면 그 안에 오류별 메시지를 쓰고 링크·진행을 그 메시지 답글로 이음(큐 줄 reply).
슬롯 반납: on 회차마다 qa_fix 가 started 로 쥔 이 실행기 티켓의 GitHub 이슈가 닫혔으면 qa_fix.py --close 를 같은 환경으로 실행.
Discord 글·스레드 이름에 넣는 Sentry 값은 멘션·링크·마크다운·URL 자동 임베드를 무력화함.
Sentry 읽기 전송은 정책 표 sentry_transport: cli(기본, 인증된 sentry CLI. 토큰 파일을 열지 않음) | token(환경 파일의 토큰). 토큰은 출력·기록하지 않음.
push·PR 생성은 하지 않음. qa_fix 가 여는 수정 작업의 승인 조건은 정책 표 문구(goal_tpl·out_tpl)가 정함.

환경: LRM_SENTRY_DIR 작업 폴더(기본 ~/.config/lrm-hubs/sentry) · LRM_SENTRY_POLICY 정책 표(기본 작업 폴더의 sentry-autofix.tsv)
      LRM_SENTRY_AUTH Sentry 토큰 파일(token 전송만. 기본 ~/.config/lrm-hubs/sentry-auth.env 의 SENTRY_AUTH_TOKEN)
      LRM_DISCORD_ENV Discord 환경 파일(기본 ~/.config/lrm-hubs/discord-bot.env 의 DISCORD_BOT_TOKEN·QA_CHANNEL)
      LRM_QA_CONF qa_fix 알림기가 읽는 QA 봇 설정(정책 표 qa_conf 보다 우선)
      LRM_SENTRY_NOW 현재 시각 epoch 초(시험용)
종료 코드: 0 성공(off·상한 정지·항목 실패 포함), 1 정책 표·토큰·상태 파일 실패, 2 인자 오류
"""
from __future__ import annotations

import argparse
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)  # 링크 설치에서도 같은 폴더 모듈을 찾음
import qa_core  # noqa: E402
import qa_discord  # noqa: E402
import qa_notify  # noqa: E402
import qa_policy  # noqa: E402
import sentry_api  # noqa: E402

OFF, DRY, ON = "off", "dry", "on"
MODES = (OFF, DRY, ON)
POLL_DIR, STATE, LOG = "poll", "state.json", "log.jsonl"
MARKER = "sentry-issue"
FILTERED, WOULD = "filtered", "would_send"
# on 모드 진행 단계. 상태 파일의 stage 는 마지막으로 끝난 단계
ISSUED, POSTED, THREADED, LINKED, QUEUED = "issued", "posted", "threaded", "linked", "queued"
STEPS = (ISSUED, POSTED, THREADED, LINKED, QUEUED)
# Discord API 한도: 글 2000자, 스레드 이름 100자, 자동 보관 분(60·1440·4320·10080 중 하나)
MSG_MAX, NAME_MAX, ARCHIVE_MIN = 2000, 100, 10080
# Discord 채널 종류 중 스레드(공개·비공개). 보고 대상이 스레드면 그 안에 오류별 메시지를 씀
THREAD_TYPES = (11, 12)
# qa_fix 수정 기록(작업 폴더 기준)과 이벤트. started 인데 closed 가 없으면 동시 허브 슬롯을 쥔 상태
FIX_LOG, FIX_STARTED, FIX_CLOSED = os.path.join("qa", "fix-log.jsonl"), "started", "closed"
# Discord 마크다운 기호(굵게·기울임·밑줄·취소선·가림·인용·코드·제목·탈출 문자)와 URL 의 '//' 앞
MD_RE, URL_RE = re.compile(r"([\\*_~|>`#])"), re.compile(r"(?i)\b([a-z][a-z0-9+.-]*):(?=//)")
QA_FIX = os.path.join(HERE, "qa_fix.py")
# qa_fix.make_notifier 가 알림 실패 사유 종류(값 없음)를 이 머리로 stderr 에 씀
NOTIFY_HEAD = "qa_fix: "
CLI, TOKEN = "cli", "token"
# 정책 표에 없을 때의 값. sentry CLI 는 launchd 의 짧은 PATH 에서도 찾도록 절대 경로
OPTIONAL = {"sentry_transport": CLI, "sentry_cli": "~/.local/bin/sentry"}


class SetupError(Exception):
    pass


class Policy:
    """정책 표(qa_fix 정책과 같은 파일). mode 는 먼저 읽고, 나머지 키는 off 가 아닐 때만 해석함"""

    def __init__(self, path: str) -> None:
        self.raw = qa_policy.Policy(path)
        mode = (self.raw.items("mode") or [OFF])[0].lower()
        self.mode = mode if mode in MODES else OFF

    def load(self) -> "Policy":
        r = self.raw
        self.transport, self.cli = (first(r, k) or d for k, d in OPTIONAL.items())
        if self.transport not in (CLI, TOKEN):
            raise qa_policy.PolicyError(f"sentry_transport 값 오류: {self.transport} — {CLI}|{TOKEN}")
        self.api = r.text("sentry_api") if self.transport == TOKEN else first(r, "sentry_api")
        self.org, self.project = r.text("sentry_org"), r.text("sentry_project")
        self.limit, self.lines = r.num("sentry_limit"), r.num("stack_lines")
        self.daily_max, self.fix_timeout_min, self.title_max = r.num("daily_max"), r.num("fix_timeout_min"), r.num("title_max")
        self.levels, self.envs = set(r.items("levels")), set(r.items("environments"))  # 비면 거르지 않음
        self.channel, self.qa_conf = first(r, "channel"), first(r, "qa_conf")
        self.github = {"repo": r.text("github_repo"), "key_prefix": r.text("github_key_prefix"), "labels": r.items("github_label"),
                       "project": first(r, "github_project"), "owner": first(r, "github_owner")}
        return self


def first(raw: qa_policy.Policy, key: str) -> str:
    return (raw.items(key) or [""])[0]


class Chat:
    """Discord 채널 글·스레드(qa_discord.Rest 위). 멘션은 울리지 않음"""

    def __init__(self, api) -> None:
        self.api = api

    def post(self, channel: str, text: str, reply: str = "") -> str:
        """reply: 답글로 이을 메시지 ID(스레드 대상에서 오류별 메시지 기준으로 진행을 남김)"""
        data = {"content": text[:MSG_MAX], "allowed_mentions": {"parse": []}}
        if reply:
            data["message_reference"] = {"message_id": reply, "fail_if_not_exists": False}
        return str(self.api.call("POST", f"/channels/{channel}/messages", data)["id"])

    def is_thread(self, channel: str) -> bool:
        return (self.api.call("GET", f"/channels/{channel}") or {}).get("type") in THREAD_TYPES

    def thread(self, channel: str, msg: str, name: str) -> str:
        return str(self.api.call("POST", f"/channels/{channel}/messages/{msg}/threads",
                                 {"name": name[:NAME_MAX], "auto_archive_duration": ARCHIVE_MIN})["id"])


def run_fix(root: str, policy_path: str, timeout_s: int, conf: str = "") -> dict:
    """qa_fix.py 1회차를 이 작업 폴더·정책 표로 실행. 결과는 qa_fix 의 JSON 요약(실패는 종류만)
    conf: 정책 표 qa_conf. 환경에 LRM_QA_CONF 가 있으면 그쪽이 우선. 없으면 알림기가 작업 폴더 qa-bot.json 을 찾다 실패함
    결과의 notify: stderr 의 알림 실패 사유 종류. 그 밖의 stderr 는 경로가 섞일 수 있어 버림"""
    env = {k: v for k, v in os.environ.items() if k != "LRM_QA_FIX_MODE"}  # QA 봇 모드 파일이 섞이지 않게
    env.update(LRM_HUB_DIR=root, LRM_QA_FIX_POLICY=policy_path)
    if conf and not env.get("LRM_QA_CONF"):
        env["LRM_QA_CONF"] = os.path.expanduser(conf)
    try:
        res = subprocess.run([sys.executable, "-I", QA_FIX], capture_output=True, text=True, timeout=timeout_s, env=env)
    except (OSError, subprocess.TimeoutExpired) as err:
        return {"error": type(err).__name__}
    notify = list(dict.fromkeys(ln[len(NOTIFY_HEAD):] for ln in res.stderr.splitlines() if ln.startswith(NOTIFY_HEAD)))
    for ln in reversed(res.stdout.strip().splitlines()):
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if isinstance(d, dict):
            return {**d, "notify": notify} if notify else d
    return {"error": f"종료 {res.returncode}", **({"notify": notify} if notify else {})}


def run_close(root: str, policy_path: str, key: str, timeout_s: int) -> str:
    """qa_fix.py --close 를 run_fix 와 같은 환경으로 실행. 실패는 종류만, 성공은 ''"""
    env = {k: v for k, v in os.environ.items() if k != "LRM_QA_FIX_MODE"}
    env.update(LRM_HUB_DIR=root, LRM_QA_FIX_POLICY=policy_path)
    try:
        res = subprocess.run([sys.executable, "-I", QA_FIX, "--close", key], capture_output=True, text=True, timeout=timeout_s, env=env)
    except (OSError, subprocess.TimeoutExpired) as err:
        return type(err).__name__
    return "" if res.returncode == 0 else f"종료 {res.returncode}"


@dataclass
class Ports:
    """바깥 호출 주입점. 시험은 가짜로 바꿈"""
    opener: object = None  # token 전송의 Sentry HTTP(urlopen 형식). None 이면 실제 호출
    discord: object = qa_discord.Rest  # 토큰 → call(method, path, body)
    gh: object = None  # gh 실행(qa_github 의 run 형식). None 이면 실제 gh
    fix: object = run_fix
    close: object = run_close


def plain(text: str, limit: int) -> str:
    """Sentry 값(클라이언트가 보낸 데이터)의 멘션·링크 문법을 무력화. GitHub·Discord 모두 @ 로 사람을 부름"""
    return qa_notify.plain(text, limit)


def inert(text: str, limit: int) -> str:
    """Discord 글에 넣는 Sentry 값. plain + URL 자동 링크·임베드를 끊고 마크다운 기호를 \\ 로 탈출"""
    return MD_RE.sub(r"\\\1", URL_RE.sub("\\1:\u200b", plain(text, limit)))


def label(text: str, limit: int) -> str:
    """Discord 스레드 이름. 이름에서는 \\ 가 글자로 보이므로 마크다운 기호를 지움"""
    return " ".join(MD_RE.sub("", URL_RE.sub("\\1:\u200b", plain(text, limit))).split())[:limit]


def fenced(lines: list) -> list:
    """코드 블록 안의 데이터가 블록을 닫지 못하게 백틱을 바꿈"""
    return ["```text", *[str(ln).replace("`", "'") for ln in lines], "```"]


def body(issue: sentry_api.Issue, event: sentry_api.Event, short_max: int) -> str:
    """github-issue 상세 양식. 빈 칸은 '미확인'. 표식 줄은 상태 파일 유실 때 중복 검색에 씀. short_max: 환경·버전 글자 상한"""
    return "\n".join([
        "## 요약", f"- Sentry {issue.short_id} {plain(issue.title, MSG_MAX)}", "",
        "## 현상", f"- 수준: {issue.level or '미확인'} · 발생 위치: {plain(issue.culprit, MSG_MAX) or '미확인'}", *fenced([event.error or "오류 메시지 미확인"]), "",
        "## 재현", "미확인 — Sentry 가 자동 수집한 오류다. 재현 절차는 원인 조사로 찾는다", "",
        "## 기대/실제", "- 기대: 오류 없이 동작한다", "- 실제: 위 오류가 난다", "",
        "## 영향", f"- 발생 {issue.count or '미확인'}회 · 사용자 {issue.users}명", "",
        "## 환경", f"- 환경: {plain(event.environment, short_max) or '미확인'} · 버전: {plain(event.release, short_max) or '미확인'}", "",
        "## 근거", f"- Sentry: {issue.permalink or '미확인'}", f"- 스택 위쪽 {len(event.frames)}줄", *fenced(event.frames or ["스택 없음"]), "",
        "## 추정 원인", "미확인", "",
        "## 관련", f"- {MARKER}:{issue.id}", "",
        "## 완료 기준", "- [ ] 원인을 고치고 관련 시험이 통과한다", "- [ ] 시험 오류·외부 원인이면 고치지 않고 이유를 남긴다",
    ])


def before(first_seen: str, at: float) -> bool:
    """Sentry 시각(ISO 8601)이 at 보다 앞인지. 해석 실패는 새 이슈로 봄(ID 중복 차단이 남아 있음)"""
    try:
        return datetime.datetime.fromisoformat(first_seen.replace("Z", "+00:00")).timestamp() < at
    except ValueError:
        return False


class Round:
    """회차 1번. 상태(state.json)·기록(log.jsonl)은 작업 폴더 poll/ 아래. 잠금으로 겹친 실행을 막음"""

    def __init__(self, root: str, pol: Policy, policy_path: str, now: float, sentry, tracker=None, chat=None, channel: str = "",
                 fix=None, close=None) -> None:
        self.root, self.pol, self.policy_path, self.now = root, pol, policy_path, now
        self.sentry, self.tracker, self.chat, self.channel, self.fix, self.close = sentry, tracker, chat, channel, fix, close
        self.mode, self.dir = pol.mode, os.path.join(root, POLL_DIR)
        self.day = datetime.date.fromtimestamp(now).isoformat()
        self.out = {"mode": self.mode, "items": [], "stopped": ""}

    def run(self) -> dict:
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, "run.lock"), "w") as lk:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                self.out["stopped"] = "다른 실행기가 실행 중"
                return self.out
            self.st = self.load()
            first = "baseline_at" not in self.st
            self.loop()
            if self.mode == ON and self.close and not first:  # 닫힌 이슈의 허브 슬롯을 먼저 돌려받아 새 수정이 막히지 않게
                self.reap()
            if self.mode == ON and self.fix and not first:  # 첫 실행은 기준점 기록만
                res = self.fix(self.root, self.policy_path, self.pol.fix_timeout_min * 60, self.pol.qa_conf)
                self.out["fix"] = res
                self.write("fix", reason=res.get("error") or res.get("stopped") or "", count=len(res.get("items") or []),
                           **({"notify": res["notify"]} if res.get("notify") else {}))
        return self.out

    # ---- 상태·기록 ----

    def load(self) -> dict:
        path = os.path.join(self.dir, STATE)
        try:
            with open(path, encoding="utf-8") as f:
                st = json.load(f)
        except FileNotFoundError:
            return {}
        except ValueError:
            raise OSError(f"상태 파일 해석 실패 — {path} 확인(지우면 기준점부터 다시 잡음)") from None
        if not isinstance(st, dict):
            raise OSError(f"상태 파일 형식 오류 — {path} 확인")
        return st

    def save(self) -> None:
        path = os.path.join(self.dir, STATE)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(self.st, f, ensure_ascii=False, indent=1)
        os.replace(path + ".tmp", path)

    def write(self, event: str, sid: str = "", key: str = "", **kw) -> None:
        row = {"event": event, "sentry": sid, "key": key, "mode": self.mode, "day": self.day, "at": int(self.now), **kw}
        with open(os.path.join(self.dir, LOG), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.out["items"].append({k: v for k, v in row.items() if k in ("event", "sentry", "key", "stage", "reason", "count", "notify") and v != ""})

    def reap(self) -> None:
        """qa_fix 가 started 로 쥔 Sentry 티켓 중 GitHub 이슈가 닫힌 것을 qa_fix.py --close 로 반납. 실패는 다음 회차가 다시 봄"""
        rows = []
        try:
            with open(os.path.join(self.root, FIX_LOG), encoding="utf-8") as f:
                for ln in f:
                    try:
                        rows.append(json.loads(ln))
                    except ValueError:
                        continue
        except FileNotFoundError:
            return
        rows = [r for r in rows if isinstance(r, dict)]
        held = {r.get("key") for r in rows if r.get("event") == FIX_STARTED and r.get("mode") == ON}
        held -= {r.get("key") for r in rows if r.get("event") == FIX_CLOSED}
        ours = {rec["key"]: sid for sid, rec in self.st.get(ON, {}).items() if rec.get("key")}
        for key in sorted(k for k in held if k in ours):
            try:
                closed = self.closed(key)
            except qa_core.TrackerError as err:
                self.write("failed", ours[key], key, stage="reap", reason=str(err))
                continue
            if not closed:
                continue
            why = self.close(self.root, self.policy_path, key, self.pol.fix_timeout_min * 60)
            self.write("failed" if why else "released", ours[key], key, **({"stage": "reap", "reason": why} if why else {}))

    def closed(self, key: str) -> bool:
        """GitHub 이슈가 닫혔는지(qa_github 은 상태 조회가 없어 같은 gh 실행 주입점으로 읽음)"""
        t = self.tracker
        try:
            d = json.loads(t.run(["gh", "issue", "view", t._num(key), "-R", t.conf["repo"], "--json", "state"]) or "{}")
        except ValueError:
            raise qa_core.TrackerError("상태 응답 해석 실패") from None
        return isinstance(d, dict) and str(d.get("state", "")).upper() == "CLOSED"

    # ---- 회차 ----

    def loop(self) -> None:
        try:
            issues = self.sentry.issues()
        except sentry_api.SentryError as err:
            self.out["stopped"] = "Sentry 읽기 실패"
            self.write("failed", stage="list", reason=str(err))
            return
        if "baseline_at" not in self.st:
            self.st = {"baseline_at": int(self.now), "baseline": {i.id: 1 for i in issues}, ON: {}, DRY: {}}
            self.save()
            self.write("baseline", count=len(issues))
            return
        mine = self.st.setdefault(self.mode, {})
        if self.mode == ON:
            for sid, rec in list(mine.items()):
                if rec.get("stage") in STEPS[:-1]:
                    self.advance(sid, rec)
        used = sum(r.get("day") == self.day and r.get("stage") != FILTERED for r in mine.values())
        for issue in reversed(issues):  # 목록은 처음 본 시각 최신순. 상한이 걸리면 먼저 생긴 오류부터 처리
            if issue.id in self.st["baseline"] or issue.id in mine:
                continue
            if before(issue.first_seen, self.st["baseline_at"]):
                self.st["baseline"][issue.id] = 1
                self.save()
                self.write("baseline", issue.id, count=1)
                continue
            event, why = self.check(issue)
            if event is None and not why:
                continue
            if why:
                mine[issue.id] = {"stage": FILTERED, "reason": why, "day": self.day}
                self.save()
                self.write(FILTERED, issue.id, reason=why)
                continue
            if used >= self.pol.daily_max:
                self.out["stopped"] = "하루 상한 도달"
                return
            used += 1
            if self.mode == DRY:
                mine[issue.id] = {"stage": WOULD, "day": self.day}
                self.save()
                self.write(WOULD, issue.id, title=self.title(issue),
                           labels=self.pol.github["labels"], channel=self.pol.channel or "QA_CHANNEL")
            else:
                self.issue(issue, event, mine)

    def check(self, issue: sentry_api.Issue):
        """(최신 이벤트, 거른 사유). 이벤트 읽기 실패는 (None, '') 로 다음 회차에 다시 봄"""
        if self.pol.levels and issue.level not in self.pol.levels:
            return None, f"수준 {issue.level or '없음'}"
        try:
            event = self.sentry.latest(issue.id, self.pol.lines)
        except sentry_api.SentryError as err:
            self.write("failed", issue.id, stage="read", reason=str(err))
            return None, ""
        if self.pol.envs and event.environment not in self.pol.envs:
            return event, f"환경 {event.environment or '없음'}"
        return event, ""

    # ---- on: 발급 → 글 → 스레드 → 링크 → 큐 ----

    def issue(self, issue: sentry_api.Issue, event: sentry_api.Event, mine: dict) -> None:
        """발급 실패는 기록하지 않아 다음 회차가 새 이슈로 다시 시도함(표식 검색이 이중 발급을 막음)"""
        marker = f"{MARKER}:{issue.id}"
        try:
            key = self.find(marker) or self.tracker.create(self.title(issue), body(issue, event, self.pol.title_max), issue.level)
            link = self.tracker.link(key)
        except qa_core.TrackerError as err:
            self.write("failed", issue.id, stage=ISSUED, reason=str(err))
            return
        tmax = self.pol.title_max
        rec = mine[issue.id] = {"stage": ISSUED, "day": self.day, "key": key, "link": link, "short": issue.short_id,
                                "title": plain(issue.title, tmax), "level": issue.level, "release": plain(event.release, tmax)}
        self.save()
        self.write(ISSUED, issue.id, key)
        self.advance(issue.id, rec)

    def title(self, issue: sentry_api.Issue) -> str:
        """GitHub 이슈 제목(정책 표 title_max 로 자름)"""
        return f"[Sentry] {issue.short_id} {plain(issue.title, self.pol.title_max)}"[:self.pol.title_max]

    def find(self, marker: str) -> str:
        """GitHub 본문 표식으로 이미 발급된 이슈 키. 없으면 ''"""
        t = self.tracker
        out = t.run(["gh", "issue", "list", "-R", t.conf["repo"], "--state", "all", "--search", f'"{marker}" in:body',
                     "--json", "number", "--limit", "1"])
        try:
            rows = json.loads(out or "[]")
        except ValueError:
            raise qa_core.TrackerError("검색 응답 해석 실패") from None
        return f"{t.prefix}-{rows[0]['number']}" if rows and isinstance(rows[0], dict) and rows[0].get("number") else ""

    def advance(self, sid: str, rec: dict) -> None:
        """마지막으로 끝난 단계 다음부터 이어 감. 실패하면 그 단계에서 멈추고 다음 회차가 다시 시도"""
        for step in STEPS[STEPS.index(rec["stage"]) + 1:]:
            try:
                self.do(step, sid, rec)
            except (qa_discord.ApiError, qa_core.TrackerError, OSError, KeyError, TypeError) as err:
                reason = str(err) if isinstance(err, (qa_discord.ApiError, qa_core.TrackerError)) else type(err).__name__
                self.write("failed", sid, rec["key"], stage=step, reason=reason)
                return
            rec["stage"] = step
            self.save()
            self.write(step, sid, rec["key"])

    def do(self, step: str, sid: str, rec: dict) -> None:
        tmax = self.pol.title_max
        if step == POSTED:
            rec["channel"] = rec.get("channel") or self.channel
            if "in_thread" not in rec:
                rec["in_thread"] = self.chat.is_thread(rec["channel"])
                self.save()
            short, level, title = (inert(rec[k], tmax) for k in ("short", "level", "title"))
            release = inert(rec.get("release"), tmax) or "버전 미확인"
            rec["msg"] = self.chat.post(rec["channel"], f"🔴 Sentry {short} · {level} · {release}\n{title}")
        elif step == THREADED:
            if rec.get("in_thread"):  # 스레드 안에 스레드를 못 만듦. 그 스레드가 곧 보고 자리
                rec["thread"] = rec["channel"]
            else:
                rec["thread"] = self.chat.thread(rec["channel"], rec["msg"], label(f"Sentry {rec['short']} {rec['title']}", NAME_MAX))
        elif step == LINKED:
            where = f"{rec['short']} 오류 메시지의 답글" if rec.get("in_thread") else "이 스레드"
            self.chat.post(rec["thread"], f"GitHub 이슈 {rec['key']} 발급: {rec['link']}\n수정 작업이 시작되면 진행·결과를 {where}로 남김",
                           rec["msg"] if rec.get("in_thread") else "")
        elif step == QUEUED:
            row = {"key": rec["key"], "chat": "discord", "channel": rec["thread"], "source": "sentry",
                   "sentry": sid, "symptoms": ["sentry"], "area": "sentry", "reporter": "", "at": int(self.now)}
            if rec.get("in_thread"):
                row["reply"] = rec["msg"]  # 스레드 대상: 결과를 오류별 메시지 기준으로 잇는 근거
            qa_core.Store(self.root).enqueue(row)


def read_env(path: str, keys: tuple) -> dict:
    """환경 파일에서 필요한 키만. 값은 돌려주기만 하고 출력하지 않음"""
    try:
        env = qa_notify.load_env(path)
    except OSError:
        raise SetupError(f"환경 파일 읽기 실패 — {path} 확인") from None
    missing = [k for k in keys if not env.get(k)]
    if missing:
        raise SetupError(f"{', '.join(missing)} 없음 — {path} 확인")
    return env


def run(root: str, policy_path: str, auth_path: str, discord_path: str, now: float, ports: Ports = None) -> dict:
    ports = ports or Ports()
    pol = Policy(policy_path)
    if pol.mode == OFF:
        return {"mode": OFF, "items": [], "stopped": ""}
    pol.load()
    if pol.transport == CLI:
        transport = sentry_api.Cli(os.path.expanduser(pol.cli))
    else:
        token = read_env(auth_path, ("SENTRY_AUTH_TOKEN",))["SENTRY_AUTH_TOKEN"]
        try:
            transport = sentry_api.Http(pol.api, token, opener=ports.opener)
        except sentry_api.SentryError as err:
            raise SetupError(f"sentry_api {err}") from None
    sentry = sentry_api.Sentry(transport, pol.org, pol.project, pol.limit)
    if pol.mode == DRY:
        return Round(root, pol, policy_path, now, sentry).run()
    env = read_env(discord_path, ("DISCORD_BOT_TOKEN",))
    channel = pol.channel or env.get("QA_CHANNEL", "")
    if not channel:
        raise SetupError(f"알림 채널 없음 — 정책 표 channel 이나 {discord_path} 의 QA_CHANNEL 확인")
    tracker = qa_core.make_tracker({"tracker": "github", "github": pol.github}, {}, run=ports.gh)
    chat = Chat(ports.discord(env["DISCORD_BOT_TOKEN"]))
    return Round(root, pol, policy_path, now, sentry, tracker, chat, channel, ports.fix, ports.close).run()


def main(argv=None, ports: Ports = None) -> int:
    ap = argparse.ArgumentParser(description="Sentry 새 오류 실행기(정책 표 mode off|dry|on). 환경 변수는 파일 머리말 참고")
    ap.add_argument("--once", action="store_true", help="1회차 실행(주기 실행은 launchd)")
    args = ap.parse_args(argv)
    if not args.once:
        print("sentry_poll: --once 로 실행", file=sys.stderr)
        return 2
    hubs = os.path.expanduser("~/.config/lrm-hubs")
    root = os.environ.get("LRM_SENTRY_DIR") or os.path.join(hubs, "sentry")
    policy = os.environ.get("LRM_SENTRY_POLICY") or os.path.join(root, "sentry-autofix.tsv")
    auth = os.environ.get("LRM_SENTRY_AUTH") or os.path.join(hubs, "sentry-auth.env")
    discord = os.environ.get("LRM_DISCORD_ENV") or os.path.join(hubs, "discord-bot.env")
    now = float(os.environ.get("LRM_SENTRY_NOW") or time.time())
    try:
        res = run(root, policy, auth, discord, now, ports)
    except (qa_policy.PolicyError, SetupError, OSError) as err:
        print(f"sentry_poll 실패: {err}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
