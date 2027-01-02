import unittest

from river.cc import windows_from


class CCTest(unittest.TestCase):
    def test_sessions_become_cc_windows_in_time_order(self):
        recs = [
            {"uuid": "b1", "sid": "s2", "ts": "2027-01-02T14:00:00.000Z", "role": "user", "text": "走流程", "tools": []},
            {"uuid": "a1", "sid": "s1", "ts": "2027-01-01T10:00:00.000Z", "role": "user", "text": "先做备份", "tools": []},
            {"uuid": "a2", "sid": "s1", "ts": "2027-01-01T10:00:09.000Z", "role": "assistant", "text": "好", "tools": ["Bash"], "title": "前端 session"},
        ]
        ws = windows_from(recs)
        self.assertEqual([w["window"] for w in ws], ["CC1", "CC2"])
        self.assertEqual(ws[0]["uuid"], "cc-s1")
        self.assertEqual(ws[0]["name"], "CC · 前端 session")
        self.assertEqual([m["sender"] for m in ws[0]["messages"]], ["human", "assistant"])
        self.assertEqual(ws[0]["messages"][1]["blocks"][1], {"type": "tool_use", "name": "Bash"})
        self.assertEqual(ws[0]["messages"][0]["created_at"], "2027-01-01T10:00:00.000+00:00")


if __name__ == "__main__":
    unittest.main()
