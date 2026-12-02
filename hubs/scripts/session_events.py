#!/usr/bin/env python3
"""세션 기록 → 이벤트 원장 원본(event_collect 추가 원본). 불러오면 EXTRA_SOURCES 에 등록됨.

tokens  : 세션 기록에서 새로 늘어난 토큰을 (작업 키·모델)별로 묶은 이벤트. data = agent·model·input·output·cache_read·cache_write
          ·cost_usd(단가 표에 그 모델이 있을 때만. 없으면 비움 — 지어내지 않음)
hook.deny: 보호 훅이 거부한 도구 호출(판정·사유 묶기는 hook_stats.py 와 같은 함수)
Claude: ~/.claude/projects·Orca 프로필(hook_stats 와 같은 폴더, LRM_TRANSCRIPT_DIRS). assistant 줄 message.usage 를 message.id 당 한 번만 셈
        (한 응답이 여러 줄로 나뉘어 같은 usage 가 되풀이됨). 작업 키는 gitBranch → cwd 순.
Codex : ~/.codex/sessions(LRM_CODEX_SESSIONS) rollout-*.jsonl. token_count 의 누적 합(total_token_usage) 차이를 셈.
        input_tokens 는 캐시 읽기를 포함하므로 input = input_tokens − cached_input_tokens. 브랜치 기록이 없어 작업 키는 cwd.
단가 표: <허브 폴더>/token_prices.tsv(없으면 저장소 hubs/token_prices.tsv, LRM_TOKEN_PRICES 로 바꿈). 100만 토큰당 달러.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import event_collect as ec  # noqa: E402
import hook_stats  # noqa: E402

PRICE_COLS = ("input", "output", "cache_read", "cache_write")
RECENT_IDS = 50  # 같은 응답 id 가 되풀이되는 범위. 그보다 먼 되풀이는 없다고 봄


def price_path() -> str:
    p = os.environ.get("LRM_TOKEN_PRICES")
    if p:
        return p
    live = os.path.join(ec.hub_dir(), "token_prices.tsv")
    return live if os.path.exists(live) else os.path.join(HERE, "..", "token_prices.tsv")


def load_prices() -> dict:
    """모델 → {input, output, cache_read, cache_write} 100만 토큰당 달러. 칸이 비거나 숫자가 아니면 그 모델은 비용 계산 안 함"""
    out = {}
    try:
        with open(price_path(), encoding="utf-8") as f:
            for ln in f:
                if not ln.strip() or ln.startswith("#"):
                    continue
                cells = ln.rstrip("\n").split("\t")
                try:
                    out[cells[0].strip()] = dict(zip(PRICE_COLS, (float(c) for c in cells[1:5])))
                except (ValueError, IndexError):
                    continue
                if len(out[cells[0].strip()]) < len(PRICE_COLS):
                    out.pop(cells[0].strip())
    except OSError:
        pass
    return out


def cost(model: str, t: dict, prices: dict):
    p = prices.get(model)
    if not p:
        return None
    return round(sum(t[k] * p[k] for k in PRICE_COLS) / 1e6, 4)


def add(bucket: dict, key: tuple, at: int, t: dict) -> None:
    row = bucket.setdefault(key, {"at": 0, **{k: 0 for k in PRICE_COLS}})
    row["at"] = max(row["at"], at)
    for k in PRICE_COLS:
        row[k] += t.get(k) or 0


def token_events(src, ref, start, bucket, prices) -> list:
    out = []
    for (task, model, agent), row in bucket.items():
        t = {k: row[k] for k in PRICE_COLS}
        if not any(t.values()):
            continue
        e = ec.ev(row["at"], "tokens", task, "", "ai", ref, agent=agent, model=model, **t)
        e["data"]["cost_usd"] = cost(model, t, prices)
        out.append({"id": f"{src}:{ref}:{start}:{task}:{model}", "src": src, **e})
    return out


def lines_from(path, off):
    """(다음 위치, dict) — 끝나지 않은 마지막 줄은 다음 회차로"""
    with open(path, "rb") as f:
        f.seek(off)
        for raw in f:
            if not raw.endswith(b"\n"):
                return
            off += len(raw)
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if isinstance(d, dict):
                yield off, d


def files_under(dirs, suffix=".jsonl"):
    seen = set()
    for top in dirs:
        for dp, _, names in os.walk(top):
            for n in names:
                if n.endswith(suffix):
                    seen.add(os.path.realpath(os.path.join(dp, n)))
    return sorted(seen)


def read_claude_file(path, st, prices):
    off0 = off = int(st.get("o") or 0)
    recent = list(st.get("ids") or [])
    bucket, denies, ref = {}, [], os.path.basename(path)[:-6]
    for off, d in lines_from(path, off0):
        at = ec.to_epoch(d.get("timestamp"))
        msg = d.get("message") if isinstance(d.get("message"), dict) else {}
        if d.get("type") == "assistant" and isinstance(msg.get("usage"), dict):
            mid = msg.get("id") or d.get("requestId") or ""
            if mid and mid in recent:
                continue
            recent = (recent + [mid])[-RECENT_IDS:]
            u = msg["usage"]
            task = ec.task_key(d.get("cwd"), branch=d.get("gitBranch") if d.get("gitBranch") not in ("HEAD", "main", "master", "develop", "dev") else "")
            add(bucket, (task, msg.get("model") or "", "claude"), at, {
                "input": u.get("input_tokens"), "output": u.get("output_tokens"),
                "cache_read": u.get("cache_read_input_tokens"), "cache_write": u.get("cache_creation_input_tokens")})
        elif d.get("type") == "user" and isinstance(msg.get("content"), list):
            for b in msg["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error"):
                    m = hook_stats.DENY_RE.match(hook_stats.result_text(b).strip())
                    if m:
                        reason = hook_stats.reason_key(m.group(2))
                        e = ec.ev(at, "hook.deny", ec.task_key(d.get("cwd"), branch=d.get("gitBranch") or ""), "", "bot",
                                  ref, tool=m.group(1), reason=reason)
                        denies.append({"id": f"sessions:{ref}:{off}:{len(denies)}", "src": "sessions", **e})
    evs = token_events("sessions", ref, off0, bucket, prices) + [e for e in denies if e["at"]]
    return evs, {"o": off, "ids": recent[-5:]}


def read_codex_file(path, st, prices):
    off0 = int(st.get("o") or 0)
    off = off0
    last = dict(st.get("tot") or {})
    cwd, model = st.get("cwd") or "", st.get("m") or ""
    bucket, ref = {}, os.path.basename(path)[:-6]
    for off, d in lines_from(path, off0):
        p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
        if d.get("type") == "session_meta":
            cwd = p.get("cwd") or cwd
        elif d.get("type") == "turn_context":
            model = p.get("model") or model
            cwd = p.get("cwd") or cwd
        elif p.get("type") == "token_count" and isinstance(p.get("info"), dict):
            tot = p["info"].get("total_token_usage") or {}
            cached = tot.get("cached_input_tokens") or 0
            now = {"input": (tot.get("input_tokens") or 0) - cached, "output": tot.get("output_tokens") or 0,
                   "cache_read": cached, "cache_write": tot.get("cache_write_input_tokens") or 0}
            delta = {k: max(0, now[k] - (last.get(k) or 0)) for k in PRICE_COLS}
            last = now
            add(bucket, (ec.task_key(cwd), model, "codex"), ec.to_epoch(d.get("timestamp")), delta)
    return token_events("codex", ref, off0, bucket, prices), {"o": off, "tot": last, "cwd": cwd, "m": model}


def make_source(name, dirs_fn, reader):
    def collect(state):
        prices = load_prices()
        files = state.get("files") or {}
        out = []
        for path in files_under(dirs_fn()):
            st = files.get(path) or {}
            try:
                if os.path.getsize(path) == int(st.get("o") or 0):
                    continue
                if os.path.getsize(path) < int(st.get("o") or 0):
                    st = {}  # 줄어든 파일은 처음부터
                evs, files[path] = reader(path, st, prices)
            except OSError:
                continue
            out.extend(evs)
        return out, {"files": files}, 0, False
    return name, collect


def claude_dirs():
    return [d for d in hook_stats.transcript_dirs() if os.path.isdir(d)]


def codex_dirs():
    d = os.environ.get("LRM_CODEX_SESSIONS") or os.path.expanduser("~/.codex/sessions")
    return [d] if os.path.isdir(d) else []


for _src in (make_source("sessions", claude_dirs, read_claude_file), make_source("codex", codex_dirs, read_codex_file)):
    if _src[0] not in dict(ec.EXTRA_SOURCES):
        ec.EXTRA_SOURCES.append(_src)
