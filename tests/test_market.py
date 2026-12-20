import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd
import requests

import app
from providers import feeds
from providers.public_data import market_snapshot
from strategies.engine import calculate_days, scan_batch, scan_stock, strategy_catalog
from providers import opening


class MarketTests(unittest.TestCase):
    def test_old_unlabelled_seats_are_not_candidates(self):
        seat = dict(reason="涨幅", name="样本营业部", category="公开营业部席位", identity="未标注游资")
        cached = dict(items=[{"buy": [seat], "sell": []}], source="样本", updated_at="", error="")
        with patch.object(feeds, "cached_feed", return_value=cached):
            result = feeds.lhb_seats("002255", "2026-12-18", "涨幅")
        self.assertEqual(result["hot_money"], [])
        self.assertEqual(result["buy"][0]["identity"], "")
        self.assertEqual(result["buy"][0]["name"], "样本营业部")

    def test_lhb_seats_include_public_branch_identity(self):
        with patch.object(feeds, "_get", return_value={
            "success": True, "result": {"pages": 1, "data": [{
                "OPERATEDEPT_NAME": "财通证券杭州上塘路营业部", "EXPLANATION": "涨幅偏离",
                "BUY": 1000000, "SELL": 200000, "NET": 800000,
            }]},
        }):
            seats = feeds._lhb_seats("600519", "2026-12-18", "buy")
        self.assertEqual(seats[0]["identity"], "上塘路")
        self.assertEqual(seats[0]["category"], "公开营业部席位")

    def test_batch_respects_individual_history_lengths_and_previous_high(self):
        dates = pd.bdate_range("2025-01-02", periods=70).strftime("%Y-%m-%d").tolist()
        frame = pd.DataFrame(dict(date=dates, open=10., close=10., high=10., low=9., volume=100., amount=10.))
        frame.loc[69, ["close", "high", "volume"]] = [12., 13., 200.]
        batch = [
            (dict(code=str(600000 + length), name="样本", industry="沪市主板"), frame.tail(length))
            for length in (2, 21, 22, 29, 30, 64, 65, 70)
        ]
        recent = dates[-7:]
        actual = list(scan_batch(batch, recent))
        for strategy, minimum in [("turtle_trade", 22), ("ma_volume", 30), ("rps_breakout", 65)]:
            hits = [(item["code"], item["trade_date"]) for item in actual if item["strategy_id"] == strategy]
            expected = [(stock["code"], dates[-1]) for stock, df in batch if len(df) >= minimum]
            self.assertEqual(hits, expected)

    def test_opening_capture_at_0926(self):
        def feed_result(items):
            return {"items": items, "error": "", "source": "公开测试", "updated_at": "2026-12-18 09:26:00"}
        with TemporaryDirectory() as directory, patch.object(opening, "PATH", Path(directory) / "opening.json"), \
                patch.object(opening, "feed", side_effect=[
                    feed_result([{"date": "2026-12-18"}]),
                    feed_result([{"code": "600519", "ticktime": "09:26:00", "trade": "1500",
                                  "changepercent": "1.2", "volume": "100"}]),
                ]):
            with patch.object(opening, "datetime") as clock:
                clock.now.return_value = pd.Timestamp("2026-12-18 09:26", tz="Asia/Shanghai").to_pydatetime()
                opening.capture()
                result = opening.snapshot([{"code": "600519", "name": "样本", "industry": "A股",
                                           "trade_date": "2026-12-18"}])
            self.assertTrue(result["is_today"])
            self.assertEqual(result["items"][0]["quote_time"], "09:26:00")

    @patch("app.public_bars", return_value=None)
    def test_watchlist_survives_missing_quotes(self, bars):
        with TemporaryDirectory() as directory, patch.object(app, "DB_PATH", Path(directory) / "test.db"):
            client = app.app.test_client()
            other = app.app.test_client()
            headers = {"X-Panel-Request": "1"}
            self.assertEqual(client.get("/api/watchlist").status_code, 401)
            for browser, username in ((client, "user-one"), (other, "user-two")):
                response = browser.post("/api/account/register", headers=headers,
                                        json={"username": username, "password": "test-password"})
                self.assertEqual(response.status_code, 200)
            self.assertEqual(client.post("/api/watchlist", headers=headers, json={"code": "600519"}).status_code, 200)
            self.assertEqual(other.get("/api/watchlist").json["items"], [])
            other.delete("/api/watchlist/600519", headers=headers)
            item, = client.get("/api/watchlist").json["items"]
            self.assertEqual(item["code"], "600519")
            self.assertTrue(item["unavailable"])
            client.delete("/api/watchlist/600519", headers=headers)
            self.assertEqual(client.get("/api/watchlist").json["items"], [])

    def test_seven_dates_match_individual_calculations(self):
        dates = pd.bdate_range("2025-01-02", periods=150).strftime("%Y-%m-%d").tolist()
        recent = dates[-7:]
        frame = pd.DataFrame(dict(date=dates, open=10., close=10., high=10., low=9., volume=100., amount=10.))
        frame.loc[145:, ["close", "high"]] = 11.
        stock = dict(code="600000", name="样本", industry="沪市主板", shares=30000)
        suspended = frame.iloc[:-1]
        result = calculate_days([(stock, suspended)], recent[:-1], 1)
        self.assertEqual(result["trade_date"], recent[-2])
        result = calculate_days([(stock, frame)], recent, 1)
        self.assertEqual(result["items"], result["history"][recent[-1]])
        self.assertTrue(any(result["history"].values()))
        for day in recent:
            actual = result["history"][day]
            expected = scan_stock(stock, frame.loc[frame.date <= day])
            self.assertEqual({h["strategy_id"] for h in actual}, {h["strategy_id"] for h in expected})
            self.assertTrue(all(h["trade_date"] == day for h in actual))
        self.assertEqual(len(strategy_catalog()), 12)
        self.assertEqual({s["group"] for s in strategy_catalog()}, {"量化策略"})

    def test_cache_failure_does_not_create_quotes(self):
        with TemporaryDirectory() as tmp, patch.object(feeds, "CACHE", Path(tmp)):
            with patch.object(feeds, "_get", side_effect=requests.ConnectionError):
                with self.assertLogs(level="WARNING"):
                    self.assertEqual(feeds.feed("news")["items"], [])
            with patch.dict(feeds.FEEDS, news=("公开资讯", 10, lambda: [dict(title="样本")])):
                expected = feeds.feed("news")
            with patch.object(feeds, "_get", side_effect=requests.ConnectionError):
                with self.assertLogs(level="WARNING"):
                    result = feeds.feed("news", force=True)
            self.assertEqual(result["items"], expected["items"])
            self.assertTrue(result["error"])

    @patch("providers.public_data.feed", return_value=dict(items=[], updated_at="", error=""))
    def test_no_synthetic_market(self, _feed):
        result = market_snapshot()
        self.assertFalse(result["quotes"])
        self.assertIsNone(result["breadth"]["up"])

    @patch("app.public_bars", return_value=None)
    def test_no_synthetic_detail(self, _bars):
        client = app.app.test_client()
        self.assertEqual(client.get("/api/stock/600519").status_code, 503)
        self.assertEqual(client.get("/api/strategies/recent?days=abc").status_code, 400)
        self.assertEqual(client.get("/api/strategies/recent?days=8").status_code, 400)
