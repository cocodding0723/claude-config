"""QA 봇 Discord 채팅 어댑터: /qa 양식 창(5칸) → QA 채널 글 + 스레드 검수 카드 → 검수자 버튼(발급·보완 요청·반려).

흐름 핵심(상태·저장소·수정 큐)은 qa_core, 발급은 트래커 계약(qa_core 머리말)을 그대로 씀.
상호작용 응답은 3초 안에 돌려줘야 해서 handle 은 (즉시 응답, 후속 작업)을 나눠 돌려줌. 수신기(qa_discord_socket)가 응답을 보내고 후속 작업을 실행.
양식 창의 파일 칸(File Upload)으로 받은 이미지·영상은 스레드에 다시 올리고, 발급 때 스레드 첨부를 모아 이슈에 링크함.
심각도는 양식 칸 5개 상한 때문에 /qa 명령 옵션으로 받음.
수신 값은 데이터로만 씀(실행 안 함). 멘션은 allowed_mentions 로 지정한 사용자만 울림.
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import urllib.parse
import urllib.request
import uuid

import qa_core
import qa_policy
from qa_core import BUSY, DONE, MORE, REJECT, WAIT, TrackerError

API = "https://discord.com/api/v10"
TIMEOUT_S = 30
FILE_MAX_BYTES = 15 * 1024 * 1024
# 봇 업로드 상한(부스트 없는 서버 기본 10MB). 넘는 파일은 제보자가 스레드에 직접 올림
UPLOAD_MAX_BYTES = 10 * 1024 * 1024
FILES_MAX = 10
SEVERITIES = ("치명", "높음", "보통", "낮음")
DEFAULT_SEVERITY = "보통"
# 상호작용 응답 종류(Discord API): 4 메시지, 6 버튼 처리 지연 응답, 9 양식 창
MESSAGE, DEFER_UPDATE, MODAL = 4, 6, 9
EPHEMERAL = 64
FORM_RE = re.compile(r"^qa_form:(\d{1,9})(?::(\d))?$")
BUTTON_RE = re.compile(r"^qa:(\d{1,9}):(issue|more|reject|edit)$")
REASON_RE = re.compile(r"^qa_reason:(\d{1,9}):(more|reject)$")
# (custom_id, 라벨, 여러 줄, 필수, 최대 길이). Discord 양식 창은 5칸 상한이라 넷째까지 글, 다섯째는 파일 칸
FIELDS = (("title", "제목", False, True, 100), ("build", "빌드 버전·씬", False, True, 150),
          ("steps", "재현 순서", True, True, 1500), ("result", "기대 결과 vs 실제 결과·기타", True, True, 1500))
FILES_FIELD = "files"


class ApiError(Exception):
    pass


class Rest:
    """봇 토큰 REST 호출. 오류는 종류·코드만(본문에 요청 값이 섞일 수 있음)"""

    def __init__(self, token: str, opener=urllib.request.urlopen) -> None:
        self.token, self.opener = token, opener

    def call(self, method: str, path: str, body=None):
        req = urllib.request.Request(API + path, method=method, data=None if body is None else json.dumps(body).encode())
        req.add_header("Authorization", f"Bot {self.token}")
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "DiscordBot (lrm-hubs qa, 1)")
        try:
            with self.opener(req, timeout=TIMEOUT_S) as res:
                raw = res.read()
        except Exception as err:
            raise ApiError(f"{type(err).__name__} {getattr(err, 'code', '')}".strip()) from None
        return json.loads(raw) if raw else {}

    def upload(self, channel: str, path: str, title: str) -> None:
        """파일 한 개를 글로 올림(multipart, payload_json)"""
        with open(path, "rb") as f:
            self.send_file(channel, os.path.basename(path), f.read(FILE_MAX_BYTES), title)

    def send_file(self, channel: str, name: str, data: bytes, title: str) -> None:
        bnd = uuid.uuid4().hex
        name = name.replace('"', "_").replace("\r", "").replace("\n", "")
        meta = json.dumps({"content": title[:200], "allowed_mentions": {"parse": []}})
        body = (f'--{bnd}\r\nContent-Disposition: form-data; name="payload_json"\r\nContent-Type: application/json\r\n\r\n{meta}\r\n'
                f'--{bnd}\r\nContent-Disposition: form-data; name="files[0]"; filename="{name}"\r\n'
                f"Content-Type: {mimetypes.guess_type(name)[0] or 'application/octet-stream'}\r\n\r\n").encode() + data + f"\r\n--{bnd}--\r\n".encode()
        req = urllib.request.Request(f"{API}/channels/{channel}/messages", method="POST", data=body)
        req.add_header("Authorization", f"Bot {self.token}")
        req.add_header("Content-Type", f"multipart/form-data; boundary={bnd}")
        req.add_header("User-Agent", "DiscordBot (lrm-hubs qa, 1)")
        try:
            with self.opener(req, timeout=TIMEOUT_S) as res:
                res.read()
        except Exception as err:
            raise ApiError(f"{type(err).__name__} {getattr(err, 'code', '')}".strip()) from None

    def fetch(self, url: str) -> bytes:
        """첨부 내려받기. Discord CDN 주소만 허용"""
        if urllib.parse.urlparse(url).hostname not in ("cdn.discordapp.com", "media.discordapp.net"):
            raise ApiError("CDN 주소 아님")
        try:
            req = urllib.request.Request(url)
            req.add_header("User-Agent", "DiscordBot (lrm-hubs qa, 1)")  # 없으면 CDN 이 403
            with self.opener(req, timeout=TIMEOUT_S) as res:
                return res.read(FILE_MAX_BYTES + 1)[:FILE_MAX_BYTES]
        except Exception as err:
            raise ApiError(f"내려받기 {type(err).__name__} {getattr(err, 'code', '')}".strip()) from None


def _say(text: str) -> dict:
    return {"type": MESSAGE, "data": {"content": text, "flags": EPHEMERAL}}


def _modal(custom_id: str, title: str, rows: list) -> dict:
    return {"type": MODAL, "data": {"custom_id": custom_id, "title": title[:45], "components": rows}}


def _text_row(cid: str, label: str, multi: bool, required: bool, limit: int, value: str = "") -> dict:
    el = {"type": 4, "custom_id": cid, "label": label, "style": 2 if multi else 1, "required": required, "max_length": limit}
    if value:
        el["value"] = value[:limit]
    return {"type": 1, "components": [el]}


def _button(cid: str, label: str, style: int) -> dict:
    return {"type": 2, "custom_id": cid, "label": label, "style": style}


def _label(label: str, component: dict, description: str = "") -> dict:
    out = {"type": 18, "label": label[:45], "component": component}
    if description:
        out["description"] = description[:100]
    return out


def _text_label(cid: str, label: str, multi: bool, required: bool, limit: int, value: str = "") -> dict:
    el = {"type": 4, "custom_id": cid, "style": 2 if multi else 1, "required": required, "max_length": limit}
    if value:
        el["value"] = value[:limit]
    return _label(label, el)


def _file_label() -> dict:
    return _label("첨부(이미지·영상)", {"type": 19, "custom_id": FILES_FIELD, "min_values": 0, "max_values": FILES_MAX,
                                    "required": False, "file_types": ["image", "video"]},
                  f"최대 {FILES_MAX}개. {UPLOAD_MAX_BYTES // (1024 * 1024)}MB 넘는 파일은 생성된 스레드에 직접")


def form_values(data: dict) -> dict:
    """양식 제출 값. Label(18) 구조와 옛 Action Row(1) 구조 모두 읽음. 파일 칸은 첨부 ID 목록"""
    out = {}
    for row in data.get("components") or []:
        for c in ([row["component"]] if row.get("component") else row.get("components") or []):
            cid = c.get("custom_id", "")
            if c.get("type") == 19 or "values" in c:
                out[cid] = [str(v) for v in c.get("values") or []]
            else:
                out[cid] = (c.get("value") or "").strip()
    return out


def severity_of(index) -> str:
    try:
        return SEVERITIES[int(index)]
    except (TypeError, ValueError, IndexError):
        return DEFAULT_SEVERITY


class DiscordQa:
    def __init__(self, api, conf: dict, tracker, store: qa_core.Store, reviewer: str, log, policy_path: str | None = None) -> None:
        self.api, self.conf, self.tracker, self.store, self.reviewer, self.log = api, conf, tracker, store, reviewer, log
        self.policy_path = policy_path or qa_policy.default_path(os.path.dirname(store.dir))

    # ---- 수신 분기 ------------------------------------------------------------

    def handle(self, it: dict):
        """(즉시 응답 dict|None, 후속 작업|None)"""
        kind, data = it.get("type"), it.get("data") or {}
        member = it.get("member") or {}
        user = (member.get("user") or it.get("user") or {}).get("id", "")
        if kind == 2 and data.get("name") == "qa":
            opts = {o.get("name"): o.get("value") for o in data.get("options") or []}
            sev = opts.get("심각도") if opts.get("심각도") in SEVERITIES else DEFAULT_SEVERITY
            return self.on_command(it.get("channel_id", ""), user, member.get("roles") or [], sev)
        cid = data.get("custom_id", "")
        if kind == 5:
            m = FORM_RE.match(cid)
            if m:
                values = form_values(data)
                values.setdefault("severity", severity_of(m.group(2)))
                attachments = ((data.get("resolved") or {}).get("attachments") or {})
                files = [attachments[i] for i in values.get(FILES_FIELD) or [] if i in attachments][:FILES_MAX]
                return self.on_form(int(m.group(1)), user, member.get("roles") or [], values, files)
            m = REASON_RE.match(cid)
            if m and user == self.reviewer:
                qid, act, reason = int(m.group(1)), m.group(2), form_values(data).get("reason", "")
                return _say("처리함"), lambda: self.on_reason(qid, act, reason)
            return None, None
        if kind == 3:
            m = BUTTON_RE.match(cid)
            if not m:
                return None, None
            qid, act = int(m.group(1)), m.group(2)
            if act == "edit":
                return self.on_edit(qid, user)
            if user != self.reviewer:
                return _say("검수자만 누를 수 있음"), None
            if act == "issue":
                return {"type": DEFER_UPDATE}, lambda: self.on_issue(qid)
            label = "보완 요청 사유" if act == "more" else "반려 사유"
            return _modal(f"qa_reason:{qid}:{act}", f"QA #{qid}", [_text_row("reason", label, True, True, 1000)]), None
        return None, None

    def allowed(self, roles: list) -> bool:
        role = self.conf.get("team_role", "")
        return not role or role in roles

    # ---- /qa·제출 -------------------------------------------------------------

    def on_command(self, channel: str, user: str, roles: list, severity: str = DEFAULT_SEVERITY):
        if not self.conf.get("channel") or channel != self.conf["channel"]:
            return _say("/qa 는 QA 채널에서만 쓸 수 있음"), None
        if not self.allowed(roles):
            return _say("/qa 는 QA 담당 역할이 있어야 쓸 수 있음 — 서버 관리자에게 역할 요청"), None
        with self.store.edit() as st:
            last = st.get("last_version", "")
        return self.form(0, {"build": last, "severity": severity}), None

    def form(self, qid: int, values: dict) -> dict:
        """심각도는 칸이 아니라 custom_id 끝 번호로 실어 보냄(제출 때 되돌려 받음)"""
        rows = [_text_label(cid, label, multi, req, limit, values.get(cid, "")) for cid, label, multi, req, limit in FIELDS]
        sev = values.get("severity") if values.get("severity") in SEVERITIES else DEFAULT_SEVERITY
        title = f"QA 버그 제보 · 심각도 {sev}" if not qid else f"QA #{qid} 다시 작성"
        return _modal(f"qa_form:{qid}:{SEVERITIES.index(sev)}", title, rows + [_file_label()])

    def on_form(self, qid: int, user: str, roles: list, values: dict, files: list = ()):
        if not self.allowed(roles):
            return _say("QA 담당 역할이 없음"), None
        missing = [label for cid, label, _, req, _ in FIELDS if req and not values.get(cid)]
        if missing:  # 양식 창은 공백만 입력을 막지 않음
            return _say(f"비어 있는 칸: {', '.join(missing)} — /qa 로 다시 작성"), None
        report = {cid: values.get(cid, "") for cid, *_ in FIELDS}
        report["severity"] = values.get("severity") or DEFAULT_SEVERITY
        with self.store.edit() as st:
            st["last_version"] = report["build"]
            item = st["items"].get(str(qid)) if qid else None
            if qid and (not item or item["reporter"] != user or item["status"] != MORE):
                return _say("다시 작성할 수 없는 상태"), None
            if not item:
                qid = st["next"]
                st["next"] += 1
                item = {"reporter": user, "ts": "", "card": "", "thread": ""}
            item.update(report=report, status=WAIT)
            st["items"][str(qid)] = item
        files = list(files)
        tail = f" — 첨부 {len(files)}개를 스레드에 올림" if files else " — 스크린샷·영상은 스레드에 올려 주세요"

        def after():
            self.post(qid)
            self.repost_files(qid, files)
        return _say(f"QA #{qid} 접수{tail}"), after

    def repost_files(self, qid: int, files: list) -> None:
        """양식으로 받은 첨부를 스레드에 다시 올림. 양식 첨부 주소는 임시라 발급 때 쓰려면 스레드에 남겨야 함"""
        th = self.store.get(qid).get("thread")
        if not th or not files:
            return
        big = []
        for a in files:
            name = a.get("filename") or "file"
            if int(a.get("size") or 0) > UPLOAD_MAX_BYTES:
                big.append(name)
                continue
            try:
                data = self.api.fetch(a.get("url", ""))
                self.api.send_file(th, name, data, f"첨부 {name}")
                self.read_media(qid, th, name, a.get("content_type", ""), data)
            except ApiError as err:
                self.log(f"QA #{qid} 첨부 올리기 실패 {err}")
                big.append(name)
        if big:
            self.say(qid, f"용량 초과 — 이 스레드에 직접 올려 주세요: {', '.join(big)[:1500]}")

    def read_media(self, qid: int, th: str, name: str, content_type: str, data: bytes) -> None:
        """영상·음성 첨부의 시각별 화면·받아쓰기를 스레드에 남김. 코디네이터·감독님이 같은 내용을 봄"""
        import qa_media
        what = qa_media.kind(name, content_type)
        if not what:
            return
        out = os.path.join(os.path.dirname(self.store.dir), "qa", "media", th, f"form-{qid}-{re.sub(r'[^A-Za-z0-9._-]', '_', name)[:60]}")
        try:
            body = qa_media.from_bytes(data, name, out, what)
        except Exception as err:  # 분석 실패가 접수를 막지 않음
            self.log(f"QA #{qid} 첨부 분석 실패 {type(err).__name__}")
            return
        body = "\n".join(ln.replace(out + "/", "") for ln in body.splitlines())
        self.say(qid, f"첨부 분석 {name} (프레임 파일: {out})\n{body}"[:1900])

    def summary(self, qid: int, item: dict) -> str:
        r = item["report"]
        return (f"**QA #{qid}** {r['title']}  ·  {item['status']}\n빌드·씬: {r['build']}  ·  우선순위 제안: {self.priority(r)}\n"
                f"제보 <@{item['reporter']}>")

    def post(self, qid: int) -> None:
        item, ch = self.store.get(qid), self.conf["channel"]
        try:
            if item.get("ts"):
                self.api.call("PATCH", f"/channels/{ch}/messages/{item['ts']}", {"content": self.summary(qid, item)})
                self.say(qid, "다시 작성됨 — 검수 대기")
            else:
                msg = self.api.call("POST", f"/channels/{ch}/messages", {"content": self.summary(qid, item), "allowed_mentions": {"parse": []}})
                th = self.api.call("POST", f"/channels/{ch}/messages/{msg['id']}/threads",
                                   {"name": f"QA #{qid} {item['report']['title']}"[:100], "auto_archive_duration": 10080})
                with self.store.edit() as st:
                    st["items"][str(qid)].update(ts=msg["id"], thread=th["id"])
        except (ApiError, KeyError) as err:
            self.log(f"QA #{qid} 채널 글 실패 {type(err).__name__}")
            return
        self.post_card(qid)

    def post_card(self, qid: int) -> None:
        item = self.store.get(qid)
        if not item.get("thread"):
            return
        r = item["report"]
        text = "\n".join([self.summary(qid, item), f"**재현 순서**\n{r['steps']}", f"**기대 vs 실제**\n{r['result']}",
                          f"**심각도**\n{r.get('severity') or '미확인'}",
                          (f"검수 <@{self.reviewer}> · " if self.reviewer else "") + "첨부는 이 스레드에 올리면 발급 때 모음"])[:2000]
        body = {"content": text, "allowed_mentions": {"users": [u for u in (self.reviewer, item["reporter"]) if u]},
                "components": [{"type": 1, "components": [
                    _button(f"qa:{qid}:issue", "발급", 3), _button(f"qa:{qid}:more", "보완 요청", 2), _button(f"qa:{qid}:reject", "반려", 4)]}]}
        try:
            card = self.api.call("POST", f"/channels/{item['thread']}/messages", body)
        except ApiError as err:
            self.log(f"QA #{qid} 검수 카드 실패 {err}")
            return
        with self.store.edit() as st:
            st["items"][str(qid)]["card"] = card.get("id", "")

    # ---- 검수 ----------------------------------------------------------------

    def on_reason(self, qid: int, act: str, reason: str) -> None:
        to = MORE if act == "more" else REJECT
        with self.store.edit() as st:
            item = st["items"].get(str(qid))
            if not item or item["status"] != WAIT:
                return
            item["status"], item["reason"] = to, reason
        if to == MORE:
            self.say(qid, f"<@{item['reporter']}> 보완 요청: {reason}", users=[item["reporter"]],
                     buttons=[_button(f"qa:{qid}:edit", "다시 작성", 1)])
        else:
            self.say(qid, f"반려: {reason}")
        self.close_card(qid, f"{to} — {reason[:200]}")

    def on_edit(self, qid: int, user: str):
        item = self.store.get(qid)
        if not item or item["reporter"] != user or item["status"] != MORE:
            return _say("제보자만, 보완 요청 상태에서만 다시 작성할 수 있음"), None
        return self.form(qid, item["report"]), None

    def on_issue(self, qid: int) -> None:
        with self.store.edit() as st:
            item = st["items"].get(str(qid))
            if not item or item["status"] != WAIT:
                return
            item["status"] = BUSY
        item = self.store.get(qid)
        r = item["report"]
        files = self.thread_files(item)
        try:
            if not self.tracker.ready:
                raise TrackerError("트래커 설정 없음")
            key = self.tracker.create(f"[QA] {r['title']}"[:80], self.description(qid, item, files), self.priority(r))
        except TrackerError as err:
            with self.store.edit() as st:
                st["items"][str(qid)]["status"] = WAIT  # 다시 누를 수 있게 되돌림
            self.log(f"QA #{qid} 발급 실패 {err}")
            self.say(qid, f"⚠️ 발급 실패 ({err}) — 설정 확인 뒤 다시 누르세요")
            return
        failed = 0
        if getattr(self.tracker, "files", True):
            for name, url, _ in files:
                try:
                    self.tracker.attach(key, name, self.api.fetch(url))
                except (ApiError, TrackerError):
                    failed += 1
        with self.store.edit() as st:
            st["items"][str(qid)].update(status=DONE, key=key)
        self.queue_fix(qid, key, item)
        tail = f" (첨부 {failed}개 실패)" if failed else ""
        self.say(qid, f"<@{item['reporter']}> 발급: [{key}]({self.tracker.link(key)}){tail}", users=[item["reporter"]])
        self.close_card(qid, f"발급 {key}{tail}")

    def thread_files(self, item: dict) -> list:
        """스레드에 올라온 첨부 (이름, CDN 주소, 메시지 링크). 최근 100개 글만 봄"""
        th = item.get("thread")
        if not th:
            return []
        try:
            msgs = self.api.call("GET", f"/channels/{th}/messages?limit=100")
        except ApiError as err:
            self.log(f"첨부 목록 실패 {err}")
            return []
        guild = self.conf.get("guild", "")
        out = []
        for m in reversed(msgs if isinstance(msgs, list) else []):
            for a in m.get("attachments") or []:
                if int(a.get("size") or 0) <= FILE_MAX_BYTES:
                    out.append((a.get("filename") or "file", a.get("url", ""), f"https://discord.com/channels/{guild}/{th}/{m.get('id')}"))
        return out

    def priority(self, r: dict) -> str:
        words = (self.conf.get("severities") or {})
        sev = r.get("severity", "")
        for word, prio in words.items():
            if word in sev:
                return prio
        return "Medium"

    def description(self, qid: int, item: dict, files: list) -> str:
        """github-issue 상세 양식(마크다운). 빈 칸은 '미확인'"""
        r = item["report"]
        links = [f"- [{n}]({link})" for n, _, link in files] or ["- 첨부 없음"]
        return "\n".join([
            "## 요약", f"- {r['title']}", "", "## 현상", r["result"] or "미확인", "",
            "## 재현", r["steps"] or "미확인", "", "## 기대/실제", r["result"] or "미확인", "",
            "## 영향", f"- 심각도: {r.get('severity') or '미확인'}", "",
            "## 환경", f"- 빌드·씬: {r['build'] or '미확인'}", "",
            "## 근거", *links, "", "## 관련", f"- Discord QA #{qid} 제보 (제보자 Discord ID {item['reporter']})", "",
            "## 완료 기준", "- [ ] 재현 순서대로 했을 때 기대 결과가 나온다",
        ])

    def queue_fix(self, qid: int, key: str, item: dict) -> None:
        build = item["report"]["build"]

        def hits(pol):
            return [f"영역 {a}" for a in pol.items("exclude_area") if a and a in build]
        row = {"chat": "discord", "symptoms": [], "area": build, "screen": "", "reporter": item["reporter"],
               "qid": qid, "ts": item.get("ts", ""), "channel": item.get("thread", "")}
        qa_core.queue_fix(self.store, self.tracker, self.policy_path, key, row, hits, lambda m: self.log(f"QA #{qid} {m}"))

    # ---- 회신 ----------------------------------------------------------------

    def say(self, qid: int, text: str, users=None, buttons=None) -> None:
        th = self.store.get(qid).get("thread")
        if not th:
            return
        body = {"content": text[:2000], "allowed_mentions": {"users": list(users or [])}}
        if buttons:
            body["components"] = [{"type": 1, "components": buttons}]
        try:
            self.api.call("POST", f"/channels/{th}/messages", body)
        except ApiError as err:
            self.log(f"QA #{qid} 회신 실패 {err}")
        item = self.store.get(qid)
        if item.get("ts"):
            try:
                self.api.call("PATCH", f"/channels/{self.conf['channel']}/messages/{item['ts']}", {"content": self.summary(qid, item)})
            except ApiError:
                pass

    def close_card(self, qid: int, line: str) -> None:
        item = self.store.get(qid)
        if not (item.get("card") and item.get("thread")):
            return
        try:  # 버튼을 지워 다시 누를 수 없게 함
            self.api.call("PATCH", f"/channels/{item['thread']}/messages/{item['card']}",
                          {"content": f"{self.summary(qid, item)}\n✅ {line}", "components": []})
        except ApiError as err:
            self.log(f"QA #{qid} 카드 갱신 실패 {err}")


def load(root: str, env: dict, api, log, run=None):
    """설정이 없거나 QA_CHANNEL 이 비면 None(봇 꺼짐). 검수자는 DISCORD_USER_ID. ID 는 환경 파일에서만"""
    path = os.environ.get("LRM_QA_CONF", os.path.join(root, "qa-bot.json"))
    try:
        with open(path, encoding="utf-8") as f:
            conf = json.load(f)
    except (OSError, ValueError):
        return None
    conf.update(channel=env.get("QA_CHANNEL", ""), guild=env.get("DISCORD_GUILD_ID", ""), team_role=env.get("QA_ROLE_ID", ""))
    if not conf["channel"]:
        log("QA 봇 꺼짐 — 환경 파일에 QA_CHANNEL 없음")
        return None
    return DiscordQa(api, conf, qa_core.make_tracker(conf, env, run=run), qa_core.Store(root), env.get("DISCORD_USER_ID", ""), log)
