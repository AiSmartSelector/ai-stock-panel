import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import pandas as pd

import app
from providers import quant
from providers.ai import AnalysisError


class QuantTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(quant._cooldowns, clear=True))
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(app, "DB_PATH", Path(directory) / "tests.db"))
        self.enterContext(patch.dict(os.environ, PANEL_CREDENTIAL_KEY=""))
        self.enterContext(patch.object(app, "start_opening"))
        self.catalog = self.enterContext(patch.object(app, "text_models", return_value=("text-model",)))
        self.probe = self.enterContext(patch.object(app, "authorize_quant"))
        self.usage = self.enterContext(patch.object(quant.requests, "get"))
        self.usage.return_value.status_code = 200
        self.token = dict(user_quota={"total_available": 10}, unlimited_quota=True,
                          total_available=0, expires_at=0)
        self.usage.return_value.json.return_value = dict(code=True, data=self.token)
        self.client = app.app.test_client()
        self.headers = {"X-Panel-Request": "1"}

    def login(self, client, action, username):
        response = client.post(f"/api/account/{action}", headers=self.headers,
                               json=dict(username=username, password="test-password"))
        self.assertEqual(response.status_code, 200)
        return response.json["id"]

    def save(self, key="test-account-key", model="text-model"):
        return self.client.post("/api/quant/config", headers=self.headers, json=dict(model=model, api_key=key))

    @patch("app.indicator_access")
    def test_license_required_before_local_calculation(self, issue):
        self.login(self.client, "register", "clone-user")
        self.save()
        issue.side_effect = AnalysisError("请充值", 402)
        with patch("app.private_chart") as chart:
            self.assertEqual(self.client.get("/api/stock/002255/indicators").status_code, 402)
            self.assertEqual(self.client.get("/api/quant/indicator-access").status_code, 402)
            chart.assert_not_called()
        issue.assert_called_with("text-model", "test-account-key")

    def test_persistence_and_account_isolation(self):
        url = "/api/quant/config"
        self.assertEqual(self.client.get(url).status_code, 401)
        user = self.login(self.client, "register", "account-one")
        self.assertEqual(self.save(model="image-model").status_code, 400)
        self.probe.assert_not_called()
        self.assertEqual(self.save().json, {"configured": True, "model": "text-model"})
        self.probe.assert_called_once_with(quant.NEW_TOKEN_BASE_URL, "text-model", "Bearer test-account-key")
        with closing(app.db()) as connection:
            key = connection.execute("SELECT encrypted_key FROM user_newtoken").fetchone()[0]
            self.assertNotIn(b"test-account-key", key)
        other = app.app.test_client()
        self.login(other, "register", "account-two")
        self.assertFalse(other.get(url).json["configured"])
        self.assertEqual(other.delete(url, headers={**self.headers, "X-Panel-Account": str(user)}).status_code, 401)
        self.client.post("/api/account/logout", headers=self.headers)
        self.client = app.app.test_client()
        self.login(self.client, "login", "account-one")
        self.assertTrue(self.client.get(url).json["configured"])
        self.probe.side_effect = AnalysisError("invalid key", 401)
        self.assertEqual(self.save(key="replacement").status_code, 401)
        self.assertTrue(self.client.get(url).json["configured"])
        self.assertFalse(self.client.delete(url, headers=self.headers).json["configured"])

    @patch("app._daily_facts")
    @patch("app.generate_market_content")
    def test_daily_requires_current_funded_account_before_generation(self, generate, facts):
        urls = ["/api/daily-content/" + kind for kind in ("morning", "review")]
        for url in urls:
            self.assertEqual(self.client.post(url, headers=self.headers).status_code, 401)
        self.login(self.client, "register", "daily-reader")
        for url in urls:
            self.assertEqual(self.client.post(url, headers=self.headers,
                                              json={"api_key": "ignored", "model": "ignored"}).status_code, 403)
        self.save()
        for url in urls:
            self.assertEqual(self.client.head(url).status_code, 200)
        self.token["user_quota"]["total_available"] = 0
        for url in urls:
            self.assertEqual(self.client.post(url).status_code, 403)
            self.assertEqual(self.client.post(url, headers={**self.headers, "X-Panel-Account": "999"}).status_code, 401)
            self.assertEqual(self.client.post(url, headers=self.headers).status_code, 402)
        facts.assert_not_called()
        generate.assert_not_called()

    @patch("app.opening_snapshot", return_value={"is_today": False})
    @patch("app.scan_snapshot", return_value={"items": [], "trade_date": ""})
    @patch("app.feed", return_value={"items": []})
    @patch("app.market_snapshot")
    @patch("providers.ai.endpoint")
    def test_daily_model_request_and_private_last_success(self, endpoint, market, feed, *_):
        from providers.ai import DAILY_SECTIONS
        self.login(self.client, "register", "daily-one")
        self.save()
        other = app.app.test_client()
        self.login(other, "register", "daily-two")
        market.return_value = dict(indices=[dict(name="上证指数", date="2026-12-18", value=100)],
                                   updated_at="2026-12-18 15:01:00", error="", breadth={}, industry_flow=[{"name": "机械"}])
        research = dict(code="600001", name="样本", date="2026-12-17", title="样本研报", industry="机械")
        feed.side_effect = lambda key: {"items": [research] if key == "research" else []}
        pool = MagicMock()
        endpoint.return_value = (pool, "/v1/chat/completions")
        post = pool.urlopen
        post.return_value.status = 200
        for kind, headings in DAILY_SECTIONS.items():
            url = "/api/daily-content/" + kind
            expected = {"标题": kind, "摘要": "整理", **dict.fromkeys(headings, "事实与观察")}
            if kind == "morning":
                expected["板块机会"] = [{"板块": "机械", "分析": "公开资金观察"}, {"板块": "虚构行业", "分析": "无"}]
            answer = "```json\n" + json.dumps(expected) + "\n```"
            post.return_value.data = json.dumps({"choices": [{"message": {
                "reasoning_content": "hidden", "content": [{"text": answer}]}}]}).encode()
            result = self.client.post(url, headers=self.headers, json={"model": "other", "api_key": "ignored"})
            self.assertEqual(result.status_code, 200, result.json)
            self.assertEqual([s["heading"] for s in result.json["report"]["sections"]], headings)
            if kind == "morning":
                cards = result.json["report"]["sections"][2]["cards"]
                self.assertEqual([c["name"] for c in cards], ["机械"])
                self.assertEqual(cards[0]["cases"][0]["code"], "600001")
            self.assertEqual(result.headers["Cache-Control"], "no-store")
            endpoint.assert_called_with(quant.NEW_TOKEN_BASE_URL, allow_local=False)
            self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer test-account-key")
            self.assertEqual(json.loads(post.call_args.kwargs["body"])["model"], "text-model")
            self.assertNotIn("test-account-key", result.get_data(as_text=True))
            post.return_value.data = b'{"choices":[{"message":{"content":"","reasoning_content":"secret"}}]}'
            self.assertEqual(self.client.post(url, headers=self.headers).status_code, 502)
            self.assertEqual(self.client.get(url).json, result.json)
            self.assertIsNone(other.get(url).json["report"])
        self.assertEqual(post.call_count, 4)
        self.assertEqual(self.client.get("/api/daily-content/morning").json["report"]["title"], "morning")
        market.return_value["indices"] = []
        self.assertEqual(self.client.post(url, headers=self.headers).status_code, 503)
        self.assertEqual(post.call_count, 4)

    def test_daily_indicator_permission_and_revocation(self):
        url = "/api/stock/600519/indicators"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.login(self.client, "register", "account-one")
        history = pd.DataFrame([dict(date="2026-12-18", open=10, high=12, low=9, close=11, volume=100)])
        history.attrs["name"] = "Example"
        with (patch.object(app, "indicator_access", side_effect=lambda model, key: quant.require_positive_balance(key)),
              patch.object(app, "public_bars", return_value=history),
              patch.object(app, "benchmark", return_value={}),
              patch.object(app, "fund_flows", return_value={"items": []}),
              patch.object(app, "private_chart", return_value={"charts": {}, "purple": {}}) as chart):
            self.assertEqual(self.client.get(url).status_code, 403)
            chart.assert_not_called()
            self.assertEqual(self.save().status_code, 200)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertIn("charts", response.json)
            check = "/api/quant/indicator-access"
            self.assertEqual(self.client.get(check).json, {"allowed": True})
            for path in (url, check):
                self.assertEqual(self.client.get(path, headers={"X-Panel-Account": "wrong"}).status_code, 401)
            self.token["user_quota"]["total_available"] = 0
            self.assertEqual(self.client.get(check).status_code, 402)
            locked = self.client.get(url)
            self.assertEqual(locked.status_code, 402)
            self.assertEqual(set(locked.json), {"error"})
            self.assertIn("充值", locked.json["error"])
            self.assertEqual(locked.headers["Cache-Control"], "no-store")
            chart.assert_called_once()
            self.token["user_quota"]["total_available"] = 1
            self.assertEqual(self.client.get(check).json, {"allowed": True})
            self.assertEqual(self.client.get(url).status_code, 200)
            self.probe.assert_called_once()
            self.usage.assert_called_with("https://newtoken.aiymt.com/api/usage/token/",
                headers={"Authorization": "Bearer test-account-key", "Cache-Control": "no-cache"},
                timeout=(5, 10), allow_redirects=False)
            with (patch.object(app, "time", return_value=app.time() + 301),
                  patch.object(app, "verify_saved", side_effect=AnalysisError("revoked", 401)) as verify):
                self.assertEqual(self.client.get(url).status_code, 401)
                verify.assert_called_once_with("text-model", "test-account-key")
            self.assertEqual(chart.call_count, 2)

    def test_zero_balance_cannot_save_even_with_token_credit(self):
        self.login(self.client, "register", "account-one")
        self.token.update(unlimited_quota=False, total_available=10000)
        for balance in (0, -1):
            self.token["user_quota"]["total_available"] = balance
            self.assertEqual(self.save().status_code, 402)
        self.probe.assert_not_called()
        self.assertFalse(self.client.get("/api/quant/config").json["configured"])
        self.token["user_quota"]["total_available"] = 5
        self.assertEqual(self.save().status_code, 200)
        self.token["user_quota"]["total_available"] = 0
        self.assertEqual(self.save(key="replacement").status_code, 402)
        with self.client.session_transaction() as session:
            self.assertEqual(app._saved_key(app._newtoken_profile(session["user_id"])), "test-account-key")

    def test_unavailable_wallet_or_key_blocks_calculation(self):
        self.login(self.client, "register", "account-one")
        self.assertEqual(self.save().status_code, 200)
        url = "/api/stock/600519/indicators"
        response = self.usage.return_value
        with (patch.object(app, "indicator_access", side_effect=lambda model, key: quant.require_positive_balance(key)),
              patch.object(app, "public_bars") as bars, patch.object(app, "private_chart") as chart):
            for changes, status in [
                ({"user_quota": {}}, 502), ({"user_quota": {"total_available": True}}, 502),
                ({"user_quota": {"total_available": "10"}}, 502), ({"expires_at": 1}, 403),
                ({"unlimited_quota": False}, 403), ({"unlimited_quota": "true"}, 502),
            ]:
                with self.subTest(changes=changes):
                    response.json.return_value = dict(code=True, data={**self.token, **changes})
                    self.assertEqual(self.client.get(url).status_code, status)
            response.json.return_value = dict(code=True, data={"total_available": 100})
            self.assertIn("允许查询用户额度", self.client.get(url).json["error"])
            response.json.return_value = dict(code=False, data=self.token)
            self.assertEqual(self.client.get(url).status_code, 502)
            response.json.return_value = dict(code=True, data=self.token)
            for upstream, expected in [(302, 502), (401, 401), (403, 403), (500, 502)]:
                response.status_code = upstream
                self.assertEqual(self.client.get(url).status_code, expected)
            self.usage.side_effect = quant.requests.Timeout("test-account-key")
            result = self.client.get(url)
            self.assertEqual(result.status_code, 502)
            self.assertNotIn("test-account-key", result.json["error"])
            bars.assert_not_called()
            chart.assert_not_called()

    @patch("app.indicator_access", side_effect=lambda model, key: quant.require_positive_balance(key))
    @patch("providers.quant.monotonic", return_value=100)
    def test_cooldown_across_stocks_keeps_indicators_locked(self, clock, service):
        self.login(self.client, "register", "limited")
        self.save()
        self.usage.reset_mock()
        self.usage.return_value.status_code = 429
        self.usage.return_value.headers = {"Retry-After": "15"}
        first = self.client.get("/api/stock/002255/indicators")
        self.assertEqual(first.status_code, 429)
        self.assertIn("额度查询受限", first.json["error"])
        self.assertEqual(first.headers["Retry-After"], "15")
        self.usage.return_value.status_code = 200
        clock.return_value += 3
        second = self.client.get("/api/stock/600519/indicators")
        self.assertEqual(second.status_code, 429)
        self.assertEqual(second.json["retry_after"], 12)
        self.assertEqual(self.usage.call_count, 1)
        quant.require_positive_balance("different-test-key")
        self.assertEqual(self.usage.call_count, 2)
        clock.return_value += 12
        self.token["user_quota"]["total_available"] = 0
        self.assertEqual(self.client.get("/api/quant/indicator-access").status_code, 402)
        self.assertEqual(self.usage.call_count, 3)

    def test_same_key_concurrent_checks_share_only_inflight_work(self):
        started, joined = Event(), Event()
        def fetch(*args, **kwargs):
            started.set()
            self.assertTrue(joined.wait(3))
            return self.usage.return_value

        self.usage.side_effect = fetch
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(quant.require_positive_balance, "shared-test-key")
            self.assertTrue(started.wait(3))
            pending = next(iter(quant._inflight.values()))
            wait = pending.result
            def join():
                joined.set()
                return wait()
            with patch.object(pending, "result", join):
                quant.require_positive_balance("shared-test-key")
            first.result()
        self.assertEqual(self.usage.call_count, 1)
        quant.require_positive_balance("shared-test-key")
        self.assertEqual(self.usage.call_count, 2)

    @patch("app.indicator_access", side_effect=lambda model, key: quant.require_positive_balance(key))
    @patch("app.benchmark", return_value={})
    @patch("app.private_chart")
    @patch("app.public_bars")
    def test_watchlist_checks_once_and_locks_without_balance(self, bars, chart, *_):
        self.login(self.client, "register", "watcher")
        frame = pd.DataFrame([dict(date="2026-12-18", open=10, high=11, low=9, close=10, volume=100)] * 40)
        frame.attrs["name"] = "Example"
        bars.return_value = frame
        chart.return_value = dict(gs=True, purple={"lights": [True, False, True]}, dark_pool=20, research=4,
                                  swing=False, valuation="估值合理", main_buy=[])
        url = "/api/watchlist?columns=purple,gs,dark_pool,research,main_buy,valuation,swing"
        for code in ("002255", "600519"):
            self.client.post("/api/watchlist", headers=self.headers, json={"code": code})
        self.assertNotIn("swing", self.client.get(url).json["items"][0])
        self.save()
        self.usage.reset_mock()
        response = self.client.get(url)
        self.assertEqual(self.usage.call_count, 1)
        self.assertEqual(len(response.json["items"]), 2)
        for item in response.json["items"]:
            self.assertTrue({"purple", "gs", "research", "dark_pool", "main_buy", "valuation", "swing"} <= item.keys())
            self.assertEqual(item["valuation"], "估值合理")
            self.assertFalse(item["swing"])
        self.assertEqual(chart.call_count, 2)
        self.token["user_quota"]["total_available"] = 0
        locked = self.client.get(url).json
        self.assertIn("充值", locked["indicator_error"])
        self.assertNotIn("purple", locked["items"][0])
        self.assertNotIn("swing", locked["items"][0])
        self.assertEqual(chart.call_count, 2)

    def test_text_catalog_and_model_entitlement(self):
        catalog = [dict(model_name=name, tags=tags, supported_endpoint_types=types) for name, tags, types in [
            ("vision-chat", "文本生成,视觉理解", ["openai"]), ("happywan", "视频生成", ["openai"]),
            ("picture", "图片生成", ["openai"]), ("another", "", ["openai", "image-generation"]),
        ]]
        quant._catalog.cache_clear()
        self.addCleanup(quant._catalog.cache_clear)
        with patch.object(quant, "_model_data", return_value=catalog):
            self.assertEqual(quant.text_models(), ("vision-chat",))
        with patch.object(quant, "_model_data", return_value=[{"id": "another-model"}]):
            with self.assertRaises(AnalysisError):
                quant.verify_saved("text-model", "test-key")

    def test_completion_accepts_content_blocks_and_reasoning_text(self):
        self.assertEqual(quant._completion_text({"choices": [{"message": {
            "content": [{"type": "text", "text": "好"}, {"text": "的"}]
        }}]}), "好的")
        self.assertEqual(quant._completion_text({"choices": [{"message": {
            "reasoning_content": "可以"
        }}]}), "可以")
        self.assertEqual(quant._completion_text({"output": [{"content": {
            "text": "完成"
        }}]}), "完成")
        self.assertEqual(quant._completion_text({"output_text": "顶层"}), "顶层")
        self.assertEqual(quant._completion_text({"data": {"choices": [{"message": {
            "content": {"type": "text", "text": "包裹"}
        }}]}}), "包裹")
        self.assertTrue(quant._completion_shape_is_valid({"choices": [{"message": {"content": ""}}]}))
        self.assertFalse(quant._completion_shape_is_valid({"error": {"message": "failed"}}))
