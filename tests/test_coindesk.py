import unittest
from unittest.mock import Mock

import requests

from coindesk import FEED, PAGE, headlines, most_read


class CoinDeskTests(unittest.TestCase):
    def test_most_read_preserves_publisher_order(self):
        rows = "".join(
            f'<div><span>0{i}.</span><a href="/markets/2026/12/29/story-{i}">Story {i}</a></div>'
            for i in range(1, 6)
        )
        page = f'<main><a href="/news/2026/12/29/other">Other</a><aside><h2>Most Read</h2>{rows}</aside></main>'
        self.assertEqual([title for title, _ in most_read(page)], [f"Story {i}" for i in range(1, 6)])

    def test_unavailable_popularity_list_falls_back_to_latest(self):
        web = Mock()
        web.html.side_effect = [requests.Timeout(), """<rss><channel>
        <item><title>Older</title><link>https://www.coindesk.com/news/older</link>
        <pubDate>Mon, 28 Dec 2026 10:00:00 GMT</pubDate></item>
        <item><title>Newer</title><link>https://www.coindesk.com/news/newer</link>
        <pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate></item>
        </channel></rss>"""]
        entries, label = headlines(web)
        self.assertEqual([title for title, _ in entries], ["Newer", "Older"])
        self.assertIn("Latest via RSS", label)
        self.assertEqual([call.args[0] for call in web.html.call_args_list], [PAGE, FEED])
