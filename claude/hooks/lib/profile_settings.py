#!/usr/bin/env python3
"""Orca 계정 프로필 settings.json 을 정본 하나에서 만든다(12-16 항목 776: 계정 전환 때 설정 유실).

정본: ~/.claude/settings.json(install.sh 가 claude/settings.base.json 에서 만듦).
프로필 = 정본 + 그 프로필의 Orca 훅(.orca/agent-hooks) + 덮어쓰기 파일 <덮어쓰기 폴더>/<프로필 앞 8자>.json(계정마다 꼭 달라야 하는 칸만).

사용:
  profile_settings.py check [--quiet]   정본과 다른 프로필·칸 출력. 다르면 종료 1
  profile_settings.py sync [--dry-run]  프로필을 정본 + 덮어쓰기로 다시 씀(원본은 <파일>.bak-<시각>)
  profile_settings.py keep <앞 8자> <칸>...  지금 프로필의 그 칸 값을 덮어쓰기 파일로 옮김(계정별 유지)
환경: CLAUDE_PROFILES_DIR(기본 ~/Library/Application Support/orca/claude-profiles),
      CLAUDE_CANON(기본 ~/.claude/settings.json), PROFILE_OVERRIDES(기본 ~/.config/claude-config/profile-overrides)
종료 코드: 0 같음·완료, 1 다름, 2 인자·파일 오류"""
import glob
import json
import os
import sys
import time

HOME = os.path.expanduser("~")


def paths():
    return (os.environ.get("CLAUDE_PROFILES_DIR") or os.path.join(HOME, "Library", "Application Support", "orca", "claude-profiles"),
            os.environ.get("CLAUDE_CANON") or os.path.join(HOME, ".claude", "settings.json"),
            os.environ.get("PROFILE_OVERRIDES") or os.path.join(HOME, ".config", "claude-config", "profile-overrides"))


def load(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def is_orca(h):
    return ".orca/agent-hooks" in str(h.get("command", ""))


def strip_orca(hooks):
    out = {}
    for ev, groups in (hooks or {}).items():
        kept = [dict(g, hooks=[h for h in g.get("hooks", []) if not is_orca(h)]) for g in groups]
        kept = [g for g in kept if g["hooks"]]
        if kept:
            out[ev] = kept
    return out


def orca_only(hooks):
    out = {}
    for ev, groups in (hooks or {}).items():
        kept = [dict(g, hooks=[h for h in g.get("hooks", []) if is_orca(h)]) for g in groups]
        kept = [g for g in kept if g["hooks"]]
        if kept:
            out[ev] = kept
    return out


def expected(canon, cur, override):
    want = {k: v for k, v in canon.items() if k != "hooks"}
    hooks = strip_orca(canon.get("hooks"))
    for ev, groups in orca_only(cur.get("hooks")).items():
        hooks[ev] = hooks.get(ev, []) + groups
    want["hooks"] = hooks
    want.update(override)
    return want


def comparable(s):
    return {k: (strip_orca(v) if k == "hooks" else v) for k, v in s.items()}


def profiles(root):
    return sorted(p for p in glob.glob(os.path.join(root, "*", "home", "settings.json")) if not os.path.islink(p))


def diff_keys(a, b):
    a, b = comparable(a), comparable(b)
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def pid(p):
    return os.path.basename(os.path.dirname(os.path.dirname(p)))[:8]


def check(quiet=False):
    root, canon_p, ov = paths()
    canon = load(canon_p)
    bad = []
    for p in profiles(root):
        cur = load(p)
        keys = diff_keys(cur, expected(canon, cur, load(os.path.join(ov, pid(p) + ".json"), {})))
        if keys:
            bad.append(f"{pid(p)}: {', '.join(keys)}")
    if bad and not quiet:
        print("계정 프로필 설정이 정본과 다름 — " + " / ".join(bad))
        print("맞추기: python3 ~/.claude/hooks/lib/profile_settings.py sync (계정마다 남길 칸은 먼저 keep)")
    elif bad:
        print("계정 프로필 설정 어긋남(" + " / ".join(bad) + "). profile_settings.py sync 로 맞춤")
    return 1 if bad else 0


def sync(dry):
    root, canon_p, ov = paths()
    canon = load(canon_p)
    for p in profiles(root):
        cur = load(p)
        want = expected(canon, cur, load(os.path.join(ov, pid(p) + ".json"), {}))
        keys = diff_keys(cur, want)
        if not keys:
            continue
        print(f"{'[미리보기] ' if dry else ''}{pid(p)}: {', '.join(keys)} 갱신")
        if dry:
            continue
        bak = f"{p}.bak-{time.strftime('%Y%m%d%H%M%S')}"
        with open(p, encoding="utf-8") as src, open(bak, "w", encoding="utf-8") as dst:
            dst.write(src.read())
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(want, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, p)
    return 0


def keep(prefix, keys):
    root, _, ov = paths()
    found = [p for p in profiles(root) if pid(p) == prefix]
    if not found:
        print(f"프로필 {prefix} 없음", file=sys.stderr)
        return 2
    cur = load(found[0])
    op = os.path.join(ov, prefix + ".json")
    data = load(op, {})
    for k in keys:
        if k == "hooks":
            print("hooks 는 덮어쓰기 대상 아님(정본에서만 옴)", file=sys.stderr)
            return 2
        if k in cur:
            data[k] = cur[k]
    os.makedirs(ov, exist_ok=True)
    with open(op, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"{op} 에 {', '.join(keys)} 저장")
    return 0


def main(argv=None):
    a = sys.argv[1:] if argv is None else argv
    try:
        if a[:1] == ["check"]:
            return check("--quiet" in a)
        if a[:1] == ["sync"]:
            return sync("--dry-run" in a)
        if a[:1] == ["keep"] and len(a) >= 3:
            return keep(a[1], a[2:])
    except (OSError, ValueError) as e:
        print(f"설정 읽기 실패: {e} — 파일이 JSON 인지 확인", file=sys.stderr)
        return 2
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
