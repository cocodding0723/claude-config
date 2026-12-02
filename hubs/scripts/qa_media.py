#!/usr/bin/env python3
"""QA 첨부 영상·음성 읽기: 장면 변화 프레임 추출(ffmpeg) + 한국어 받아쓰기(whisper.cpp) → 시각별 줄 목록.

요청 때만 실행하고 상주 모델은 없음. 받아쓰기 모델은 whisper large-v3-turbo q5_0(한국어 지원, 547MB, 1분 음성 수 초).
Orca 받아쓰기의 Parakeet TDT v3 는 유럽 25개 언어 전용이라 한국어 불가, 그 Silero VAD gguf 는 whisper.cpp 형식과 달라 쓰지 않음.
프레임은 out_dir 에 JPEG 로 남겨 코디네이터가 그림으로 열어 봄. 도구·모델이 없으면 그 부분만 빠지고 오류 종류를 결과에 적음.
명령: qa_media.py <파일> [출력 폴더]
"""
import os
import re
import subprocess
import sys
import tempfile

MODEL = os.environ.get("LRM_QA_WHISPER_MODEL") or os.path.expanduser("~/.config/lrm-hubs/models/ggml-large-v3-turbo-q5_0.bin")
FFMPEG, WHISPER = "/opt/homebrew/bin/ffmpeg", "/opt/homebrew/bin/whisper-cli"
SCENE = 0.3  # 장면 변화 문턱(0~1). 낮추면 프레임이 많아짐
FRAMES_MAX = 8
TIMEOUT_S = 600
VIDEO_EXT = (".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi")
AUDIO_EXT = (".mp3", ".m4a", ".wav", ".ogg", ".oga", ".aac", ".flac", ".opus")
LINE_RE = re.compile(r"^\[(\d+):(\d+):(\d+)\.\d+ --> [^\]]+\]\s*(.*)$")


def kind(name: str, content_type: str = "") -> str:
    """'video' | 'audio' | ''"""
    ct, ext = (content_type or "").split("/")[0], os.path.splitext(name.lower())[1]
    if ct == "video" or ext in VIDEO_EXT:
        return "video"
    if ct == "audio" or ext in AUDIO_EXT:
        return "audio"
    return ""


def stamp(sec: float) -> str:
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"


def run(args: list) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT_S)


def frames(path: str, out_dir: str) -> list:
    """(초, 파일) 목록. 첫 프레임 + 장면 변화 프레임, 최대 FRAMES_MAX"""
    res = run([FFMPEG, "-hide_banner", "-y", "-i", path, "-vf", f"select='eq(n\\,0)+gt(scene\\,{SCENE})',showinfo",
               "-vsync", "vfr", "-frames:v", str(FRAMES_MAX), "-q:v", "3", os.path.join(out_dir, "frame_%02d.jpg")])
    times = [float(t) for t in re.findall(r"pts_time:([\d.]+)", res.stderr)]
    files = sorted(f for f in os.listdir(out_dir) if f.startswith("frame_"))
    return [(t, os.path.join(out_dir, f)) for t, f in zip(times, files)]


def transcribe(path: str) -> list:
    """(초, 문장) 목록. 소리 없음·실패면 빈 목록"""
    with tempfile.TemporaryDirectory() as tmp:
        wav = os.path.join(tmp, "a.wav")
        if run([FFMPEG, "-hide_banner", "-y", "-i", path, "-vn", "-ar", "16000", "-ac", "1", wav]).returncode != 0:
            return []
        res = run([WHISPER, "-m", MODEL, "-l", "ko", "-f", wav])
    out = []
    for ln in res.stdout.splitlines():
        m = LINE_RE.match(ln.strip())
        if m and m.group(4).strip():
            out.append((int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)), m.group(4).strip()))
    return out


def analyze(path: str, out_dir: str, what: str) -> str:
    """시각순 줄 목록 텍스트. what 은 kind() 값"""
    os.makedirs(out_dir, exist_ok=True)
    rows, notes = [], []
    if what == "video":
        try:
            rows += [(t, f"[화면] {f}") for t, f in frames(path, out_dir)]
        except (OSError, subprocess.TimeoutExpired) as err:
            notes.append(f"프레임 추출 실패 {type(err).__name__}")
    if not os.path.exists(MODEL):
        notes.append("받아쓰기 모델 없음")
    else:
        try:
            rows += [(t, f"[음성] {s}") for t, s in transcribe(path)]
        except (OSError, subprocess.TimeoutExpired) as err:
            notes.append(f"받아쓰기 실패 {type(err).__name__}")
    rows.sort(key=lambda r: r[0])
    lines = [f"{stamp(t)} {s}" for t, s in rows] or ["(추출된 화면·음성 없음)"]
    return "\n".join(lines + [f"※ {n}" for n in notes])


def from_bytes(data: bytes, name: str, out_dir: str, what: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    src = os.path.join(out_dir, "source" + (os.path.splitext(name)[1] or ".bin"))
    with open(src, "wb") as f:
        f.write(data)
    return analyze(src, out_dir, what)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("사용: qa_media.py <파일> [출력 폴더]", file=sys.stderr)
        sys.exit(2)
    p = sys.argv[1]
    print(analyze(p, sys.argv[2] if len(sys.argv) > 2 else tempfile.mkdtemp(), kind(p) or "video"))
