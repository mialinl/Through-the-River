import unittest

from river.lamp import windows_from


def rec(n, role, text, sid, ts):
    return {"n": n, "role": role, "text": text, "sid": sid, "ts": ts, "model": "Opus 5.5"}


class LampTest(unittest.TestCase):
    def test_group_by_session_and_fill_first_line(self):
        records = [
            rec(0, "user", "第一句（新会话还没有会话号）", None, "2026-12-16T12:00:00+0000"),
            rec(1, "assistant", "回第一句", "s1", "2026-12-16T12:00:05+0000"),
            rec(2, "user", "续接以后", "s2", "2026-12-17T01:00:00+0000"),
            rec(3, "assistant", "接着说", "s2", "2026-12-17T01:00:04+0000"),
        ]
        ws = windows_from(records)
        self.assertEqual([w["window"] for w in ws], ["灯1", "灯2"])
        self.assertEqual(ws[0]["uuid"], "lamp-s1")
        self.assertEqual([m["sender"] for m in ws[0]["messages"]], ["human", "assistant"])
        self.assertEqual(ws[0]["messages"][0]["created_at"], "2026-12-16T12:00:00+00:00")
        self.assertEqual(ws[1]["name"], "灯 · 2026-12-17")
        self.assertNotIn("model", ws[0]["messages"][0])
        self.assertEqual(ws[0]["messages"][1]["model"], "Opus 5.5")

    def test_outing_windows_are_separate(self):
        records = [
            rec(0, "user", "聊天", "s1", "2026-12-18T12:00:00+0000"),
            rec(1, "assistant", "回", "s1", "2026-12-18T12:00:05+0000"),
            {**rec(2, "user", "出门的时间到了", None, "2026-12-18T23:53:00+0000"), "kind": "outing"},
            {**rec(3, "assistant", "去花园转了一圈", "o1", "2026-12-18T23:59:00+0000"), "kind": "outing"},
            rec(4, "user", "又来聊", "s1", "2026-12-19T06:00:00+0000"),
        ]
        ws = windows_from(records)
        self.assertEqual(sorted(w["window"] for w in ws), ["出门1", "灯1"])
        o = next(w for w in ws if w["window"] == "出门1")
        self.assertTrue(o["name"].startswith("出门 · "))
        self.assertEqual(len(o["messages"]), 2)


    def test_outing_prompt_logged_with_chat_sid_goes_back_to_outing(self):
        # 旧版灯把出门第一句记成了聊天的会话号
        records = [
            rec(0, "user", "聊天", "s1", "2026-12-24T11:00:00+0000"),
            {**rec(1, "user", "出门的时间到了", "s1", "2026-12-24T12:00:00+0000"), "kind": "outing"},
            {**rec(2, "assistant", "去岛上了", "o1", "2026-12-24T12:10:00+0000"), "kind": "outing"},
            rec(3, "assistant", "回聊天", "s1", "2026-12-24T12:20:00+0000"),
        ]
        ws = windows_from(records)
        chat = next(w for w in ws if w["window"].startswith("灯"))
        out = next(w for w in ws if w["window"].startswith("出门"))
        self.assertEqual([m["text"] for m in chat["messages"]], ["聊天", "回聊天"])
        self.assertEqual([m["text"] for m in out["messages"]], ["出门的时间到了", "去岛上了"])
        self.assertTrue(chat["name"].startswith("灯 · "))


if __name__ == "__main__":
    unittest.main()
