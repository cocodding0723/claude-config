import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../hubs/scripts"))
import qa_deploy  # noqa: E402
import qa_deploy_bot as d  # noqa: E402

ENV = {"DISCORD_USER_ID": "1", "DIRECTOR_ID": "2"}
PLAN = {"current": "0.1.3", "next": "0.1.4", "commits": ["abcdef123 feat: 하나"]}


def cmd(user, name="배포"):
    return {"type": 2, "id": "i", "token": "t", "application_id": "app", "member": {"user": {"id": user}}, "data": {"name": name, "options": []}}


def click(user, cid):
    c = d.card("dev", PLAN)
    return {"type": 3, "channel_id": "ch", "member": {"user": {"id": user, "username": "u"}}, "data": {"custom_id": cid}, "message": {"id": "m", **c}}


class DeployBot(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(qa_deploy, "load_conf", side_effect=OSError)
        p.start()
        self.addCleanup(p.stop)

    def test_both_names_recognised_and_registered(self):
        self.assertEqual([c["name"] for c in d.COMMAND_DEFS], ["deploy", "배포"])
        self.assertTrue(d.is_deploy(cmd("1", "deploy")) and d.is_deploy(cmd("1")))

    def test_others_denied_ephemeral_without_work(self):
        for it in (cmd("9"), click("9", "deploy:go:dev")):
            reply, after = d.handle(it, ENV, None, print)
            self.assertEqual((reply["data"]["flags"], after), (d.EPHEMERAL, None))

    def test_allowed_command_defers_then_fills_card(self):
        api = mock.Mock()
        reply, after = d.handle(cmd("2"), ENV, api, print)
        self.assertEqual(reply["type"], d.DEFER)
        with mock.patch.object(qa_deploy, "prepare", return_value=PLAN), mock.patch.object(qa_deploy, "load_conf", return_value={}):
            after()
        body = api.call.call_args[0][2]
        self.assertIn("0.1.3 → 0.1.4", body["embeds"][0]["description"])

    def test_cancel_disables_without_start(self):
        reply, after = d.handle(click("1", "deploy:cancel:dev"), ENV, None, print)
        self.assertIsNone(after)
        self.assertTrue(all(b["disabled"] for b in reply["data"]["components"][0]["components"]))

    def test_go_starts_runner_in_thread(self):
        api = mock.Mock()
        api.call.return_value = {"id": "th"}
        reply, after = d.handle(click("1", "deploy:preview:dev"), ENV, api, print)
        with mock.patch("subprocess.Popen") as pop, mock.patch("builtins.open", mock.mock_open()):
            after()
        args = pop.call_args[0][0]
        self.assertEqual(args[2:7], ["run", "--branch", "dev", "--thread", "th"])
        self.assertIn("--preview", args)


    def test_other_channel_only_gets_notice(self):
        with mock.patch.object(qa_deploy, "load_conf", return_value={"channel": "777"}):
            reply, after = d.handle(cmd("1"), ENV, None, print)
        self.assertEqual((reply["data"]["content"], after), ("배포는 <#777> 에서", None))


class Version(unittest.TestCase):
    def test_next_version_rules(self):
        self.assertEqual(qa_deploy.next_version("0.1.3", ["v0.1.2", "v0.1.3"]), "0.1.4")
        self.assertEqual(qa_deploy.next_version("0.2.0", ["v0.1.3"]), "0.2.0")
        with self.assertRaises(qa_deploy.Fail):
            qa_deploy.next_version("0.1.5", ["v0.1.3"])


if __name__ == "__main__":
    unittest.main()
