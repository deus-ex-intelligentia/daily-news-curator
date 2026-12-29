import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import curator as c
import markets as m


def timestamp(day):
    return int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp())


def response(symbol="AAPL", price=110, kind="EQUITY", bars=None):
    if bars is None:
        bars = [("2025-12-31", 88), ("2026-01-02", 100), ("2026-01-08", 105),
                ("2026-01-09", None), ("2026-01-12", 110)]
    result = {
        "meta": {"symbol": symbol, "regularMarketTime": timestamp("2026-01-12T21:03"),
                 "exchangeTimezoneName": "UTC", "regularMarketPrice": price,
                 "currency": "USD", "instrumentType": kind},
        "timestamp": [timestamp(day) for day, _ in bars],
        "indicators": {"quote": [{"close": [v for _, v in bars]}]},
    }
    return Mock(**{"json.return_value": {"chart": {"result": [result]}}})


class MarketTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "assets.yaml"
        self.web = Mock()

    def test_weekend_holiday_and_year_end_use_previous_available_close(self):
        self.web.get.return_value = response()
        self.path.write_text("assets: [{symbol: AAPL}]")
        text, failed = m.market_briefing(self.web, self.path)
        self.assertFalse(failed)
        self.assertIn("110.00 USD · 2026-01-13 06:03 KST", text)
        self.assertIn("1D +4.76%", text)
        self.assertIn("1W +10.00%", text)
        self.assertIn("YTD +25.00%", text)

    def test_yield_changes_are_basis_points(self):
        self.web.get.return_value = response("^TNX", 4.125, bars=[("2026-01-09", 4.155)])
        self.path.write_text('periods: [1D]\nassets: [{symbol: "^TNX", type: yield}]')
        text, failed = m.market_briefing(self.web, self.path)
        self.assertFalse(failed)
        self.assertIn("4.125%", text)
        self.assertIn("1D -3.0 bp", text)
        self.assertIn("%5ETNX", self.web.get.call_args.args[0])
        self.assertEqual(m.change(0.1, 0, True), "+10.0 bp")
        self.assertEqual(m.change(1, 0, False), "—")

    def test_crypto_uses_completed_five_minute_bar_24_hours_ago(self):
        self.web.get.side_effect = [
            response("BTC-USD", 120, "CRYPTOCURRENCY"),
            response("BTC-USD", bars=[("2026-01-11T20:55", 100), ("2026-01-11T21:00", 125)]),
        ]
        line, failed = m.asset_line(self.web, m.Asset("BTC-USD", "BTC"), ["1D", "YTD"])
        self.assertFalse(failed)
        self.assertIn("≈24h +20.00%", line)
        self.assertIn("YTD +36.36%", line)

    def test_unavailable_intraday_preserves_quote_and_weekly_change(self):
        self.web.get.side_effect = [response("BTC-USD", 120, "CRYPTOCURRENCY"), requests.Timeout()]
        line, failed = m.asset_line(self.web, m.Asset("BTC-USD", "BTC"), ["1D", "1W"])
        self.assertTrue(failed)
        self.assertIn("≈24h —", line)
        self.assertIn("1W +20.00%", line)

    def test_calendar_periods_and_missing_history(self):
        self.assertEqual(m.anchor(date(2024, 3, 31), "1M"), date(2024, 2, 29))
        self.assertEqual(m.anchor(date(2024, 2, 29), "1Y"), date(2023, 2, 28))
        self.web.get.return_value = response(bars=[("2026-01-09", 100)])
        line, _ = m.asset_line(self.web, m.Asset("AAPL", "Apple"), ["1Y", "1D"])
        self.assertIn("1Y —", line)
        self.assertIn("1D +10.00%", line)

    def test_bad_symbols_and_malformed_data_do_not_drop_good_quotes(self):
        self.path.write_text("assets: [{symbol: BAD}, {symbol: EMPTY}, {symbol: AAPL}]")
        self.web.get.side_effect = [requests.HTTPError(), Mock(**{"json.return_value": {
            "chart": {"result": None}}}), response()]
        text, failed = m.market_briefing(self.web, self.path)
        self.assertTrue(failed)
        self.assertEqual(text.count("quote unavailable"), 2)
        self.assertIn("AAPL  110.00 USD", text)

    def test_invalid_config_is_reported_and_empty_watchlist_disables_fetches(self):
        for config in ["", "assets: [", "assets: [{symbol: ../path}]",
                       "assets: []\nperiods: [2W]", "assets: [{symbol: A, type: unknown}]"]:
            self.path.write_text(config)
            self.assertTrue(m.market_briefing(self.web, self.path)[1])
        self.path.write_text("assets: []")
        self.assertEqual(m.market_briefing(self.web, self.path), ("", False))
        self.web.get.assert_not_called()

    def test_market_preview_never_sends_or_saves(self):
        self.path.write_text("assets: [{symbol: AAPL}]")
        with patch.object(c, "ROOT", self.root), patch.object(c.sys, "argv", ["curator", "--markets-only"]), \
             patch.object(c.Web, "get", return_value=response()), patch.object(c, "telegram") as send, \
             patch("builtins.print") as output:
            self.assertEqual(c.main(), 0)
            self.assertIn("AAPL", output.call_args.args[0])
            send.assert_not_called()
            self.assertFalse((self.root / ".state").exists())

    def test_partial_market_section_does_not_block_news_or_reset_check(self):
        self.web.html.return_value = "<rss><channel/></rss>"
        self.path.write_text("assets: [{symbol: BAD}]")
        (self.root / "sources.yaml").write_text(
            "market_only: true\nposts_per_account: 2\ninvestors: {}\nofficials: {}\npolicy_feeds: []")
        self.web.get.side_effect = requests.Timeout()
        with patch.object(c, "ROOT", self.root), patch.object(c, "geeknews", return_value=([], "")), \
             patch.object(c, "hackernews", return_value=[c.Story("Headline", "url", "Summary")]), \
             patch.object(c, "recent_resets", return_value=[]) as resets:
            digest, failed = c.build_digest(self.web, datetime.now(c.KST), 5)
        resets.assert_called_once()
        self.assertTrue(failed)
        self.assertIn("BAD · quote unavailable", digest)
        self.assertIn("Headline", digest)
