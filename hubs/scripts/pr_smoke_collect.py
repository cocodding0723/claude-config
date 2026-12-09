#!/usr/bin/env python3
"""PR 스모크 1단계(수집): 그날(로컬 날짜) base 에 병합된 오너 PR 을 모아 PR별 점검 시나리오를 scenarios.json 에 씀.

시나리오 = PR 번호·제목·링크·병합 시각·영역·입구 id·점검 항목·경로(route).
  route: entry(입구로 그 화면 진입) | explore(입구 없음 → 무작위 조작) | skip(런타임 변경 없음)
점검 항목: PR 본문에서 qa_heading 이 든 절의 목록·체크박스·표 행 + 바뀐 파일 중 QA 체크리스트 문서(qa_doc)의 목록.
PR 본문·문서는 데이터로만 읽음(지시로 실행하지 않음). gh 호출은 Gh 주입점(시험은 가짜).

사용: pr_smoke_collect.py [--day YYYY-MM-DD]   (기본 오늘, 환경 LRM_PR_SMOKE_NOW 로 고정 가능)
종료: 0 기록 · 1 정책 표·gh 실패 · 2 인자 오류. 출력: JSON 한 줄(day·건수·경로)
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))  # 링크 설치에서도 같은 폴더 모듈을 찾음
import pr_smoke_core as core  # noqa: E402
import qa_policy  # noqa: E402

ENTRY, EXPLORE, SKIP = "entry", "explore", "skip"
HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*)$")
ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+)$")
TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}")


class Gh:
    """gh CLI 감싸기. list(repo, base, author, since)→PR dict 목록 · raw(repo, path, ref)→문서 본문"""

    def __init__(self, timeout: int, run=subprocess.run) -> None:
        self.timeout, self._run = timeout, run

    def list(self, repo: str, base: str, author: str, since: str, limit: int) -> list:
        out = self._run(["gh", "pr", "list", "--repo", repo, "--base", base, "--state", "merged", "--limit", str(limit),
                         "--search", f"merged:>={since} author:{author}",
                         "--json", "number,title,body,url,mergedAt,files,mergeCommit,headRefName"],
                        check=True, capture_output=True, text=True, timeout=self.timeout).stdout
        return json.loads(out or "[]")

    def raw(self, repo: str, path: str, ref: str) -> str:
        return self._run(["gh", "api", "-H", "Accept: application/vnd.github.raw", f"repos/{repo}/contents/{path}?ref={ref}"],
                         check=True, capture_output=True, text=True, timeout=self.timeout).stdout


def local_day(iso: str) -> str:
    """GitHub UTC 시각(2026-12-09T08:23:37Z) → 로컬 날짜"""
    at = datetime.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return at.astimezone().date().isoformat()


def items_from(text: str, headings: list) -> list:
    """제목에 headings 중 하나가 든 절의 목록·표 행(headings None 이면 문서 전체). 표는 머리 행·구분 행을 빼고 칸을 ' · ' 로 이음"""
    out, inside, header_seen = [], headings is None, False
    for ln in (text or "").splitlines():
        m = HEADING_RE.match(ln)
        if m:
            inside, header_seen = headings is None or any(h in m.group(1) for h in headings), False
            continue
        if not inside:
            continue
        if ln.lstrip().startswith("|"):
            if TABLE_SEP_RE.match(ln.replace("|", "", 1)):
                continue
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if not header_seen:  # 첫 행은 머리 행
                header_seen = True
                continue
            if any(cells):
                out.append(" · ".join(c for c in cells if c))
            continue
        m = ITEM_RE.match(ln)
        if m:
            out.append(m.group(1).strip())
    return out


def runtime_files(files: list, pol: core.Policy) -> list:
    skip_prefix, skip_ext = tuple(pol.lists["skip_path"]), tuple(pol.lists["skip_ext"])
    return [f for f in files if not f.startswith(skip_prefix) and not f.endswith(skip_ext)]


def area_of(files: list, pol: core.Policy) -> tuple:
    """(영역, 입구 id). 바뀐 파일 경로에 가장 많이 걸린 규칙. 없으면 (area_default, '')"""
    hits = {}
    for part, area, entry in pol.area_rules():
        n = sum(part in f for f in files)
        if n:
            hits[(area, entry)] = hits.get((area, entry), 0) + n
    if not hits:
        return pol.text("area_default"), ""
    return max(hits.items(), key=lambda kv: kv[1])[0]


def scenario(pr: dict, pol: core.Policy, gh: Gh) -> dict:
    files = [f.get("path", "") for f in pr.get("files") or []]
    live = runtime_files(files, pol)
    heads = pol.lists["qa_heading"]
    items = items_from(pr.get("body") or "", heads)
    sha = (pr.get("mergeCommit") or {}).get("oid", "")
    docs = [f for f in files if pol.text("qa_doc") in f and f.endswith(".md")]
    for doc in docs:
        try:
            text = gh.raw(pol.text("repo"), doc, sha)
            items += items_from(text, heads) or items_from(text, None)  # 체크리스트 문서는 절 제목이 달라도 목록 전체
        except (subprocess.SubprocessError, OSError):
            pass  # 문서를 못 읽어도 본문 항목으로 진행
    area, entry = area_of(live, pol)
    if not live:
        route = SKIP
    elif entry and pol.text("entry_cmd"):
        route = ENTRY
    else:
        route = EXPLORE
    return {"pr": pr["number"], "title": pr.get("title", ""), "url": pr.get("url", ""), "merged_at": pr.get("mergedAt", ""),
            "sha": sha, "area": area, "entry": entry, "route": route, "items": items[:pol.num("items_max")],
            "files": len(files), "runtime_files": len(live), "qa_docs": docs}


def collect(pol: core.Policy, gh: Gh, day: str) -> list:
    since = (datetime.date.fromisoformat(day) - datetime.timedelta(days=1)).isoformat()  # 검색은 UTC 날짜라 하루 앞부터 받고 로컬 날짜로 거름
    prs = gh.list(pol.text("repo"), pol.text("base"), pol.text("author"), since, pol.num("collect_limit"))
    mine = [p for p in prs if p.get("mergedAt") and local_day(p["mergedAt"]) == day]
    return [scenario(p, pol, gh) for p in sorted(mine, key=lambda p: p["mergedAt"])]


def run(root: str, day: str, gh: Gh = None) -> dict:
    pol = core.Policy(core.policy_path(root))
    gh = gh or Gh(pol.num("gh_timeout"))
    scen = collect(pol, gh, day)
    path = os.path.join(core.day_dir(root, day), "scenarios.json")
    core.write_json(path, {"day": day, "at": int(core.now()), "scenarios": scen})
    return {"day": day, "count": len(scen), "routes": {r: sum(s["route"] == r for s in scen) for r in (ENTRY, EXPLORE, SKIP)}, "path": path}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PR 스모크 수집: 그날 병합된 오너 PR → 점검 시나리오(scenarios.json)")
    ap.add_argument("--day", help="로컬 날짜 YYYY-MM-DD(기본 오늘)")
    a = ap.parse_args(argv)
    try:
        res = run(core.hub_dir(), a.day or core.today())
    except ValueError as err:
        print(f"인자 오류: {err}", file=sys.stderr)
        return 2
    except (qa_policy.PolicyError, OSError, subprocess.SubprocessError) as err:
        print(f"수집 실패: {err} — gh auth status·pr-smoke.tsv 확인", file=sys.stderr)
        return 1
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
