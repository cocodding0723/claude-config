"""QA 봇: /qa 로 버그 제보 창을 열고, 제출분을 검수 대기로 올린 뒤 검수자 버튼(발급·보완 요청·반려)으로 마무리.

흐름: /qa(QA 채널·팀 구성원만) → 창 제출 → QA 채널에 'QA #N 검수 대기' + 검수 채널에 검수 카드
     → 검수자 '발급' = Jira 버그 + 첨부, '보완 요청' = 사유 + 제보자 '다시 작성' 버튼, '반려' = 사유 남기고 닫음.
마무리는 검수자(SLACK_USER_ID)만. 제보자·다른 팀원은 상태를 못 바꿈.
상태: 작업 폴더 qa/state.json(flock). 수신 값은 데이터로만 씀(실행 안 함).
"""
import contextlib
import fcntl
import json
import os
import re
import subprocess
import threading
import urllib.request

import qa_form as form
import qa_jira

REASON_CB = "lrm_qa_reason"
REVIEW_RE = re.compile(r"^lrm_qa:(\d{1,9})$")
EDIT_RE = re.compile(r"^lrm_qa_edit:(\d{1,9})$")
VERSION_TIMEOUT_S = 5
FILE_MAX_BYTES = 15 * 1024 * 1024

WAIT, MORE, DONE, REJECT, BUSY = "검수 대기", "보완 요청", "발급", "반려", "발급 중"


class Store:
    def __init__(self, root: str) -> None:
        self.dir = os.path.join(root, "qa")
        self.path = os.path.join(self.dir, "state.json")

    @contextlib.contextmanager
    def edit(self):
        os.makedirs(self.dir, exist_ok=True)
        with open(self.path + ".lock", "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                with open(self.path, encoding="utf-8") as f:
                    st = json.load(f)
            except (OSError, ValueError):
                st = {"next": 1, "items": {}, "devices": {}, "last_version": ""}
            yield st
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)

    def get(self, qid: int) -> dict:
        with self.edit() as st:
            return dict(st["items"].get(str(qid)) or {})


