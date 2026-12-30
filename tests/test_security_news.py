import unittest
from datetime import datetime
from xml.sax.saxutils import escape

from curator import KST, compact_briefing
from security_news import security_headlines


def item(title, path, date="Tue, 29 Dec 2026 16:00:00 GMT"):
    return (f"<item><title>{escape(title)}</title><link>https://thehackernews.com/{path}</link>"
            f"<pubDate>{date}</pubDate></item>")


class SecurityNewsTests(unittest.TestCase):
    def test_scans_past_unrelated_entries_and_filters_by_time(self):
        title = "Google Confirms Hackers Stole Gemini Code"
        xml = ("<rss><channel>" + item("Unrelated news", "unrelated") * 5
               + item(title, "gemini?utm_source=rss")
               + item(title, "gemini")
               + item("Earlier Gemini breach", "earlier", "Mon, 28 Dec 2026 16:00:00 GMT")
               + "</channel></rss>")
        matches = security_headlines(xml, datetime(2026, 12, 30, 7, tzinfo=KST))
        self.assertEqual(matches, [(title, "https://thehackernews.com/gemini")])
        report = compact_briefing(f"AI & Tech Security\n\n1. {title}\n{matches[0][1]}")
        self.assertIn("<b>🔐 AI &amp; Tech Security</b>", report)
        self.assertIn('1. <a href="https://thehackernews.com/gemini">', report)

    def test_quiet_feed_returns_no_headlines(self):
        xml = "<rss><channel>" + item("Unrelated news", "unrelated") + "</channel></rss>"
        self.assertEqual(security_headlines(xml, datetime(2026, 12, 30, 7, tzinfo=KST)), [])
