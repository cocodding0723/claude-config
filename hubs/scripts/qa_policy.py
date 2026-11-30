"""수정 자동 시작 정책 표(qa-fix-policy.tsv) 읽기. qa_bot(큐 기록)과 qa_fix(실행기)가 같은 표를 씀.

형식: 키<TAB>값<TAB>설명, '#' 줄·빈 줄 무시. 같은 키 반복 = 목록. 값 해석 실패는 PolicyError.
"""
import os


class PolicyError(Exception):
    pass


class Policy:
    def __init__(self, path: str) -> None:
        self.rows: dict = {}
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError as err:
            raise PolicyError(f"정책 표 읽기 실패({err.strerror}) — LRM_QA_FIX_POLICY·hubs/qa-fix-policy.tsv 설치 확인") from None
        for ln in lines:
            cells = ln.split("\t")
            if not ln.strip() or ln.lstrip().startswith("#") or len(cells) < 2 or not cells[1].strip():
                continue
            self.rows.setdefault(cells[0].strip(), []).append(cells[1].strip())

    def text(self, key: str) -> str:
        if key not in self.rows:
            raise PolicyError(f"정책 표에 없는 키: {key}")
        return self.rows[key][0]

    def num(self, key: str) -> int:
        try:
            return int(self.text(key))
        except ValueError:
            raise PolicyError(f"정책 표 값이 정수가 아님: {key}") from None

    def items(self, key: str) -> list:
        return list(self.rows.get(key, []))


def default_path(root: str) -> str:
    return os.environ.get("LRM_QA_FIX_POLICY") or os.path.join(root, "qa-fix-policy.tsv")
