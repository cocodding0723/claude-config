#!/usr/bin/env python3
"""PR 적대적 리뷰 1회 실행. ci_watch.py 가 새 head 를 처음 볼 때 백그라운드로 띄움.

흐름: gh pr diff → 파일 단위 덩어리 → 덩어리마다 1차 리뷰 → 지적 전체를 2차 검증 → 확인된 것만 남김
     → 구조 리뷰(pretty-code 「구조」 단계: MVP·DDD·SOLID) → PR-N-커밋-adv.md + PR 댓글 1개 갱신(표식 <!-- adv-review -->)
     + 메인 받은 편지함 전달 + Slack(지적 있으면 warn, 없으면 done). 결과 파일은 ready 관문(dev_merge.evidence_why)이 찾음.
같은 커밋 재실행 없음: 결과 파일이 있거나 이미 시도한 커밋이면 건너뜀(--force 로 다시).
gh pr diff 가 300파일 초과로 거절되면 바뀐 파일 목록 API 에서 코드 파일 조각만 추려 봄. 덩어리 상한을 넘으면 "범위 초과로 생략" 결과를 남김.
모델: ADV_MODEL(기본 Fable 5.2), 실패·한도 초과 시 ADV_FALLBACK(기본 Opus 5.5). 읽기 도구만 허용.
비용 상한: ADV_DAILY_MAX(하루 실행), ADV_MAX_CHUNKS(덩어리 수 상한, 넘으면 건너뜀). 하루 상한 초과는 그날 Slack 1회.
트리거(커밋당 1회, ci_watch): ready 가 될 때 또는 draft PR 의 CI 통과(ADV_DRAFT=off 로 끔) + 수동 요청(이 스크립트 직접 실행).
C# 정리 권고: .cs 덩어리만 pretty-code SKILL.md 「적용 순서」 표를 요약 주입해 따로 판정 → 결과 파일 별도 칸(결함과 섞지 않음). ADV_PRETTY=off 로 끔.
사용: adv_review.py --pr N --head SHA [--force] [--dry-run]   (--dry-run: 전송·상한 기록 없이 결과 파일 경로와 지적만 출력)
설정: ~/.config/lrm-hubs/adv-review.env (KEY=값 줄)
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_review as review  # noqa: E402
import claude_env  # noqa: E402
import main_terminal as mt  # noqa: E402

DIR = Path(os.environ.get("LRM_HUB_DIR", Path.home() / ".config/lrm-hubs"))
REPO = os.environ.get("LRM_CI_REPO", "Basakansoft/LoveRevolutionMaker")
# launchd 짧은 PATH 에서 gh 를 못 찾아 FileNotFoundError 로 죽던 것 대응
GH = os.environ.get("LRM_GH") or shutil.which("gh") or next((c for c in ("/opt/homebrew/bin/gh", "/usr/local/bin/gh") if os.access(c, os.X_OK)), "gh")
CLAUDE = claude_env.find_claude()  # launchd 짧은 PATH 대응
NOTIFY = os.environ.get("LRM_NOTIFY", str(DIR / "slack_notify.sh"))
ORCA = mt.find_orca()  # launchd 짧은 PATH 대응
STATE = DIR / "adv-review.state.json"
LOCK = DIR / "adv-review.lock"
OUT = DIR / "ci-review"
DEFAULTS = {"ADV_MODEL": "claude-fable-5-2", "ADV_FALLBACK": "claude-opus-5-5", "ADV_DAILY_MAX": "30",
            "ADV_MAX_CHUNKS": "30", "ADV_CHUNK_LINES": "1500", "ADV_TIMEOUT": "1200", "ADV_PRETTY": "on"}
FILE_SPLIT = re.compile(r"(?=^diff --git )", re.M)
# 심볼릭 링크로 설치돼도 저장소 기준 경로가 되게 resolve
PRETTY = Path(os.environ.get("LRM_PRETTY_SKILL", Path(__file__).resolve().parents[2] / "skills/pretty-code/SKILL.md"))
CS_PATH = re.compile(r"^diff --git a/(\S+\.cs) ")
CODE_PATH = re.compile(r"\.(cs|py|sh|js|ts|tsx|jsx|go|kt|java|swift|dart|shader|hlsl|cginc|uss|uxml)$")  # 300파일 초과 때 추릴 코드 파일
MARK = "<!-- adv-review -->"  # PR 댓글 1개를 찾아 갱신하는 표식
CS_SKIP = (".g.cs", "Assets/Plugins/", "Packages/")  # pretty-code 「검증」 4번 제외 대상

REVIEW_ASK = """너는 이 PR 을 깨뜨리려는 적대적 리뷰어다. 아래 diff 조각에서 실제로 잘못 동작할 결함만 찾는다.
대상: 정확성 버그, 경계값, 널·예외, 동시성·수명, 데이터 손실, 보안, 테스트가 못 잡는 회귀. 취향·스타일·이름은 제외.
각 지적에 재현 조건(어떤 입력·상태에서 무엇이 틀리나)을 적는다. 확신 없는 추측은 쓰지 않는다.
출력은 JSON 하나만: {"findings":[{"file":"","line":0,"severity":"high|medium|low","title":"40자 이내","scenario":"재현 조건과 잘못된 결과","fix":"고칠 방법 한 줄"}]}
"""
VERIFY_ASK = """아래 지적 목록을 diff 와 대조해 하나씩 검증한다. 코드가 실제로 그 시나리오에서 틀리면 CONFIRMED, 아니면 REJECTED.
다른 곳에서 이미 막고 있거나, 가정이 틀렸거나, 취향 문제면 REJECTED. 출력은 JSON 하나만: {"verdicts":[{"index":0,"verdict":"CONFIRMED|REJECTED","reason":"한 줄"}]}
"""


STRUCT_ASK = """너는 구조 리뷰어다. 아래 기준으로 diff 의 추가·변경 코드만 본다. 결함 찾기·취향·이름은 제외.
볼 것: 책임 섞임(SOLID), View 에 규칙·상태가 들어감 또는 Presenter 가 엔진에 의존(MVP), 도메인이 바깥(엔진·IO·네트워크)에 직접 의존(DDD 포트/어댑터),
재사용 코드가 기능 모듈 안에 갇힘, 전역 상태(public static 값). 확신 있는 것만 파일당 3건 이내.
출력은 JSON 하나만: {"structure":[{"file":"","line":0,"rule":"SOLID|MVP|DDD|모듈|전역","title":"40자 이내","suggest":"고칠 방법 한 줄"}]}

