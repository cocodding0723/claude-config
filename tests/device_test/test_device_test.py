"""device_test.py 시험: 시리얼 묶기·잠금·설치 실패 안내·사용법 오류. 가짜 adb 와 임시 잠금 폴더만 씀."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

REPO = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
TOOL = os.path.join(REPO, "hubs", "scripts", "device_test.py")
sys.path.insert(0, os.path.join(REPO, "hubs", "scripts"))
import pr_smoke_core as core  # noqa: E402
import pr_smoke_judge as judge  # noqa: E402

# 같은 기기 S1 이 mDNS·IP 두 줄, S2 는 USB 한 줄
FAKE = textwrap.dedent("""\
    #!/bin/sh
    [ "$1" = "-s" ] && { DEV="$2"; shift 2; }
    case "$1" in
      devices) printf 'List of devices attached\\nadb-S1-abc._adb-tls-connect._tcp device model:A\\n10.0.0.5:4000 device model:A\\nS2 device model:B\\n' ;;
      shell)
        shift
        case "$*" in
          "getprop ro.serialno") echo S1 ;;
          *dumpsys*) echo "versionName=9.9" ;;
        esac ;;
      connect) echo "$2" > "$FAKE_CONNECT_LOG"; echo "failed to connect" ;;
      logcat)
        printf '12-16 23:00:00.000 I/Unity   ( 1234): 깨진 바이트 \\376 뒤\\n'
        printf '12-16 23:00:01.000 E/AndroidRuntime( 1234): FATAL EXCEPTION: main\\n' ;;
      install) if [ -n "$FAKE_INSTALL_FAIL" ]; then echo "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]" >&2; exit 1; fi; echo Success ;;
    esac
    """)


class DeviceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        adb = os.path.join(self.tmp.name, "adb")
        with open(adb, "w") as f:
            f.write(FAKE)
        os.chmod(adb, 0o755)
        self.apk = os.path.join(self.tmp.name, "a.apk")
        open(self.apk, "w").close()
        self.env = dict(os.environ, LRM_ADB=adb, LRM_DEVICE_LOCK_DIR=os.path.join(self.tmp.name, "locks"), LRM_DEVICE_RETRY_S="0", LRM_DEVICE_TABLE=os.path.join(self.tmp.name, "none.tsv"))
        self.env["LRM_ADB_PORT"] = "0"

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, *args, **env):
        p = subprocess.run([sys.executable, TOOL, *args], capture_output=True, text=True, env=dict(self.env, **env))
        return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else {})

    def test_same_device_two_lines_is_one(self):
        rc, r = self.run_tool("devices")
        self.assertEqual(rc, 0)
        self.assertEqual([d["serial"] for d in r["devices"]], ["S1", "S2"])
        s1 = r["devices"][0]
        self.assertEqual(len(s1["transports"]), 2)
        self.assertEqual(s1["id"], "adb-S1-abc._adb-tls-connect._tcp")  # mDNS 를 IP 보다 먼저

    def test_lock_excludes_other_owner(self):
        self.assertEqual(self.run_tool("lock", "acquire", "--serial", "S1", "--owner", "a")[0], 0)
        rc, r = self.run_tool("lock", "acquire", "--serial", "S1", "--owner", "b")
        self.assertEqual(rc, 3)
        self.assertIn("조치", r["error"])
        rc, _ = self.run_tool("install", "--serial", "S1", "--owner", "b", "--apk", self.apk)
        self.assertEqual(rc, 4)
        self.assertEqual(self.run_tool("lock", "release", "--serial", "S1", "--owner", "b")[0], 4)
        self.assertEqual(self.run_tool("lock", "release", "--serial", "S1", "--owner", "a")[0], 0)
        self.assertEqual(self.run_tool("lock", "acquire", "--serial", "S1", "--owner", "b")[0], 0)

    def test_any_picks_free_device(self):
        self.run_tool("lock", "acquire", "--serial", "S1", "--owner", "a")
        rc, r = self.run_tool("lock", "acquire", "--serial", "any", "--owner", "b")
        self.assertEqual((rc, r["lock"]["serial"]), (0, "S2"))
        rc, _ = self.run_tool("lock", "acquire", "--serial", "any", "--owner", "c")
        self.assertEqual(rc, 3)

    def test_expired_lease_is_taken(self):
        self.run_tool("lock", "acquire", "--serial", "S1", "--owner", "a", LRM_DEVICE_LEASE_S="-1")
        self.assertEqual(self.run_tool("lock", "acquire", "--serial", "S1", "--owner", "b")[0], 0)

    def test_logs_survive_broken_bytes(self):
        out = os.path.join(self.tmp.name, "log.txt")
        self.run_tool("lock", "acquire", "--serial", "S2", "--owner", "a")
        rc, r = self.run_tool("logs", "--serial", "S2", "--owner", "a", "--filter", "all", "--out", out)
        self.assertEqual(rc, 0, r)
        with open(out, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("깨진 바이트 \ufffd 뒤", text)
        pol = core.Policy(os.path.join(REPO, "hubs", "pr-smoke.tsv"))
        errors, _ = judge.log_errors(text, pol, pol.text("app"))
        self.assertEqual(len(errors), 1)  # 깨진 줄이 있어도 크래시 줄은 판정에 걸림

    def test_fetch_check_does_not_download(self):
        gh = os.path.join(self.tmp.name, "gh")
        log = os.path.join(self.tmp.name, "gh.log")
        with open(gh, "w") as f:
            f.write(textwrap.dedent("""\
                #!/bin/sh
                echo "$1 $2" >> "$FAKE_GH_LOG"
                case "$1 $2" in
                  "run list") echo '[{"databaseId": 7, "headBranch": "release/x", "displayTitle": "app build dev v1"}]' ;;
                  api*) echo android-dev-build-1 ;;
                esac
                """))
        os.chmod(gh, 0o755)
        env = {"PATH": self.tmp.name + os.pathsep + os.environ["PATH"], "FAKE_GH_LOG": log}
        rc, r = self.run_tool("fetch", "--check", "--out", os.path.join(self.tmp.name, "apk"), **env)
        self.assertEqual((rc, r["run"], r["artifact"]), (0, "7", "android-dev-build-1"))
        with open(log) as f:
            self.assertNotIn("run download", f.read())

    def test_wrap_releases_and_passes_rc(self):
        rc, r = self.run_tool("lock", "--serial", "S2", "--owner", "w", "--", "sh", "-c", 'test "$LRM_DEVICE_SERIAL" = S2 && exit 7')
        self.assertEqual((rc, r["rc"]), (7, 7))
        self.assertEqual(self.run_tool("lock", "status")[1]["locks"], [])

    def test_install_needs_lock_and_reports_signature(self):
        self.assertEqual(self.run_tool("install", "--serial", "S2", "--owner", "a", "--apk", self.apk)[0], 4)
        self.run_tool("lock", "acquire", "--serial", "S2", "--owner", "a")
        rc, r = self.run_tool("install", "--serial", "S2", "--owner", "a", "--apk", self.apk)
        self.assertEqual((rc, r["version"]), (0, "9.9"))
        rc, r = self.run_tool("install", "--serial", "S2", "--owner", "a", "--apk", self.apk, FAKE_INSTALL_FAIL="1")
        self.assertEqual(rc, 5)
        self.assertIn("서명", r["error"])

    def test_missing_device_tries_saved_addr(self):
        log = os.path.join(self.tmp.name, "connect.log")
        os.makedirs(os.path.join(self.env["LRM_DEVICE_LOCK_DIR"], ".addr"))
        with open(os.path.join(self.env["LRM_DEVICE_LOCK_DIR"], ".addr", "GONE"), "w") as f:
            f.write("10.0.0.9:5555")
        self.run_tool("lock", "acquire", "--serial", "GONE", "--owner", "a")
        rc, r = self.run_tool("screenshot", "--serial", "GONE", "--owner", "a", "--out", os.path.join(self.tmp.name, "s.png"), FAKE_CONNECT_LOG=log)
        self.assertEqual(rc, 3)
        self.assertIn("원인", r["error"])
        with open(log) as f:
            self.assertEqual(f.read().strip(), "10.0.0.9:5555")

    def test_table_is_allowlist_and_addr_source(self):
        tbl = os.path.join(self.tmp.name, "dev.tsv")
        log = os.path.join(self.tmp.name, "connect.log")
        with open(tbl, "w") as f:
            f.write("S2\t\tB\nGONE\t10.0.0.7:4444\tX\n")
        rc, r = self.run_tool("lock", "acquire", "--serial", "S1", "--owner", "a", LRM_DEVICE_TABLE=tbl)
        self.assertEqual(rc, 2)
        rc, r = self.run_tool("lock", "acquire", "--serial", "any", "--owner", "a", LRM_DEVICE_TABLE=tbl)
        self.assertEqual(r["lock"]["serial"], "S2")
        self.run_tool("lock", "acquire", "--serial", "GONE", "--owner", "a", LRM_DEVICE_TABLE=tbl)
        self.run_tool("stop", "--serial", "GONE", "--owner", "a", LRM_DEVICE_TABLE=tbl, FAKE_CONNECT_LOG=log)
        with open(log) as f:
            self.assertEqual(f.read().strip(), "10.0.0.7:4444")

    def test_usage_errors(self):
        self.assertEqual(self.run_tool("lock", "acquire", "--serial", "S1")[0], 2)
        p = subprocess.run([sys.executable, TOOL, "--help"], capture_output=True, text=True)
        self.assertIn("종료:", p.stdout)


if __name__ == "__main__":
    unittest.main()
