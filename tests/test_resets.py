import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import curator as c
import resets


NOW = datetime(2026, 12, 19, 17, tzinfo=c.KST)


def post(text="Reset landing tomorrow by 4pm PST.", post_id="123", author="thsottiaux",
         stamp="Dec 19, 2026 · 5:41 AM UTC"):
    return f"""
    <div class="timeline-item" data-username="{author}"><div class="tweet-body">
      <div class="tweet-header"><span class="tweet-date">
        <a href="/{author}/status/{post_id}#m" title="{stamp}">2h</a>
      </span></div>
      <div class="tweet-content media-body">{text}</div>
      <div class="quote"><div class="tweet-content">We reset usage limits</div></div>
    </div></div>"""


class ResetDigestTests(unittest.TestCase):
    def setUp(self):
        markets = patch.object(c, "market_briefing", return_value=("", False))
        markets.start()
        self.addCleanup(markets.stop)
        updates = patch.object(c, "briefing_updates", return_value=("", False))
        updates.start()
        self.addCleanup(updates.stop)
        coindesk = patch.object(c, "coindesk_headlines", return_value=([], "Most Read"))
        coindesk.start()
        self.addCleanup(coindesk.stop)

    def test_digest_includes_reset_recap_and_both_news_sources(self):
        web = Mock()
        web.html.side_effect = ["<rss><channel/></rss>"] * 3 + [post(), "<rss><channel/></rss>"]
        web.get.return_value.json.return_value = []
        with patch.object(c, "geeknews", return_value=([c.Story("GN", "url", "Fact.")], "")), \
             patch.object(c, "hackernews", return_value=[c.Story("HN", "url", "Fact.")]):
            digest, failed = c.build_digest(web, NOW, 5)
        self.assertFalse(failed)
        web.html.assert_any_call(resets.PROFILE)
        self.assertIn("GeekNews", digest)
        self.assertIn("Hacker News", digest)
        self.assertIn("https://x.com/thsottiaux/status/123", digest)

    def test_mirror_failure_keeps_news_and_marks_digest_partial(self):
        web = Mock()
        web.html.return_value = "<html>Unexpected login page</html>"
        with patch.object(c, "geeknews", return_value=([], "")), \
             patch.object(c, "hackernews", return_value=[c.Story("HN title", "url", "Fact.")]):
            digest, failed = c.build_digest(web, NOW, 5)
        self.assertTrue(failed)
        self.assertIn("Teapawt", digest)
        self.assertIn("HN title", digest)

    def test_source_failure_is_visible_and_other_sources_continue(self):
        with patch.object(c, "geeknews", side_effect=requests.ConnectionError), \
             patch.object(c, "hackernews", return_value=[c.Story("HN title", "https://example.com", "Summary.")]):
            web = Mock()
            web.html.return_value = post("Other news")
            digest, failed = c.build_digest(web, NOW, 5)
        self.assertTrue(failed)
        self.assertIn("partial digest", digest)
        self.assertIn("HN title", digest)


class ResetTests(unittest.TestCase):
    def test_kst_time_uses_pacific_calendar_date(self):
        result = resets.recent_resets(post() + post(), NOW)
        self.assertEqual(len(result), 1)
        message = result[0].message()
        self.assertIn("2026-12-19 14:41 KST", message)
        self.assertIn("2026-12-20 09:00 KST", message)
        self.assertNotIn("We reset usage limits", message)
        self.assertIsNone(resets.pacific_time("Coming at 4pm", NOW))

    def test_ignores_quotes_other_authors_old_and_future_entries(self):
        html = (post("New release!") + post(author="someone") +
                post(stamp="Dec 18, 2026 · 8:00 AM UTC") +
                post(stamp="Dec 20, 2026 · 5:41 AM UTC"))
        self.assertEqual(resets.recent_resets(html, NOW), [])

    def test_reset_language(self):
        for text in ["We reset all usage limits.", "A banked reset for everyone!",
                     "Codex limits have been reset.", "Your reset will land at 6pm PST."]:
            self.assertTrue(resets.is_reset(text), text)
        for text in ["I got a reset button", "No reset today", "ChatGPT limits increased"]:
            self.assertFalse(resets.is_reset(text), text)

    def test_broken_markup_or_network_does_not_look_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "resets.json"
            web = Mock()
            web.html.side_effect = [requests.ConnectionError(), "<html>Blocked</html>",
                                    post().replace("tweet-content", "missing")]
            with patch.object(c, "telegram") as send:
                for _ in range(3):
                    self.assertEqual(c.check_resets(web, NOW, path, "test", "1", False), 1)
                send.assert_not_called()
            self.assertFalse(path.exists())

    def test_alerts_resume_and_do_not_repeat_after_a_missing_post(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(c.time, "sleep"), \
             patch.object(c, "telegram", side_effect=[{}, RuntimeError("failed"), {}]) as send:
            path = Path(directory) / "resets.json"
            web = Mock()
            both = post() + post(post_id="456")
            web.html.side_effect = [both, both, post("Other news"), both]
            with self.assertRaises(RuntimeError):
                c.check_resets(web, NOW, path, "test", "1", False)
            for _ in range(3):
                self.assertEqual(c.check_resets(web, NOW, path, "test", "1", False), 0)
            self.assertEqual([call.args[2]["text"].split("/")[-1] for call in send.call_args_list],
                             ["123", "456", "456"])

    def test_cli_dry_run_is_read_only(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(c, "ROOT", Path(directory)), \
             patch.object(c.sys, "argv", ["curator.py", "--dry-run", "--check-resets",
                                          "--date", "2026-12-20"]), \
             patch.object(c.Web, "html", return_value=post()) as fetch, \
             patch.object(c, "telegram") as send, patch("builtins.print") as output:
            self.assertEqual(c.main(), 0)
            fetch.assert_called_once_with(resets.PROFILE)
            send.assert_not_called()
            self.assertIn("/status/123", output.call_args.args[0])
            self.assertFalse((Path(directory) / ".state").exists())
