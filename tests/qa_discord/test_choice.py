import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../hubs/scripts"))
import qa_choice  # noqa: E402

D = "100"


def click(card, cid, user=D, values=None):
    return {"type": 3, "id": "i", "token": "t", "guild_id": "g", "channel_id": "th",
            "member": {"user": {"id": user, "username": "u"}}, "data": {"custom_id": cid, "values": values or []},
            "message": {"id": "m", **card}}


class Choice(unittest.TestCase):
    def setUp(self):
        self.sent = []

    def relay(self, *a):
        self.sent.append(a)

    def test_buttons_with_recommend_and_free(self):
        c = qa_choice.card("Q", "bg", ["가", "나"], 2)
        row = c["components"][0]["components"]
        self.assertEqual([b["label"] for b in row], ["가", "나 (추천)", "직접 답하기"])
        self.assertEqual(row[1]["style"], 1)

    def test_many_choices_use_select(self):
        c = qa_choice.card("Q", "", [str(i) for i in range(6)])
        self.assertEqual(c["components"][0]["components"][0]["type"], 3)

    def test_director_pick_updates_and_relays(self):
        c = qa_choice.card("Q", "", ["가", "나"])
        r = qa_choice.handle(click(c, "qachoice:1"), D, self.relay)
        self.assertEqual(r["type"], qa_choice.UPDATE)
        self.assertEqual(r["data"]["embeds"][0]["footer"]["text"], "선택됨: 나")
        self.assertTrue(all(b["disabled"] for b in r["data"]["components"][0]["components"]))
        self.assertEqual(self.sent[0][:2], ("Q", "나"))

    def test_select_pick(self):
        c = qa_choice.card("Q", "", [str(i) for i in range(6)])
        qa_choice.handle(click(c, "qachoice:sel", values=["4"]), D, self.relay)
        self.assertEqual(self.sent[0][1], "4")

    def test_others_and_free_only_get_notice(self):
        c = qa_choice.card("Q", "", ["가"])
        for it in (click(c, "qachoice:0", user="9"), click(c, "qachoice:free")):
            self.assertEqual(qa_choice.handle(it, D, self.relay)["data"]["flags"], qa_choice.EPHEMERAL)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
