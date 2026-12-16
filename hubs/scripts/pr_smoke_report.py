#!/usr/bin/env python3
"""PR 스모크 5단계(아침 보고): verdicts.json·filed.json 으로 보고 페이지(report/index.html + videos/)를 만들고, 링크가 생기면 3줄 보고를 보냄.

페이지는 claude.ai Artifact 로 게시함. 게시는 Claude 세션의 Artifact 도구만 할 수 있어 두 번에 나눔:
  build  페이지·압축 영상·files.json(Artifact files 인자 그대로) 생성. 출력의 publish 를 07:00 세션이 Artifact 로 게시
  send --url <링크>  hub_report 로 3줄(결과 수·실패 PR·티켓·링크). dry 모드는 문장만 출력
영상은 video_args 로 압축(Artifact 파일 15MB 상한). 페이지는 외부 자원 없이 한 파일, 영상은 상대 경로 videos/.
글은 데이터(PR 제목·로그)를 이스케이프해서 넣음.

사용: pr_smoke_report.py build [--day D] · pr_smoke_report.py send --url URL [--day D]
종료: 0 성공 · 1 정책 표·판정 없음 · 2 인자 오류 · 3 보고 전송 실패
"""
import argparse
import html
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import hub_report  # noqa: E402
import pr_smoke_core as core  # noqa: E402
import qa_policy  # noqa: E402

LABEL = {"pass": "통과", "fail": "실패", "na": "확인 불가", "skip": "건너뜀"}
ROUTE = {"entry": "입구 진입", "explore": "무작위 조작(입구 없음)", "skip": "런타임 변경 없음"}
EXIT_SEND = 3

CSS = """:root{--bg:#f7f7f5;--card:#fff;--ink:#1d1d1b;--mute:#6b6b66;--line:#e3e2dd;--ok:#1f7a4d;--bad:#b42318;--na:#8a6d1d;--skip:#6b6b66}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#151514;--card:#1f1f1d;--ink:#ecebe6;--mute:#a3a29b;--line:#34332f;--ok:#5cc28f;--bad:#f2867c;--na:#e0c06a;--skip:#a3a29b}}
:root[data-theme="dark"]{--bg:#151514;--card:#1f1f1d;--ink:#ecebe6;--mute:#a3a29b;--line:#34332f;--ok:#5cc28f;--bad:#f2867c;--na:#e0c06a;--skip:#a3a29b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Noto Sans KR",sans-serif}
main{max-width:980px;margin:0 auto;padding:24px 16px 64px}h1{font-size:22px;margin:0 0 4px}.sub{color:var(--mute);margin:0 0 20px}
.sum{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:20px}.pill{border:1px solid var(--line);background:var(--card);border-radius:999px;padding:4px 12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;margin:0 0 14px}
.head{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}.head a{color:inherit;font-weight:600;text-decoration:none}.head a:hover{text-decoration:underline}
.v{font-weight:700}.v.pass{color:var(--ok)}.v.fail{color:var(--bad)}.v.na{color:var(--na)}.v.skip{color:var(--skip)}
.meta{color:var(--mute);font-size:13px}.devs{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px;margin-top:12px}
.dev{border-top:1px solid var(--line);padding-top:10px}video{width:100%;max-height:520px;background:#000;border-radius:8px}
pre{white-space:pre-wrap;word-break:break-all;font-size:12px;background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px;max-height:200px;overflow:auto}
ul{margin:6px 0 0;padding-left:20px}.items li{color:var(--mute)}"""


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def missing_text(pol: core.Policy, missing: dict) -> list:
    """빠진 폰마다 (한 줄 문구, 사유)"""
    return [(pol.text("report_missing").format(name=n, lost=m["lost"], total=m["total"]), m["why"]) for n, m in (missing or {}).items()]


