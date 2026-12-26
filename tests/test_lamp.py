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

    def test_outings_go_into_chat_window(self):
        records = [
            rec(0, "user", "聊天", "s1", "2026-12-18T12:00:00+0000"),
            rec(1, "assistant", "回", "s1", "2026-12-18T12:00:05+0000"),
            {**rec(2, "user", "出门的时间到了", None, "2026-12-18T23:53:00+0000"), "kind": "outing"},
            {**rec(3, "assistant", "去花园转了一圈", "o1", "2026-12-18T23:59:00+0000"), "kind": "outing"},
            rec(4, "user", "又来聊", "s1", "2026-12-19T06:00:00+0000"),
            {**rec(5, "user", "新版：在聊天那本里出门", "s1", "2026-12-19T07:00:00+0000"), "kind": "outing"},
        ]
        ws = windows_from(records)
        self.assertEqual([w["window"] for w in ws], ["灯1"])
        self.assertEqual(len(ws[0]["messages"]), 6)
        self.assertTrue(ws[0]["name"].startswith("灯 · "))

    def test_old_outing_after_last_chat_follows_previous(self):
        records = [
            rec(0, "user", "聊天", "s1", "2026-12-24T11:00:00+0000"),
            {**rec(1, "assistant", "去岛上了", "o1", "2026-12-24T12:10:00+0000"), "kind": "outing"},
        ]
        ws = windows_from(records)
        self.assertEqual([w["window"] for w in ws], ["灯1"])
        self.assertEqual(len(ws[0]["messages"]), 2)


if __name__ == "__main__":
    unittest.main()
