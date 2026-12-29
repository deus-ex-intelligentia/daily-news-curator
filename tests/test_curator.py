import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import curator as c


class SourceTests(unittest.TestCase):
    def test_geeknews_fallback_is_labeled_latest(self):
        atom = '''<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>Topic</title><link rel="alternate" href="https://news.hada.io/topic?id=1"/>
        <content>&lt;ul&gt;&lt;li&gt;First fact.&lt;/li&gt;&lt;li&gt;Second fact.&lt;/li&gt;&lt;/ul&gt;</content>
        </entry></feed>'''
        web = Mock()
        web.html.side_effect = [requests.HTTPError(), atom]
        stories, note = c.geeknews(web, 5)
        self.assertIn("Latest RSS", note)
        self.assertEqual(stories[0].summary, "First fact.")


class DeliveryTests(unittest.TestCase):
    def test_complete_entry_moves_to_next_message(self):
        entry = "Tesla update\nhttps://x.com/elonmusk/status/123"
        prefix = "First section\n\n"
        self.assertEqual(c.chunks(prefix + entry, len(entry)), [prefix, entry])

    def test_unicode_message_limits(self):
        text = "Hello 🐍 한글\n" * 1500
        parts = c.chunks(text)
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(len(p.encode("utf-16-le")) // 2 <= 3800 for p in parts))

    def test_telegram_errors_do_not_expose_token(self):
        token = "secret-token"
        with patch.object(c.requests, "post", side_effect=requests.ConnectionError(token)):
            with self.assertRaises(RuntimeError) as error:
                c.telegram(token, "sendMessage", {})
        self.assertNotIn(token, str(error.exception))

    def test_send_resumes_then_skips_confirmed_messages(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(c, "ROOT", Path(directory)), \
                 patch.dict(c.os.environ, {"TELEGRAM_BOT_TOKEN": "test", "TELEGRAM_CHAT_ID": "123", "TOP_N": "5"}), \
                 patch.object(c.sys, "argv", ["curator.py"]), \
                 patch.object(c, "build_digest", return_value=("x" * 4000, False)) as build, \
                 patch.object(c.time, "sleep"), \
                 patch.object(c, "telegram", side_effect=RuntimeError("network unavailable")) as send:
                with self.assertRaises(RuntimeError):
                    c.main()
                self.assertEqual(send.call_count, 1)
                with patch.object(c, "telegram", return_value={}) as resume:
                    self.assertEqual(c.main(), 0)
                    self.assertEqual(resume.call_count, 1)
                    self.assertEqual(c.main(), 0)
                    self.assertEqual(resume.call_count, 1)
                build.assert_called_once()

    def test_compact_briefing_keeps_bold_quotes_and_limits_headlines(self):
        headlines = "\n\n".join(
            f"{n}. Story {n}\nLong summary here\nhttps://example.com/{n}" for n in range(1, 7)
        )
        result = c.compact_briefing(
            "Daily briefing · 2027-01-05 · KST\n\nMarkets · Yahoo Finance\n\n"
            "CRCL  98.40 USD · 2027-01-05 06:00 KST\n1D +2.10% · 1W +3.00%\n\n"
            f"GeekNews\n\n{headlines}\n\nHacker News\n\n{headlines}"
        )
        self.assertIn("🟢 CRCL  <b>98.40 USD</b> · 1D +2.10%", result)
        self.assertEqual(result.count("<a href="), 10)
        self.assertLess(result.index("Hacker News"), result.index("GeekNews"))
        for absent in ("Long summary", "1W", "06:00", "Story 6"):
            self.assertNotIn(absent, result)

    def test_compact_briefing_stays_within_one_message(self):
        quotes = "\n\n".join(
            f"Asset {n}  1.00 USD · 2027-01-05 06:00 KST\n1D +1.00%" for n in range(300)
        )
        result = c.compact_briefing("Daily briefing · KST\n\nMarkets\n\n" + quotes)
        self.assertLessEqual(len(result.encode("utf-16-le")) // 2, 4096)
        self.assertIn("more item(s) omitted", result)


if __name__ == "__main__":
    unittest.main()