def page(pol: core.Policy, day: str, verdicts: list, filed: dict, clips: dict, common: dict = None, missing: dict = None) -> str:
    count = {k: sum(v["verdict"] == k for v in verdicts) for k in LABEL}
    pills = "".join(f'<span class="pill"><span class="v {k}">{LABEL[k]}</span> {count[k]}</span>' for k in LABEL)
    order = {"fail": 0, "na": 1, "pass": 2, "skip": 3}
    cards = []
    for v in sorted(verdicts, key=lambda v: (order[v["verdict"]], v["pr"])):
        f = filed.get(str(v["pr"])) or {}
        ticket = f" · 티켓 {esc(f['key'])}" if f.get("key") else (" · 티켓 발급 안 함(dry)" if f.get("state") == "would_file" else "")
        devs = []
        for d in v["devices"]:
            clip = clips.get((v["pr"], d["device"]))
            media = f'<video controls preload="metadata" src="videos/{esc(clip)}"></video>' if clip else '<p class="meta">영상 없음</p>'
            why = "".join(f"<li>{esc(w)}</li>" for w in d.get("why", []))
            log = f"<pre>{esc(chr(10).join(d.get('excerpt', [])))}</pre>" if d.get("excerpt") else ""
            seed = f" · seed {esc(d['seed'])}" if d.get("seed") and d.get("route") == "explore" else ""
            devs.append(f'<div class="dev"><div><b>{esc(d["device"])}</b> <span class="v {esc(d["verdict"])}">{LABEL.get(d["verdict"], esc(d["verdict"]))}</span>'
                        f'<span class="meta">{seed}</span></div>{media}<ul>{why}</ul>{log}</div>')
        items = "".join(f"<li>{esc(i['text'])} — 확인 불가(조작 안 함)</li>" for i in v.get("items", []))
        items = f'<details><summary class="meta">점검 항목 {len(v.get("items", []))}개</summary><ul class="items">{items}</ul></details>' if items else ""
        devs_html = f'<div class="devs">{"".join(devs)}</div>' if v["verdict"] != "skip" else ""
        cards.append(f'<section class="card"><div class="head"><span class="v {v["verdict"]}">{LABEL[v["verdict"]]}</span>'
                     f'<a href="{esc(v["url"])}">#{v["pr"]} {esc(v["title"])}</a></div>'
                     f'<div class="meta">{esc(v["area"])} · {ROUTE.get(v["route"], esc(v["route"]))}{ticket}</div>{items}{devs_html}</section>')
    shared = "".join(f'<details><summary class="meta">{esc(dev)} 빌드 공통 오류 {len(sigs)}종 — PR 판정에서 뺌</summary>'
                     f'<pre>{esc(chr(10).join(sigs))}</pre></details>' for dev, sigs in (common or {}).items() if sigs)
    shared = f'<section class="card"><b>빌드 공통 오류</b><p class="meta">그 기기의 거의 모든 실행에서 같은 모양으로 나온 오류. 특정 PR 이 아니라 이 빌드 전체 문제일 수 있다.</p>{shared}</section>' if shared else ""
    gone = "".join(f"<li>{esc(text)} — {esc(why)}</li>" for text, why in missing_text(pol, missing))
    gone = f'<section class="card"><ul>{gone}</ul></section>' if gone else ""
    title = esc(pol.text("report_title").format(day=day))
    devices = ", ".join(f"{d.name}({d.serial})" for d in pol.devices)
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{title}</title><style>{CSS}</style></head><body><main><h1>{title}</h1>"
            f'<p class="sub">{esc(pol.text("base"))} 에 그날 병합된 오너 PR · 기기 {esc(devices)}</p><div class="sum">{pills}</div>'
            f'{gone}{shared}{"".join(cards)}</main></body></html>')


def build(root: str, day: str) -> dict:
    pol = core.Policy(core.policy_path(root))
    path = core.day_dir(root, day)
    data = core.read_json(os.path.join(path, "verdicts.json"))
    if not data:
        raise qa_policy.PolicyError(f"verdicts.json 없음 — pr_smoke_judge.py --day {day} 먼저")
    filed = core.read_json(os.path.join(path, "filed.json"), {}) or {}
    out = os.path.join(path, "report")
    clips = {}
    for v in data["verdicts"]:
        for d in v["devices"]:
            src = (d.get("files") or {}).get("video")
            if not src:
                continue
            name = core.clip_name(v["pr"], d["device"])
            if core.compress(pol, os.path.join(core.run_dir(path, v["pr"], d["device"]), src), os.path.join(out, "videos", name)):
                clips[(v["pr"], d["device"])] = name
    index = os.path.join(out, "index.html")
    os.makedirs(out, exist_ok=True)
    with open(index, "w", encoding="utf-8") as f:
        f.write(page(pol, day, data["verdicts"], filed, clips, data.get("common"), data.get("missing")))
    files = {f"videos/{n}": os.path.join(out, "videos", n) for n in sorted(clips.values())}
    core.write_json(os.path.join(out, "files.json"), files)
    return {"day": day, "page": index, "files": files, "title": pol.text("report_title").format(day=day),
            "publish": "Artifact publish file_path=<page> files=<files> (07:00 세션이 게시 뒤 send --url)"}


