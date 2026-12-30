import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import curator
from teapawt import KST, recent_posts
from updates import FEEDS, briefing_updates, policy_updates, sources

NOW = datetime(2026, 12, 28, 8, tzinfo=KST)


def post(number, text, handle="elonmusk", stamp="Dec 27, 2026 · 9:00 PM UTC", extra=""):
    return f"""<div class="timeline-item" data-username="{handle}">
      <div class="tweet-header"><span class="tweet-date">
        <a href="/{handle}/status/{number}#m" title="{stamp}"></a>
      </span></div>
      {extra}<div class="tweet-body"><div class="tweet-content">{text}</div>
      <div class="quote"><div class="tweet-content">Quoted stock forecast</div></div></div>
    </div>"""


def rss(title, href, stamp="Sun, 27 Dec 2026 17:00:00 GMT"):
    return f"""<rss><channel><item><title>{title}</title>
        <link>{href}</link><pubDate>{stamp}</pubDate></item></channel></rss>"""


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "sources.yaml"
        self.config = """market_only: true
posts_per_account: 2
policy_feeds: []
business_leaders: {elonmusk: Elon Musk}
"""
        self.path.write_text(self.config)
        self.web = Mock()

    def test_accounts_in_default_digest(self):
        config = sources(curator.ROOT / "sources.yaml")
        self.assertEqual(config["ai_scientists"]["demishassabis"], "Demis Hassabis")
        self.assertEqual(config["business_leaders"]["elonmusk"], "Elon Musk")
        self.assertIn("BillAckman", config["investors"])
        self.assertIn("SecScottBessent", config["officials"])

    def test_ai_scientists_skip_only_the_market_filter(self):
        self.path.write_text(self.config + "ai_scientists: {demishassabis: Demis Hassabis}\n")
        self.web.html.side_effect = [
            post(1, "Good morning"),
            post(2, "New protein folding research", "demishassabis")
            + post(3, "Older paper", "demishassabis", stamp="Dec 25, 2026 · 1:00 PM UTC"),
        ]
        text, failed = briefing_updates(self.web, self.path, NOW)
        self.assertFalse(failed)
        self.assertIn("AI scientists on X", text)
        self.assertIn("New protein folding research", text)
        self.assertIn("https://x.com/demishassabis/status/2", text)
        self.assertNotIn("Older paper", text)
        self.assertNotIn("Good morning", text)

    def test_filter_by_author_date_and_market_then_apply_limit(self):
        self.web.html.return_value = "".join([
            post(1, "Old IPO", stamp="Dec 26, 2026 · 11:00 PM UTC"),
            post(2, "Early bitcoin", stamp="Dec 27, 2026 · 1:00 AM UTC"),
            post(3, "Tesla deliveries"),
            post(3, "Tesla deliveries"),
            post(4, "SpaceX update", stamp="Dec 27, 2026 · 10:00 PM UTC"),
            post(5, "Hello"),
            post(6, "Tesla forecast", handle="other"),
            post(7, "Tesla from the future", stamp="Dec 28, 2026 · 1:00 PM UTC"),
            post(8, "Crypto", extra='<div class="replying-to"></div>'),
            post(9, "Stock", extra='<div class="retweet-header"></div>'),
        ])
        result, failed = briefing_updates(self.web, self.path, NOW)
        self.assertFalse(failed)
        self.web.html.assert_called_once_with("https://teapawt.org/elonmusk")
        self.assertIn("Business leaders on X", result)
        self.assertIn("Elon Musk · @elonmusk · 12-28 07:00 KST", result)
        self.assertIn("https://x.com/elonmusk/status/3", result)
        self.assertLess(result.index("SpaceX update"), result.index("Tesla deliveries"))
        self.assertEqual(result.count("/status/"), 2)
        self.assertNotIn("Quoted", result)

    def test_optional_filter_and_no_matching_posts(self):
        self.web.html.return_value = post(1, "Good morning")
        self.assertEqual(briefing_updates(self.web, self.path, NOW), ("", False))
        self.path.write_text(self.config.replace("true", "false"))
        result, failed = briefing_updates(self.web, self.path, NOW)
        self.assertFalse(failed)
        self.assertIn("Good morning", result)

    def test_business_updates_exclude_one_word_reactions(self):
        self.web.html.return_value = post(1, "Grok") + post(2, "Starlink capacity update")
        text, failed = briefing_updates(self.web, self.path, NOW)
        self.assertFalse(failed)
        self.assertIn("Starlink capacity update", text)
        self.assertNotIn("/status/1", text)

    def test_does_not_alter_reset_reply_behavior(self):
        html = post(1, "Reset today", "thsottiaux", extra='<div class="replying-to"></div>')
        self.assertEqual(recent_posts(html, "thsottiaux", NOW), [])
        self.assertEqual(len(curator.recent_resets(html, NOW)), 1)

    def test_bad_profile_does_not_drop_policy_or_other_accounts(self):
        self.path.write_text(self.config.replace("[]", "[fed_speeches]") +
                             "investors: {BillAckman: Bill Ackman}\n")
        self.web.html.side_effect = [
            rss("Warsh, Opening Remarks", "https://www.federalreserve.gov/newsevents/speech/example.htm"),
            requests.Timeout(), post(4, "Tesla production")]
        text, failed = briefing_updates(self.web, self.path, NOW)
        self.assertTrue(failed)
        self.assertIn("Warsh, Opening Remarks", text)
        self.assertIn("12-28 02:00 KST", text)
        self.assertIn("Updates unavailable from @BillAckman", text)
        self.assertIn("Tesla production", text)
        self.assertEqual(self.web.html.call_args_list[0].args[0], FEEDS["fed_speeches"][1])

    def test_official_release_dates_and_sources(self):
        html = """<div data-news-list><div><time datetime="2026-12-27T21:30:00Z"></time>
        <h3><a href="/news/press-releases/test/">Remarks by the Secretary</a></h3></div></div>"""
        stamp, _, url = policy_updates("treasury", html, NOW)[0]
        self.assertEqual(stamp.hour, 6)
        self.assertEqual(url, "https://home.treasury.gov/news/press-releases/test/")
        self.assertFalse(policy_updates("boj", rss("Routine statistics", "/other"), NOW))
        boj = rss("Minutes of the Monetary Policy Meeting", "http://www.boj.or.jp/en/meeting.pdf")
        self.assertEqual(policy_updates("boj", boj, NOW)[0][2], "https://www.boj.or.jp/en/meeting.pdf")
        self.assertTrue(policy_updates("ecb", rss("Monetary policy statement", "/press/statement"), NOW))
        self.assertFalse(policy_updates("fomc", rss("FOMC", "/press", "Fri, 25 Dec 2026 18:00:00 GMT"), NOW))
        with self.assertRaises(ValueError):
            policy_updates("fomc", rss("FOMC", "https://example.com/"), NOW)

    def test_broken_sources_and_invalid_handle_are_reported(self):
        self.web.html.return_value = "<html>unavailable</html>"
        self.assertTrue(briefing_updates(self.web, self.path, NOW)[1])
        self.path.write_text(self.config.replace("elonmusk", "../invalid"))
        self.web.reset_mock()
        self.assertTrue(briefing_updates(self.web, self.path, NOW)[1])
        self.web.html.assert_not_called()

    def test_preview_never_sends(self):
        with patch.object(curator, "ROOT", self.path.parent), \
             patch.object(curator.sys, "argv", ["curator.py", "--updates-only", "--date", "2026-12-28"]), \
             patch.object(curator.Web, "html", return_value=post(1, "Tesla deliveries")), \
             patch.object(curator, "telegram") as send, patch("builtins.print") as output:
            self.assertEqual(curator.main(), 0)
            self.assertIn("Tesla deliveries", output.call_args.args[0])
            send.assert_not_called()
            self.assertFalse((self.path.parent / ".state").exists())

    def test_digest_includes_updates_and_preserves_news_after_failure(self):
        self.path.write_text(self.config + "investors: {BillAckman: Bill Ackman}\n")
        self.web.html.side_effect = [requests.Timeout(), post(1, "Tesla earnings"),
                                     "<rss><channel/></rss>", "<rss><channel/></rss>",
                                     "<rss><channel/></rss>", "no resets", "<rss><channel/></rss>"]
        with patch.object(curator, "ROOT", self.path.parent), \
             patch.object(curator, "coindesk_headlines", return_value=([], "Most Read")), \
             patch.object(curator, "market_briefing", return_value=("Prices", False)), \
             patch.object(curator, "geeknews", return_value=([], "")), \
             patch.object(curator, "hackernews", return_value=[]), \
             patch.object(curator, "recent_resets", return_value=[]):
            result, failed = curator.build_digest(self.web, NOW, 5)
        self.assertTrue(failed)
        for text in ["Tesla earnings", "Prices", "GeekNews", "Hacker News", "@BillAckman"]:
            self.assertIn(text, result)
