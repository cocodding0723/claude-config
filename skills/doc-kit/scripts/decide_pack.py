"""결정 문서의 <script data-runtime="decide"></script> 자리에 assets/decide.js 를 넣음.

    python3 -I decide_pack.py <문서.html>

다시 돌리면 같은 자리를 새 내용으로 바꿈. 자리가 없으면 종료 코드 1.
"""
import re
import sys
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent / "assets" / "decide.js"
SLOT = re.compile(r'(<script\b[^>]*\bdata-runtime="decide"[^>]*>)(.*?)(</script>)', re.S | re.I)


def pack(path):
    page = Path(path).read_text(encoding="utf-8")
    js = RUNTIME.read_text(encoding="utf-8")
    if "</script" in js.lower():
        sys.exit("런타임에 </script 가 있어 넣을 수 없음 — assets/decide.js 확인")
    if not SLOT.search(page):
        sys.exit('자리 없음 — </body> 앞에 <script data-runtime="decide"></script> 를 넣고 다시 실행')
    page = SLOT.sub(lambda m: m.group(1) + "\n" + js + "\n" + m.group(3), page, count=1)
    Path(path).write_text(page, encoding="utf-8")
    print(f"넣음: {RUNTIME.name} → {path}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    pack(sys.argv[1])
