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


if __name__ == "__main__":
    unittest.main()
