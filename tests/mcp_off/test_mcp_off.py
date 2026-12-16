import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "hubs", "scripts"))
import mcp_off  # noqa: E402


class McpOff(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.table = os.path.join(self.dir, "t.tsv")
        with open(self.table, "w") as f:
            f.write("# 주석\n/bots/ops\tclaude.ai Slack,claude.ai Notion\n")
        self.cfg = os.path.join(self.dir, "c.json")
        with open(self.cfg, "w") as f:
            json.dump({"projects": {"/bots/ops": {"disabledMcpServers": ["claude.ai Slack", "claude.ai Docs"], "x": 1}}, "keep": True}, f)

    def load(self):
        with open(self.cfg) as f:
            return json.load(f)

    def test_dry_run_changes_nothing(self):
        before = self.load()
        self.assertEqual(mcp_off.main(["--table", self.table, "--config", self.cfg]), 0)
        self.assertEqual(self.load(), before)

    def test_apply_adds_missing_keeps_rest_and_is_idempotent(self):
        mcp_off.main(["--apply", "--table", self.table, "--config", self.cfg])
        d = self.load()
        self.assertEqual(sorted(d["projects"]["/bots/ops"]["disabledMcpServers"]), ["claude.ai Notion", "claude.ai Slack"])
        self.assertEqual(d["projects"]["/bots/ops"]["x"], 1)
        self.assertTrue(d["keep"])
        self.assertEqual(mcp_off.plan(d, mcp_off.rows(self.table)), {})

    def test_server_removed_from_table_is_turned_back_on(self):
        with open(self.table, "w") as f:
            f.write("/bots/ops\tclaude.ai Notion\n")
        mcp_off.main(["--apply", "--table", self.table, "--config", self.cfg])
        self.assertEqual(self.load()["projects"]["/bots/ops"]["disabledMcpServers"], ["claude.ai Notion"])

    def test_bad_table_is_2(self):
        with open(self.table, "w") as f:
            f.write("/only-folder\n")
        self.assertEqual(mcp_off.main(["--table", self.table, "--config", self.cfg]), 2)

    def test_repo_table_parses(self):
        self.assertTrue(mcp_off.rows(mcp_off.TABLE))


if __name__ == "__main__":
    unittest.main()