def lines(pol: core.Policy, day: str, verdicts: list, filed: dict, url: str, missing: dict = None) -> str:
    count = {k: sum(v["verdict"] == k for v in verdicts) for k in LABEL}
    fails = [f"#{v['pr']}" + (f"({filed[str(v['pr'])]['key']})" if (filed.get(str(v["pr"])) or {}).get("key") else "")
             for v in verdicts if v["verdict"] == "fail"]
    head = pol.text("report_head").format(day=day, ok=count["pass"], fail=count["fail"], na=count["na"], skip=count["skip"])
    out = [" · ".join([head] + [text for text, _ in missing_text(pol, missing)]),
           pol.text("report_fail").format(items=", ".join(fails) or "없음"), pol.text("report_link").format(url=url)]
    return "\n".join(out)[:hub_report.MAX_CHARS]


def report_kind(root: str, channel: str) -> str:
    with open(os.path.join(root, "slack-channels.json"), encoding="utf-8") as f:
        kinds = json.load(f).get("kinds") or {}
    kind = next((k for k, v in kinds.items() if v == channel), "")
    if not kind:
        raise qa_policy.PolicyError(f"채널 {channel} 로 가는 보고 종류 없음 — slack-channels.json kinds 확인")
    return kind


def send(root: str, day: str, url: str, mode: str, sender=None) -> dict:
    pol = core.Policy(core.policy_path(root))
    path = core.day_dir(root, day)
    data = core.read_json(os.path.join(path, "verdicts.json"))
    if not data:
        raise qa_policy.PolicyError(f"verdicts.json 없음 — pr_smoke_judge.py --day {day} 먼저")
    text = lines(pol, day, data["verdicts"], core.read_json(os.path.join(path, "filed.json"), {}) or {}, url, data.get("missing"))
    if mode != core.ON:
        return {"day": day, "mode": mode, "report": text, "sent": "dry"}
    (sender or real_sender(root, pol))(text)
    return {"day": day, "mode": mode, "report": text, "sent": "ok"}


def real_sender(root: str, pol: core.Policy):
    kind = report_kind(root, pol.text("report_channel"))

    def go(text):
        subprocess.run([sys.executable, "-I", os.path.join(os.path.dirname(os.path.realpath(__file__)), "hub_report.py"), "add",
                        "--hub", pol.text("report_hub"), "--task", hub_report.NO_TASK, "--kind", kind, "--text", text, "--auto"],
                       check=True, capture_output=True, text=True, timeout=pol.num("report_timeout"))
    return go


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PR 스모크 아침 보고: build(페이지) · send --url(3줄 보고)")
    ap.add_argument("op", choices=["build", "send"])
    ap.add_argument("--day", help="로컬 날짜 YYYY-MM-DD(기본 오늘)")
    ap.add_argument("--url", help="send: 게시한 Artifact 링크")
    a = ap.parse_args(argv)
    root = core.hub_dir()
    day = a.day or core.today()
    if a.op == "send" and not a.url:
        print("인자 오류: send 는 --url 필요(build 페이지를 Artifact 로 게시한 링크)", file=sys.stderr)
        return 2
    try:
        res = build(root, day) if a.op == "build" else send(root, day, a.url, core.mode(root))
    except ValueError as err:
        print(f"인자 오류: {err}", file=sys.stderr)
        return 2
    except subprocess.SubprocessError as err:
        print(f"보고 전송 실패: {type(err).__name__} — hub_report.py 직접 실행으로 원인 확인", file=sys.stderr)
        return EXIT_SEND
    except (qa_policy.PolicyError, OSError) as err:
        print(f"보고 실패: {err}", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