class QaBot:
    def __init__(self, web, conf: dict, team, jira, store: Store, reviewer: str, bot_token: str, log) -> None:
        self.web, self.conf, self.team, self.jira, self.store = web, conf, team, jira, store
        self.reviewer, self.token, self.log = reviewer, bot_token, log

    # ---- 수신 분기 ------------------------------------------------------------

    def claims(self, req_type: str, payload: dict) -> bool:
        if req_type == "slash_commands":
            return payload.get("command") == "/qa"
        if req_type != "interactive":
            return False
        cb = (payload.get("view") or {}).get("callback_id")
        if payload.get("type") == "view_submission":
            return cb in (form.CALLBACK, REASON_CB)
        bid = ((payload.get("actions") or [{}])[0]).get("block_id", "")
        return bool(REVIEW_RE.match(bid) or EDIT_RE.match(bid))

    def handle(self, req_type: str, payload: dict):
        """(ack 본문|None, 후속 작업|None). 창 검사 오류는 ack 본문으로 바로 돌려줘야 Slack 이 칸 밑에 표시함"""
        if req_type == "slash_commands":
            return None, lambda: self.on_command(payload)
        user = (payload.get("user") or {}).get("id", "")
        if payload.get("type") == "view_submission":
            view = payload["view"]
            if view.get("callback_id") == REASON_CB:
                return (None, lambda: self.on_reason(view)) if user == self.reviewer else (None, None)
            if not self.team.allows(user):
                return None, None
            r = form.parse((view.get("state") or {}).get("values") or {})
            bad = form.errors(r)
            if bad:
                return {"response_action": "errors", "errors": bad}, None
            return None, lambda: self.on_submit(user, r, json.loads(view.get("private_metadata") or "{}"))
        act = (payload.get("actions") or [{}])[0]
        bid, aid = act.get("block_id", ""), act.get("action_id", "")
        m = REVIEW_RE.match(bid)
        if m:
            return None, (lambda: self.on_review(int(m.group(1)), aid, payload)) if user == self.reviewer else None
        m = EDIT_RE.match(bid)
        if m:
            return None, lambda: self.on_edit(int(m.group(1)), user, payload.get("trigger_id", ""))
        return None, None

    # ---- /qa -----------------------------------------------------------------

    def tell(self, channel: str, user: str, text: str) -> None:
        try:
            self.web.chat_postEphemeral(channel=channel, user=user, text=text)
        except Exception as err:
            self.log(f"QA 안내 실패 {type(err).__name__}")

    def on_command(self, p: dict) -> None:
        user, ch = p.get("user_id", ""), p.get("channel_id", "")
        if not self.conf.get("channel") or ch != self.conf["channel"]:
            self.tell(ch, user, "/qa 는 QA 채널에서만 쓸 수 있음")
            return
        if not self.team.allows(user):
            self.tell(ch, user, "/qa 는 연키팀 구성원만 쓸 수 있음 — 필요하면 담당자에게 그룹 추가 요청")
            return
        with self.store.edit() as st:
            device, last = st["devices"].get(user, ""), st.get("last_version", "")
        r = form.Report(version=self.version() or last, device=device)
        self.open_form(p.get("trigger_id", ""), r, 0)

    def open_form(self, trigger: str, r: form.Report, qid: int) -> None:
        try:
            self.web.views_open(trigger_id=trigger, view=form.view(self.conf, r, json.dumps({"qid": qid})))
        except Exception as err:  # trigger 는 3초 안에만 유효. 늦으면 expired_trigger_id
            self.log(f"QA 창 열기 실패 {type(err).__name__}")

    def version(self) -> str:
        cmd = self.conf.get("version_cmd") or ""
        if not cmd:
            return ""
        try:
            out = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=VERSION_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired):
            return ""
        lines = out.stdout.strip().splitlines() if out.returncode == 0 else []
        return lines[0][:form.LINE_MAX] if lines else ""

    # ---- 제출 ----------------------------------------------------------------

    def on_submit(self, user: str, r: form.Report, meta: dict) -> None:
        qid = int(meta.get("qid") or 0)
        with self.store.edit() as st:
            st["devices"][user] = r.device
            st["last_version"] = r.version
            item = st["items"].get(str(qid)) if qid else None
            if item and (item["reporter"] != user or item["status"] != MORE):
                self.log(f"QA #{qid} 다시 작성 무시 — 제보자 아님 또는 보완 요청 상태 아님")
                return
            if item:
                old = form.Report.from_dict(item["report"])
                r.files = old.files + [f for f in r.files if f not in old.files]
            else:
                qid = st["next"]
                st["next"] += 1
                item = {"reporter": user, "ts": "", "card": ""}
            item.update(report=r.to_dict(), status=WAIT)
            st["items"][str(qid)] = item
        self.post_channel(qid, item, resubmit=bool(meta.get("qid")))
        self.post_card(qid, r, user)

    def post_channel(self, qid: int, item: dict, resubmit: bool) -> None:
        r, ch = form.Report.from_dict(item["report"]), self.conf["channel"]
        blocks = form.summary_blocks(self.conf, r, qid, WAIT) + [
            {"type": "context", "elements": [{"type": "mrkdwn", "text": f"제보 <@{item['reporter']}> · 검수 뒤 결과를 이 스레드에 남김"}]}]
        try:
            if item.get("ts"):
                self.web.chat_update(channel=ch, ts=item["ts"], text=f"QA #{qid} {WAIT}", blocks=blocks)
                if resubmit:
                    self.reply(qid, "다시 작성됨 — 검수 대기")
                return
            ts = self.web.chat_postMessage(channel=ch, text=f"QA #{qid} {WAIT}", blocks=blocks).get("ts", "")
        except Exception as err:
            self.log(f"QA #{qid} 채널 글 실패 {type(err).__name__}")
            return
        with self.store.edit() as st:
            st["items"][str(qid)]["ts"] = ts

    def post_card(self, qid: int, r: form.Report, user: str) -> None:
        links = self.file_links(r.files)
        detail = "\n".join([f"*재현 절차*\n{r.steps}", f"*기대 결과*\n{r.expected}", f"*실제 결과*\n{r.actual}"])[:2900]
        btn = lambda text, aid, style=None: {k: v for k, v in {  # noqa: E731
            "type": "button", "action_id": aid, "text": {"type": "plain_text", "text": text}, "style": style}.items() if v}
        blocks = form.summary_blocks(self.conf, r, qid, WAIT) + [
            {"type": "section", "text": {"type": "mrkdwn", "text": detail}},
            {"type": "context", "elements": [{"type": "mrkdwn", "text": f"제보 <@{user}>" + (" · 첨부 " + " ".join(links) if links else "")}]},
            {"type": "actions", "block_id": f"lrm_qa:{qid}", "elements": [
                btn("발급", "issue", "primary"), btn("보완 요청", "more"), btn("반려", "reject", "danger")]}]
        try:
            ts = self.web.chat_postMessage(channel=self.conf["review_channel"], text=f"QA #{qid} 검수", blocks=blocks).get("ts", "")
        except Exception as err:
            self.log(f"QA #{qid} 검수 카드 실패 {type(err).__name__}")
            return
        with self.store.edit() as st:
            st["items"][str(qid)]["card"] = ts

    def file_links(self, ids: list) -> list:
        out = []
        for i, fid in enumerate(ids, 1):
            try:
                link = self.web.files_info(file=fid)["file"].get("permalink", "")
            except Exception:
                link = ""
            out.append(f"<{link}|{i}>" if link else f"{i}(링크 없음)")
        return out

    # ---- 검수 ----------------------------------------------------------------

    def on_review(self, qid: int, aid: str, p: dict) -> None:
        if aid == "issue":
            with self.store.edit() as st:
                item = st["items"].get(str(qid))
                if not item or item["status"] != WAIT:
                    self.log(f"QA #{qid} 발급 무시 — 상태 {item and item['status']}")
                    return
                item["status"] = BUSY
            self.issue(qid)
            return
        if aid in ("more", "reject"):
            label = "보완 요청 사유" if aid == "more" else "반려 사유"
            try:
                self.web.views_open(trigger_id=p.get("trigger_id", ""), view={
                    "type": "modal", "callback_id": REASON_CB, "private_metadata": json.dumps({"qid": qid, "act": aid}),
                    "title": {"type": "plain_text", "text": f"QA #{qid}"}, "submit": {"type": "plain_text", "text": "보내기"},
                    "blocks": [{"type": "input", "block_id": "reason", "label": {"type": "plain_text", "text": label},
                                "element": {"type": "plain_text_input", "action_id": "v", "multiline": True, "max_length": 1000}}]})
            except Exception as err:
                self.log(f"QA #{qid} 사유 창 실패 {type(err).__name__}")

    def on_reason(self, view: dict) -> None:
        meta = json.loads(view.get("private_metadata") or "{}")
        qid, act = int(meta.get("qid") or 0), meta.get("act")
        reason = ((((view.get("state") or {}).get("values") or {}).get("reason") or {}).get("v") or {}).get("value", "").strip()
        to = MORE if act == "more" else REJECT
        with self.store.edit() as st:
            item = st["items"].get(str(qid))
            if not item or item["status"] != WAIT:
                return
            item["status"], item["reason"] = to, reason
        if to == MORE:
            self.reply(qid, f"<@{item['reporter']}> 보완 요청: {reason}", edit_button=True)
        else:
            self.reply(qid, f"반려: {reason}")
        self.close_card(qid, f"{to} — {reason[:200]}")

    def issue(self, qid: int) -> None:
        item = self.store.get(qid)
        r = form.Report.from_dict(item["report"])
        try:
            if not self.jira.ready:
                raise qa_jira.JiraError("Jira 설정 없음(JIRA_EMAIL·JIRA_TOKEN)")
            files = self.download(r.files)
            key = self.jira.create(form.title(r), form.description(self.conf, r, qid, item["reporter"], [n for n, _ in files]),
                                   form.priority(self.conf, r))
        except qa_jira.JiraError as err:
            with self.store.edit() as st:
                st["items"][str(qid)]["status"] = WAIT  # 다시 누를 수 있게 되돌림
            self.log(f"QA #{qid} 발급 실패 {err}")
            self.card_note(qid, f"⚠️ 발급 실패 ({err}) — 설정 확인 뒤 다시 누르세요")
            return
        failed = 0
        for name, data in files:
            try:
                self.jira.attach(key, name, data)
            except qa_jira.JiraError:
                failed += 1
        with self.store.edit() as st:
            st["items"][str(qid)].update(status=DONE, key=key)
        tail = f" (첨부 {failed}개 실패)" if failed else ""
        self.reply(qid, f"<@{item['reporter']}> 발급: <{self.jira.link(key)}|{key}>{tail}")
        self.close_card(qid, f"발급 {key}{tail}")

    def download(self, ids: list) -> list:
        out = []
        for fid in ids:
            try:
                f = self.web.files_info(file=fid)["file"]
                if int(f.get("size") or 0) > FILE_MAX_BYTES:
                    continue
                req = urllib.request.Request(f["url_private_download"], headers={"Authorization": f"Bearer {self.token}"})
                with urllib.request.urlopen(req, timeout=qa_jira.TIMEOUT_S) as res:
                    out.append((f.get("name") or fid, res.read(FILE_MAX_BYTES + 1)[:FILE_MAX_BYTES]))
            except Exception as err:
                self.log(f"QA 첨부 받기 실패 {type(err).__name__}")
        return out

    # ---- 회신 ----------------------------------------------------------------

    def reply(self, qid: int, text: str, edit_button: bool = False) -> None:
        item = self.store.get(qid)
        if not item.get("ts"):
            return
        blocks = [{"type": "section", "text": {"type": "mrkdwn", "text": text}}]
        if edit_button:
            blocks.append({"type": "actions", "block_id": f"lrm_qa_edit:{qid}", "elements": [
                {"type": "button", "action_id": "edit", "style": "primary", "text": {"type": "plain_text", "text": "다시 작성"}}]})
        try:
            self.web.chat_postMessage(channel=self.conf["channel"], thread_ts=item["ts"], text=text, blocks=blocks)
        except Exception as err:
            self.log(f"QA #{qid} 회신 실패 {type(err).__name__}")
        status = item.get("status", "")
        if status != WAIT:
            r = form.Report.from_dict(item["report"])
            try:
                self.web.chat_update(channel=self.conf["channel"], ts=item["ts"], text=f"QA #{qid} {status}",
                                     blocks=form.summary_blocks(self.conf, r, qid, status))
            except Exception:
                pass

    def close_card(self, qid: int, line: str) -> None:
        item = self.store.get(qid)
        if not item.get("card"):
            return
        r = form.Report.from_dict(item["report"])
        blocks = form.summary_blocks(self.conf, r, qid, item["status"]) + [
            {"type": "context", "elements": [{"type": "mrkdwn", "text": f"✅ {line}"}]}]
        try:
            self.web.chat_update(channel=self.conf["review_channel"], ts=item["card"], text=f"QA #{qid} {item['status']}", blocks=blocks)
        except Exception as err:
            self.log(f"QA #{qid} 카드 갱신 실패 {type(err).__name__}")

    def card_note(self, qid: int, text: str) -> None:
        item = self.store.get(qid)
        if item.get("card"):
            try:
                self.web.chat_postMessage(channel=self.conf["review_channel"], thread_ts=item["card"], text=text)
            except Exception:
                pass

    def on_edit(self, qid: int, user: str, trigger: str) -> None:
        item = self.store.get(qid)
        if not item or item["reporter"] != user or item["status"] != MORE:
            return
        self.open_form(trigger, form.Report.from_dict(item["report"]), qid)


