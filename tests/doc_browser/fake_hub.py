"""허브·메인 전송 가짜(tests/stall_watch/fake_orca.py) 준비와 보낸 줄 읽기. 확인·승인 시험이 같이 씀.
실제 Orca·터미널·~/.config 는 쓰지 않음."""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE_ORCA = os.path.join(HERE, "..", "stall_watch", "fake_orca.py")
MAINH = "term_0000aaaa-0000-4000-8000-000000000001"
HUBH = "term_0000bbbb-0000-4000-8000-000000000002"


class FakeHub:
    """ServerBase 시험에 섞어 씀. self.env 가 있어야 함"""

    def prepare_hub(self):
        self.fake = os.path.join(self.env.tmp.name, "fake")
        bin_dir = os.path.join(self.env.tmp.name, "bin")
        os.makedirs(self.fake)
        os.makedirs(bin_dir)
        shutil.copy(FAKE_ORCA, os.path.join(bin_dir, "orca"))
        os.chmod(os.path.join(bin_dir, "orca"), 0o755)
        os.environ.update({"LRM_ORCA": os.path.join(bin_dir, "orca"), "FAKE_DIR": self.fake, "LRM_MAIN_ENV": os.path.join(self.env.hub, "main.env"),
                           "HUB_PROC_TABLE": os.path.join(self.env.tmp.name, "no-proc-table")})
        for name in ("workers_retained", "workers_active"):
            self.fwrite(name + ".json", [])
        self.fwrite("terminals.json", [{"handle": HUBH, "title": "알파", "worktreePath": "/x/coord-alpha-hub", "agentIdentity": "claude",
                                        "connected": True, "writable": True, "orphaned": False, "lastOutputAt": 1}])
        with open(os.path.join(self.env.hub, "main.env"), "w", encoding="utf-8") as f:
            f.write(f"MAIN_TERMINAL={MAINH}\n")
        with open(os.path.join(self.env.hub, "hubs.tsv"), "w", encoding="utf-8") as f:
            f.write("alpha\t알파 허브\t-\t-\t-\n")

    def fwrite(self, name, obj):
        with open(os.path.join(self.fake, name), "w", encoding="utf-8") as f:
            json.dump(obj, f)

    def sends(self):
        p = os.path.join(self.fake, "sends.log")
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [ln.rstrip("\n").split("\t", 1) for ln in f if ln.strip()]

    def hub_sends(self):
        return [t for h, t in self.sends() if h == HUBH]

    def main_sends(self):
        """메인 받은 편지함(main.jsonl)의 본문 목록. 메인 터미널로는 아무것도 가지 않아야 함"""
        self.assertEqual([t for h, t in self.sends() if h == MAINH], [], "메인 터미널 입력창으로 보냄")
        p = os.path.join(self.env.hub, "hub-inbox", "main.jsonl")
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return [json.loads(ln)["text"] for ln in f if ln.strip()]