기준(pretty-code 「구조」 단계):
"""


TIDY_ASK = """너는 C# 코드 정리 검수자다. 아래 기준 요약으로 diff 의 추가·변경 줄만 본다. 결함 찾기가 아니다.
동작을 바꾸지 않고 고칠 수 있는 위반만 '정리 권고'로 적는다(이름·값 위치·구조·안전 패턴·프레임워크·주석·개행). 동작이 바뀌는 지적, 기존 코드, 확신 없는 추측은 빼고 파일당 5건 이내.
출력은 JSON 하나만: {"tidy":[{"file":"","line":0,"rule":"기준 단계 이름","title":"40자 이내","suggest":"고칠 방법 한 줄"}]}

기준 요약(pretty-code):
"""


def pretty_rules(path=None):
    """SKILL.md 「적용 순서」 표에서 단계·기준 열만 뽑은 요약. 없으면 빈 문자열(정리 권고 생략)"""
    try:
        text = Path(path or PRETTY).read_text(encoding="utf-8")
    except OSError:
        return ""
    rows = []
    for ln in text.splitlines():
        cols = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cols) >= 3 and cols[0].isdigit():
            rows.append(f"{cols[0]}. {cols[1]}: {cols[2][:320]}")
    # 6단계는 본문 「의도 주석」을 가리킴 → 그 절의 글머리 앞부분만 덧붙임
    sec = text.split("## 의도 주석", 1)[1].split("\n## ", 1)[0] if "## 의도 주석" in text else ""
    notes, tag = [], ""
    for ln in map(str.strip, sec.splitlines()):
        if ln.endswith(":") and not ln.startswith("- "):
            tag = ln[:-1]
        elif ln.startswith("- "):
            notes.append(f"[{tag}] " + ln[2:].split(" — ")[0].replace("**", "")[:80])
    if rows and notes:
        rows.append("주석 세부: " + " / ".join(notes))
    return "\n".join(rows)


def struct_rule(path=None):
    """pretty-code 「적용 순서」 표의 구조 단계 한 줄. 없으면 기본 문구"""
    for ln in pretty_rules(path).splitlines():
        if ": " in ln and ln.split(": ", 1)[0].endswith("구조"):
            return ln
    return "MVP(View 는 Render 만, Presenter 는 엔진 비의존), DDD(도메인 순수·포트/어댑터), SOLID"


def code_parts(diff):
    """diff 에서 코드 파일 조각만(구조 리뷰 대상)"""
    out = []
    for part in filter(None, FILE_SPLIT.split(diff)):
        m = re.match(r"^diff --git a/(\S+) ", part)
        if m and CODE_PATH.search(m.group(1)) and not any(k in m.group(1) for k in CS_SKIP):
            out.append(part)
    return out


def files_diff(n):
    """gh pr diff 가 300파일 초과로 거절될 때: 바뀐 파일 목록 API 의 조각에서 코드 파일만 diff 형식으로 묶음"""
    raw = gh("api", f"repos/{REPO}/pulls/{n}/files", "--paginate", "--jq", ".[] | {filename, patch}")
    out = []
    for ln in raw.splitlines():
        try:
            f = json.loads(ln)
        except ValueError:
            continue
        name = f.get("filename", "")
        if CODE_PATH.search(name) and f.get("patch"):
            out.append(f"diff --git a/{name} b/{name}\n{f['patch']}\n")
    return "".join(out)


def comment(n, text):
    """PR 에 표식 댓글 1개를 만들거나 갱신. 실패는 로그만(결과 파일이 정본)"""
    try:
        ids = gh("api", f"repos/{REPO}/issues/{n}/comments", "--paginate", "--jq", f'.[] | select(.body | startswith("{MARK}")) | .id').split()
        body = MARK + "\n" + text
        if ids:
            gh("api", "-X", "PATCH", f"repos/{REPO}/issues/comments/{ids[-1]}", "-f", f"body={body}")
        else:
            gh("api", "-X", "POST", f"repos/{REPO}/issues/{n}/comments", "-f", f"body={body}")
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as err:
        print(f"PR 댓글 실패: {err}", file=sys.stderr)


def cs_parts(diff):
    """diff 에서 정리 대상 .cs 파일 조각만"""
    out = []
    for part in filter(None, FILE_SPLIT.split(diff)):
        m = CS_PATH.match(part)
        if m and not any(k in m.group(1) for k in CS_SKIP):
            out.append(part)
    return out


def config():
    cfg = dict(DEFAULTS)
    try:
        for ln in (DIR / "adv-review.env").read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.lstrip().startswith("#"):
                k, v = ln.split("=", 1)
                if k.strip() in DEFAULTS:
                    cfg[k.strip()] = v.strip()
    except OSError:
        pass
    return cfg


def gh(*args):
    p = subprocess.run([GH, *args], capture_output=True, text=True, timeout=180)
    if p.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:3])} 실패: {p.stderr.strip()[:200]}")
    return p.stdout


def chunks(diff, limit):
    """파일 단위로 묶어 덩어리당 limit 줄 이하. 한 파일이 limit 보다 크면 그 파일 하나가 한 덩어리"""
    out, cur, n = [], [], 0
    for part in filter(None, FILE_SPLIT.split(diff)):
        size = part.count("\n")
        if cur and n + size > limit:
            out.append("".join(cur))
            cur, n = [], 0
        cur.append(part)
        n += size
    if cur:
        out.append("".join(cur))
    return out


def ask(cfg, prompt, body):
    """(JSON dict, 쓴 모델). 기본 모델 실패 시 대체 모델. 둘 다 실패하면 RuntimeError"""
    err = ""
    for model in (cfg["ADV_MODEL"], cfg["ADV_FALLBACK"]):
        try:
            p = subprocess.run([CLAUDE, "-p", "--model", model, "--output-format", "text", "--allowedTools", "Read,Grep,Glob",
                                "--disallowedTools", "Bash,Edit,Write,NotebookEdit"], input=prompt + "\n\n" + body,
                               capture_output=True, text=True, timeout=int(cfg["ADV_TIMEOUT"]), env=claude_env.claude_env())
        except subprocess.TimeoutExpired:
            err = f"{model} 시간 초과"
            continue
        m = re.search(r"\{.*\}", p.stdout, re.S)
        if p.returncode == 0 and m:
            try:
                return json.loads(m.group(0)), model
            except ValueError:
                err = f"{model} JSON 깨짐"
                continue
        err = f"{model} rc={p.returncode} {p.stderr.strip()[:150]}"
    raise RuntimeError(err)


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def budget(cfg, dry):
    """오늘 실행 가능하면 True. 넘치면 그날 1회 Slack 후 False"""
    st, day = load_state(), time.strftime("%Y%m%d")
    if st.get("day") != day:
        st = {"day": day, "count": 0, "warned": False}
    if st["count"] >= int(cfg["ADV_DAILY_MAX"]):
        if not st["warned"] and not dry:
            slack("warn", f"적대적 리뷰 하루 상한 도달\n\n• 무엇: 오늘 {st['count']}회 실행함\n• 왜: 비용 상한 ADV_DAILY_MAX={cfg['ADV_DAILY_MAX']}\n• 결과: 오늘 남은 PR 은 건너뜀\n\n👉 답: 늘리려면 adv-review.env 수정")
            st["warned"] = True
            STATE.write_text(json.dumps(st))
        return False
    if not dry:
        st["count"] += 1
        STATE.write_text(json.dumps(st))
    return True


def slack(kind, msg):
    subprocess.run([NOTIFY, "--kind", kind, "--tag", "adv-review", msg], capture_output=True)


def result_path(n, head):
    return OUT / f"PR-{n}-{head[:12]}-adv.md"


def write(pr, hub, head, found, model, tidy=None, struct=None, note=""):
    OUT.mkdir(parents=True, exist_ok=True)
    path = result_path(pr["number"], head)
    lines = [f"# PR #{pr['number']} 적대적 리뷰 확인 지적 {len(found)}건", "", f"- 제목: {pr.get('title', '')}",
             f"- 브랜치: {pr.get('headRefName', '')}", f"- 담당 허브: {hub}", f"- 커밋: {head}", f"- 리뷰 모델: {model}"]
    lines += [f"- 범위: {note}"] if note else []
    lines += ["", "## 지적"]
    for i, f in enumerate(found, 1):
        lines += [f"{i}. [{f.get('severity', '?')}] {f.get('title', '')} — {f.get('file', '')}:{f.get('line', '')}",
                  f"   - 재현: {f.get('scenario', '')}", f"   - 고칠 방법: {f.get('fix', '')}", f"   - 검증: {f.get('reason', '')}"]
    if struct is not None:
        lines += ["", f"## 구조 권고 {len(struct)}건 (MVP·DDD·SOLID — 결함 아님)"]
        lines += [f"{i}. [{t.get('rule', '?')}] {t.get('title', '')} — {t.get('file', '')}:{t.get('line', '')}\n   - 권고: {t.get('suggest', '')}"
                  for i, t in enumerate(struct, 1)] or ["- 없음"]
    if tidy is not None:
        lines += ["", f"## 정리 권고 {len(tidy)}건 (pretty-code, 동작 변경 없음 — 결함 아님)"]
        lines += [f"{i}. [{t.get('rule', '?')}] {t.get('title', '')} — {t.get('file', '')}:{t.get('line', '')}\n   - 권고: {t.get('suggest', '')}"
                  for i, t in enumerate(tidy, 1)] or ["- 없음"]
        lines += ["- 처리: 같은 PR 의 `refactor:`·`style:` 커밋 또는 후속 정리. 병합을 막지 않음"]
    lines += ["", "## 처리 규칙", "- 지적마다 수정 커밋 + 일반 push, PR 에 답글(수정 = 커밋 해시, 반박 = 근거)", "- 강제 push·dev 병합 금지"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def tried(n, head, mark=False):
    """이 커밋을 이미 시도했나(ci_watch 가 같은 커밋을 되풀이해 띄워도 1회). mark 면 시도로 기록"""
    st, key = load_state(), f"{n}:{head[:12]}"
    done = st.get("tried", [])
    if mark and key not in done:
        st["tried"] = (done + [key])[-500:]
        STATE.write_text(json.dumps(st))
    return key in done


def run(n, head, dry, force=False):
    cfg = config()
    if not force and head != "unknown" and (result_path(n, head).exists() or tried(n, head)):
        print(f"PR #{n} {head[:12]} 이미 리뷰함 — 건너뜀(다시 하려면 --force)", file=sys.stderr)
        return None
    pr = json.loads(gh("pr", "view", str(n), "-R", REPO, "--json", "number,title,headRefName,body"))
    note = ""
    try:
        diff = gh("pr", "diff", str(n), "-R", REPO)
    except RuntimeError as err:
        if "maximum number of files" not in str(err):
            raise
        diff, note = files_diff(n), "300파일 초과 — 바뀐 코드 파일만 봄"
    hub = review.hub_for(pr.get("headRefName", ""), pr.get("title", ""), review.load_table(DIR / "ci-review-hubs.tsv"))
    parts = chunks(diff, int(cfg["ADV_CHUNK_LINES"]))
    if len(parts) > int(cfg["ADV_MAX_CHUNKS"]):
        note = f"범위 초과로 생략 — 덩어리 {len(parts)}개 > ADV_MAX_CHUNKS={cfg['ADV_MAX_CHUNKS']}"
        path = write(pr, hub, head, [], "-", note=note)
        if not dry:
            comment(n, f"정적 분석(adv_review) {head[:12]}: {note}. 묶음을 나누거나 상한을 올린 뒤 `adv_review.py --pr {n} --head {head} --force`")
            slack("warn", f"적대적 리뷰 생략 PR #{n}\n\n• 무엇: 덩어리 {len(parts)}개\n• 왜: 상한 ADV_MAX_CHUNKS={cfg['ADV_MAX_CHUNKS']}\n• 결과: 범위 초과로 생략을 PR 에 남김\n\n👉 답: 묶음을 나누거나 adv-review.env 상한을 올린 뒤 adv_review.py --pr {n} --force 수동 실행")
        return path
    if not budget(cfg, dry):
        return None
    if not dry:
        tried(n, head, mark=True)
    ctx = f"PR 제목: {pr.get('title', '')}\nPR 본문:\n{(pr.get('body') or '')[:3000]}\n\ndiff:\n"
    raw, model = [], ""
    for part in parts:
        res, model = ask(cfg, REVIEW_ASK, ctx + part)
        raw += res.get("findings", [])
    found = []
    if raw:
        res, _ = ask(cfg, VERIFY_ASK, "지적:\n" + json.dumps(list(enumerate(raw)), ensure_ascii=False) + "\n\ndiff:\n" + diff)
        for v in res.get("verdicts", []):
            i = v.get("index")
            if v.get("verdict") == "CONFIRMED" and isinstance(i, int) and 0 <= i < len(raw):
                found.append({**raw[i], "reason": v.get("reason", "")})
    tidy = None
    rules = pretty_rules() if cfg["ADV_PRETTY"] != "off" else ""
    cs = cs_parts(diff) if rules else []
    if cs:
        tidy = []
        for part in chunks("".join(cs), int(cfg["ADV_CHUNK_LINES"])):
            res, _ = ask(cfg, TIDY_ASK + rules, ctx + part)
            tidy += [t for t in res.get("tidy", []) if isinstance(t, dict)]
    struct = None
    code = code_parts(diff)
    if code:
        struct, rule = [], struct_rule()
        for part in chunks("".join(code), int(cfg["ADV_CHUNK_LINES"])):
            res, _ = ask(cfg, STRUCT_ASK + rule, ctx + part)
            struct += [t for t in res.get("structure", []) if isinstance(t, dict)]
    path = write(pr, hub, head, found, model, tidy, struct, note)
    sev = {s: sum(1 for f in found if f.get("severity") == s) for s in ("high", "medium", "low")}
    if dry:
        print(json.dumps({"path": str(path), "raw": len(raw), "confirmed": found, "tidy": tidy, "model": model}, ensure_ascii=False, indent=1))
        return path
    comment(n, f"정적 분석(adv_review) {head[:12]}" + (f" · {note}" if note else "") + "\n\n" + path.read_text(encoding="utf-8").split("\n", 1)[1])
    note = (f" · 정리 권고 {len(tidy)}건" if tidy else "") + (f" · 구조 권고 {len(struct)}건" if struct else "")
    if found:
        text = f"[CI→메인] 적대적 리뷰 지적 {len(found)}건(high {sev['high']}·medium {sev['medium']}) PR#{n} · 담당 허브 {hub}{note} · 파일 {path}"
        review.send_main(text, "adv_review", "review", str(DIR))
        slack("warn", f"PR #{n} 적대적 리뷰 지적 {len(found)}건\n\n• 무엇: high {sev['high']} · medium {sev['medium']} · low {sev['low']}\n• 왜: 검증을 통과한 지적만 남김\n• 결과: 메인이 담당 허브({hub})에 배정\n\n👉 답: 없음(허브가 처리)\n\n참고: {path}")
    else:
        slack("done", f"PR #{n} 적대적 리뷰 지적 없음{note}\n\n참고: 1차 후보 {len(raw)}건 모두 검증에서 제외 · {path}")
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pr", type=int, required=True)
    ap.add_argument("--head", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="같은 커밋도 다시 리뷰")
    a = ap.parse_args()
    DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.mkdir(LOCK)  # 동시 1개. 남은 잠금은 2시간 뒤 무시
    except FileExistsError:
        if time.time() - LOCK.stat().st_mtime < 7200:
            print("다른 적대적 리뷰 실행 중 — 건너뜀", file=sys.stderr)
            return 3
    try:
        run(a.pr, a.head or "unknown", a.dry_run, a.force)
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as err:
        print(f"적대적 리뷰 실패: {err}", file=sys.stderr)
        if not a.dry_run:
            slack("warn", f"적대적 리뷰 실패 PR #{a.pr}\n\n• 무엇: {str(err)[:150]}\n• 왜: 모델 호출 또는 gh 실패\n• 결과: 이 커밋은 리뷰 안 됨\n\n👉 답: adv_review.py --pr {a.pr} 로 다시 실행")
        return 1
    finally:
        try:
            LOCK.rmdir()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
