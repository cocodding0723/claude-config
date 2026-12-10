"""PR 스모크가 쓰는 환경 파일 읽기(12-10 되살림, 00b2cf66 이전 qa_notify 에서 load_env 만)."""


def load_env(path: str) -> dict:
    """KEY=VALUE 환경 파일 → dict(export·따옴표 제거)"""
    values = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.removeprefix("export ").strip()] = value.strip().strip('"').strip("'")
    return values
