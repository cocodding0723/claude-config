#!/usr/bin/env python3
"""문서 첨부 → 모바일에서 바로 보는 이미지 미리보기.

HTML 은 휴대폰 폭 스크린샷 몇 장, PUML 은 PNG 렌더, 영상은 썸네일, 이미지는 그대로.
PDF·MD 등 나머지는 이미지로 만들지 않고 원본 경로를 링크 줄로만 남김(모바일에서 열기 힘든 파일을 첨부로 보내지 않음).
변환 도구(Chrome·plantuml·ffmpeg)가 없거나 실패하면 그 파일은 링크로만 남기고 경고 → 보고 전달은 막지 않음.

환경: LRM_CHROME Chrome 실행 파일(기본 /Applications/Google Chrome.app) · LRM_PREVIEW_PAGES HTML 장수(기본 3)
"""
import argparse
import os
import subprocess
import sys

WIDTH, PAGE_H, SCALE = 390, 844, 2  # iPhone 14 화면 크기(CSS px)·배율
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
VIDEO_EXTS = (".mp4", ".mov", ".webm", ".mkv")
HTML_EXTS = (".html", ".htm")
DIAGRAM_EXTS = (".puml", ".plantuml", ".pu")
MAX_IMAGES = 20  # orca bot item comment 한 번의 이미지 상한
TIMEOUT = 90


def chrome() -> str:
    return os.environ.get("LRM_CHROME") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def pages() -> int:
    try:
        return max(1, int(os.environ.get("LRM_PREVIEW_PAGES", "3")))
    except ValueError:
        return 3


def _run(args: list) -> bool:
    try:
        return subprocess.run(args, capture_output=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def split(png: str, out_prefix: str, n: int) -> list:
    """긴 스크린샷을 화면 높이로 잘라 n 장까지. 빈 꼬리(단색)는 버림. PIL 이 없으면 통째 1장"""
    try:
        from PIL import Image
    except ImportError:
        return [png]
    img = Image.open(png).convert("RGB")
    h = PAGE_H * SCALE
    out = []
    for i in range(n):
        if i * h >= img.height:
            break
        part = img.crop((0, i * h, img.width, min((i + 1) * h, img.height)))
        lo, hi = part.convert("L").getextrema()
        if i and lo == hi:
            break
        path = f"{out_prefix}-{i + 1}.png"
        part.save(path)
        out.append(path)
    return out


def html(src: str, out_dir: str) -> list:
    base = os.path.join(out_dir, os.path.splitext(os.path.basename(src))[0])
    full = base + "-full.png"
    n = pages()
    ok = _run([chrome(), "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
               f"--force-device-scale-factor={SCALE}", f"--window-size={WIDTH},{PAGE_H * n}",
               f"--screenshot={full}", "file://" + os.path.abspath(src)])
    if not ok or not os.path.exists(full):
        return []
    parts = split(full, base, n)
    if parts != [full]:
        os.remove(full)
    return parts


def diagram(src: str, out_dir: str) -> list:
    if not _run(["plantuml", "-tpng", "-o", os.path.abspath(out_dir), src]):
        return []
    stem = os.path.splitext(os.path.basename(src))[0]
    return sorted(os.path.join(out_dir, f) for f in os.listdir(out_dir) if f.startswith(stem) and f.endswith(".png"))


def video(src: str, out_dir: str) -> list:
    out = os.path.join(out_dir, os.path.splitext(os.path.basename(src))[0] + "-thumb.png")
    # 첫 프레임은 검은 화면이 잦아 1초 지점. 짧은 영상이면 처음 프레임으로 다시
    for at in ("1", "0"):
        if _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", at, "-i", src, "-frames:v", "1", "-vf", "scale=720:-2", out]) and os.path.exists(out):
            return [out]
    return []


def convert(src: str, out_dir: str) -> list:
    ext = os.path.splitext(src)[1].lower()
    if ext in IMAGE_EXTS:
        return [src]
    sub = os.path.join(out_dir, str(abs(hash(src)) % 10**8))
    os.makedirs(sub, exist_ok=True)
    if ext in HTML_EXTS:
        return html(src, sub)
    if ext in DIAGRAM_EXTS:
        return diagram(src, sub)
    if ext in VIDEO_EXTS:
        return video(src, sub)
    return []


def previews(files, out_dir: str) -> tuple:
    """(첨부할 이미지 목록, 링크로만 남길 원본 목록). 이미지는 상한까지"""
    images, links = [], []
    for f in files:
        src = os.path.expanduser(f)
        ext = os.path.splitext(src)[1].lower()
        got = convert(src, out_dir) if os.path.isfile(src) else []
        if not got and ext in HTML_EXTS + DIAGRAM_EXTS + VIDEO_EXTS:
            sys.stderr.write(f"경고: 미리보기 변환 실패 {os.path.basename(src)} — 링크로만 남김(Chrome·plantuml·ffmpeg 확인)\n")
        images += got
        if ext not in IMAGE_EXTS:
            links.append(f)
    return images[:MAX_IMAGES], links


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="doc_preview.py", description="문서 첨부를 모바일용 미리보기 이미지로 변환")
    p.add_argument("--out", required=True, help="이미지 저장 폴더")
    p.add_argument("files", nargs="+")
    a = p.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    images, links = previews(a.files, a.out)
    for i in images:
        print(f"image\t{i}")
    for link in links:
        print(f"link\t{link}")
    return 0 if images or not a.files else 1


if __name__ == "__main__":
    sys.exit(main())
