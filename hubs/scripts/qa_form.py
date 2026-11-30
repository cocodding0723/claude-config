"""QA 제보 창: 모달 블록 생성·제출 값 해석·Jira 본문 작성. Slack·Jira 호출 없는 순수 함수.

칸 순서·본문은 jira-issue 스킬의 버그 템플릿을 따름. 선택지(영역·증상·재현율·인게임 화면)는 qa-bot.json 에서 받음.
"""
from dataclasses import asdict, dataclass, field

CALLBACK = "lrm_qa_form"
TEXT_MAX = 2000
LINE_MAX = 150
FILES_MAX = 10
OPTIONS_MAX = 100  # Slack static_select 옵션 상한


@dataclass
class Report:
    area: str = ""
    screen: str = ""  # 인게임 화면 id. 선택 사항
    symptoms: list = field(default_factory=list)  # 증상 id 목록
    summary: str = ""
    steps: str = ""
    rate: str = ""
    expected: str = ""
    actual: str = ""
    version: str = ""
    device: str = ""
    files: list = field(default_factory=list)  # Slack 파일 id

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Report":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


def _opt(text: str, value: str) -> dict:
    return {"text": {"type": "plain_text", "text": text[:75]}, "value": value[:150]}


def _input(bid: str, label: str, element: dict, optional: bool = False) -> dict:
    return {"type": "input", "block_id": bid, "optional": optional,
            "label": {"type": "plain_text", "text": label}, "element": element}


def _text(aid: str, value: str, multiline: bool, hint: str) -> dict:
    el = {"type": "plain_text_input", "action_id": aid, "multiline": multiline,
          "max_length": TEXT_MAX if multiline else LINE_MAX,
          "placeholder": {"type": "plain_text", "text": hint}}
    if value:
        el["initial_value"] = value
    return el


def _select(aid: str, opts: list, value: str, kind: str = "static_select") -> dict:
    el = {"type": kind, "action_id": aid, "options": opts}
    hit = next((o for o in opts if o["value"] == value), None)
    if hit:
        el["initial_option"] = hit
    return el


def _screens(conf: dict) -> list:
    """qa-bot.json 의 screens. 키가 없거나 비면 빈 목록 → 드롭다운 생략"""
    return [s for s in conf.get("screens") or [] if s.get("id") and s.get("label")][:OPTIONS_MAX]


def view(conf: dict, r: Report, meta: str) -> dict:
    """제보 창. r 의 값은 미리 채움(버전 자동값·지난 기기·보완 요청 시 이전 입력)"""
    sym = [_opt(s["label"], s["id"]) for s in conf["symptoms"]]
    checks = {"type": "checkboxes", "action_id": "v", "options": sym}
    picked = [o for o in sym if o["value"] in r.symptoms]
    if picked:
        checks["initial_options"] = picked
    files = {"type": "file_input", "action_id": "v", "max_files": FILES_MAX}
    blocks = [
        _input("area", "영역", _select("v", [_opt(a, a) for a in conf["areas"]], r.area)),
        _input("symptoms", "증상 (여러 개 가능)", checks),
        _input("summary", "현상 (한 줄)", _text("v", r.summary, False, "예: 구매 버튼 눌러도 반응 없음")),
        _input("steps", "재현 절차", _text("v", r.steps, True, "1. 매점 진입\n2. …")),
        _input("rate", "재현율", _select("v", [_opt(x, x) for x in conf["rates"]], r.rate, "radio_buttons")),
        _input("expected", "기대 결과", _text("v", r.expected, True, "원래 이렇게 돼야 함")),
        _input("actual", "실제 결과", _text("v", r.actual, True, "실제로 이렇게 됨")),
        _input("version", "빌드 버전", _text("v", r.version, False, "예: 1.4.2 (312)")),
        _input("device", "기기 / OS", _text("v", r.device, False, "예: 갤럭시 S23 / Android 14"), optional=True),
        _input("files", "첨부 (이미지·영상)", files, optional=True),
    ]
    screens = _screens(conf)
    if screens:
        pick = _input("screen", "인게임 화면", _select("v", [_opt(x["label"], x["id"]) for x in screens], r.screen), optional=True)
        blocks.insert(1, pick)
    return {"type": "modal", "callback_id": CALLBACK, "private_metadata": meta,
            "title": {"type": "plain_text", "text": "QA 버그 제보"},
            "submit": {"type": "plain_text", "text": "제출"},
            "close": {"type": "plain_text", "text": "취소"}, "blocks": blocks}


