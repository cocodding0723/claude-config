"""PR 스모크 시험 공용: 정책 표 경로·임시 작업 폴더·가짜 gh"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPTS = os.path.join(HERE, "../../hubs/scripts")
POLICY = os.path.join(HERE, "../../hubs/pr-smoke.tsv")
sys.path.insert(0, SCRIPTS)


def hub(test):
    """정책 표를 복사한 임시 작업 폴더. 시험 끝에 지움"""
    root = tempfile.mkdtemp(prefix="pr-smoke-")
    shutil.copy(POLICY, os.path.join(root, "pr-smoke.tsv"))
    test.addCleanup(shutil.rmtree, root, True)
    old = os.environ.get("LRM_PR_SMOKE_POLICY")
    os.environ.pop("LRM_PR_SMOKE_POLICY", None)
    test.addCleanup(lambda: old is not None and os.environ.__setitem__("LRM_PR_SMOKE_POLICY", old))
    return root


def edit_policy(root, **values):
    """키 값 바꾸기(첫 줄만). 값이 None 이면 그 키 줄 전부 지움"""
    path = os.path.join(root, "pr-smoke.tsv")
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    out, done = [], set()
    for ln in lines:
        key = ln.split("\t", 1)[0]
        if key in values:
            if values[key] is None or key in done:
                continue
            cells = ln.split("\t")
            cells[1] = values[key]
            ln = "\t".join(cells)
            done.add(key)
        out.append(ln)
    for key, val in values.items():
        if val is not None and key not in done:
            out.append(f"{key}\t{val}\t")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")


class FakeGh:
    def __init__(self, prs, docs=None):
        self.prs, self.docs, self.calls = prs, docs or {}, []

    def list(self, repo, base, author, since, limit):
        self.calls.append((repo, base, author, since))
        return self.prs

    def raw(self, repo, path, ref):
        if path not in self.docs:
            raise OSError("missing")
        return self.docs[path]


def pr(number, merged="2026-12-09T03:00:00Z", files=("Assets/Game/Shop/ShopView.cs",), body="", title="t"):
    return {"number": number, "title": title, "url": f"https://example.invalid/pull/{number}", "mergedAt": merged,
            "body": body, "files": [{"path": p} for p in files], "mergeCommit": {"oid": "abc"}, "headRefName": "b"}