def load(root: str, env: dict, web, log):
    """설정 파일이 없거나 QA·검수 채널 환경 변수가 비면 None(봇 비활성). 첨부 내려받기 토큰은 강QA 앱의 QA_BOT_TOKEN, 검수자는 SLACK_USER_ID"""
    import qa_team
    path = os.environ.get("LRM_QA_CONF", os.path.join(root, "qa-bot.json"))
    try:
        with open(path, encoding="utf-8") as f:
            conf = json.load(f)
    except (OSError, ValueError):
        return None
    # ID 는 저장소에 두지 않고 환경 파일에서만 받음. 로그에는 변수 이름만
    names = {"channel": "QA_CHANNEL", "review_channel": "QA_REVIEW_CHANNEL"}
    for key, name in names.items():
        conf[key] = env.get(name, "")
    missing = [name for key, name in names.items() if not conf[key]]
    if missing:
        log("QA 봇 꺼짐 — 환경 파일에 " + ", ".join(missing) + " 없음")
        return None
    jconf = dict(conf.get("jira") or {}, assignee=env.get("JIRA_ASSIGNEE") or (conf.get("jira") or {}).get("assignee", ""))
    jira = qa_jira.Jira(jconf, env.get("JIRA_EMAIL", ""), env.get("JIRA_TOKEN", ""))
    team = qa_team.Team(web, conf.get("team_handle", ""), float(conf.get("team_cache_s", 600)))
    return QaBot(web, conf, team, jira, Store(root), env.get("SLACK_USER_ID", ""), env.get("QA_BOT_TOKEN", ""), log)