def parse(values: dict) -> Report:
    def v(bid: str) -> dict:
        return (values.get(bid) or {}).get("v") or {}

    def text(bid: str) -> str:
        return (v(bid).get("value") or "").strip()

    def pick(bid: str) -> str:
        return (v(bid).get("selected_option") or {}).get("value", "")

    return Report(
        area=pick("area"), screen=pick("screen"), symptoms=[o["value"] for o in v("symptoms").get("selected_options") or []],
        summary=" ".join(text("summary").split()), steps=text("steps"), rate=pick("rate"),
        expected=text("expected"), actual=text("actual"), version=text("version"), device=text("device"),
        files=[f.get("id") for f in v("files").get("files") or [] if f.get("id")])


def errors(r: Report) -> dict:
    """필수 칸 검사. Slack 은 input 필수 여부를 막아 주지만 공백만 입력은 통과하므로 다시 봄"""
    need = {"summary": r.summary, "steps": r.steps, "expected": r.expected, "actual": r.actual, "version": r.version}
    out = {k: "비어 있음 — 내용을 적어 주세요" for k, val in need.items() if not val}
    if not r.symptoms:
        out["symptoms"] = "증상을 하나 이상 고르세요"
    return out


def labels(conf: dict, r: Report) -> list:
    names = {s["id"]: s["label"] for s in conf["symptoms"]}
    return [names.get(s, s) for s in r.symptoms]


def screen_label(conf: dict, r: Report) -> str:
    """선택한 화면 이름. 목록에서 빠진 id 는 id 그대로, 미선택은 빈 문자열"""
    names = {s["id"]: s["label"] for s in _screens(conf)}
    return names.get(r.screen, r.screen)


def priority(conf: dict, r: Report) -> str:
    """진행 막힘·재화·튕김·멈춤은 High, 그 외 Medium (jira-issue 우선순위 기준)"""
    high = {s["id"] for s in conf["symptoms"] if s.get("high")}
    return "High" if high & set(r.symptoms) else "Medium"


def title(r: Report) -> str:
    return f"[{r.area}] {r.summary}"[:80]


def description(conf: dict, r: Report, qid: int, reporter: str, file_names: list) -> str:
    """Jira 설명(wiki 마크업, REST v2). 빈 칸은 '미확인'"""
    def bullets(text: str) -> str:
        lines = [x.strip() for x in text.splitlines() if x.strip()]
        return "\n".join(f"* {x}" for x in lines) or "* 미확인"

    sym = ", ".join(labels(conf, r))
    high = priority(conf, r) == "High"
    screen = screen_label(conf, r)
    return "\n".join(([f"발생 화면: {screen}", ""] if screen else []) + [
        "h2. 요약", f"* {r.area}: {r.summary}", "",
        "h2. 현상", f"* {r.summary}", f"* 증상: {sym}", "",
        "h2. 재현 절차", bullets(r.steps), f"* 재현율: {r.rate or '미확인'}", "",
        "h2. 기대 결과", bullets(r.expected), "",
        "h2. 실제 결과", bullets(r.actual), "",
        "h2. 영향", "* 누가: 미확인", f"* 정도: {sym}" + (" (진행·재화·안정성 영향으로 High)" if high else ""), "* 우회 방법: 미확인", "",
        "h2. 환경", f"* 빌드: {r.version or '미확인'}", f"* 기기·OS: {r.device or '미확인'}", "",
        "h2. 근거", bullets("\n".join(file_names)) if file_names else "* 첨부 없음", "",
        "h2. 관련", f"* Slack QA #{qid} 제보 (제보자 {reporter})", "",
        "h2. 완료 기준 (QA 확인 방법)", "* [ ] 재현 절차대로 했을 때 기대 결과가 나온다",
    ])


def summary_blocks(conf: dict, r: Report, qid: int, state: str) -> list:
    """채널·검수 카드에 쓰는 요약 블록"""
    screen = screen_label(conf, r)
    rows = ([f"발생 화면: {screen}"] if screen else []) + [f"*QA #{qid}* {title(r)}  ·  {state}",
            f"증상: {', '.join(labels(conf, r))}  ·  재현율: {r.rate}  ·  우선순위 제안: {priority(conf, r)}",
            f"빌드: {r.version}  ·  기기: {r.device or '미확인'}  ·  첨부 {len(r.files)}개"]
    return [{"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(rows)}}]
