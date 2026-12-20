from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import app


class AccountTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(app, "DB_PATH", Path(directory) / "panel.db"))
        self.enterContext(patch.object(app, "start_opening"))
        self.client = app.app.test_client()
        self.other = app.app.test_client()
        self.headers = {"X-Panel-Request": "1"}

    def login(self, client, username="test-user", password="test-password"):
        return client.post("/api/account/login", headers=self.headers,
                           json=dict(username=username, password=password))

    @patch("app.feed")
    def test_watch_search_and_delete(self, feed):
        feed.return_value = {"items": [dict(code="002255", name="海陆重工"),
                                      dict(code="601963", name="重庆银行"),
                                      dict(code="600519", name="XD贵州茅")]}
        url = "/api/watchlist/search"
        self.assertEqual(self.client.get(url).status_code, 401)
        self.login(self.client)
        for query, expected in [("0022", "002255"), ("海陆", "002255"), ("hlzg", "002255"),
                                ("CQYH", "601963"), ("GZMT", "600519"), ("贵州茅台", "600519")]:
            row = self.client.get(url, query_string={"q": query}).json["items"][0]
            self.assertEqual(row["code"], expected)
        url = "/api/watchlist"
        for body in [dict(code="002255", note="关注"), dict(code="002255")]:
            self.assertEqual(self.client.post(url, headers=self.headers, json=body).status_code, 200)
        with patch("app.public_bars", return_value=None):
            self.assertEqual([r["note"] for r in self.client.get(url).json["items"]], ["关注"])
            self.assertEqual(self.client.delete(url + "/002255", headers=self.headers).status_code, 200)
            self.assertEqual(self.client.get(url).json["items"], [])

    def test_auto_create_and_profile(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        url = "/api/account/profile"
        self.assertEqual(self.client.post(url, headers=self.headers, json={}).status_code, 401)
        created = self.login(self.client)
        self.assertTrue(created.json["created"])
        self.assertEqual(self.login(self.other, "TEST-USER", "wrong-password").status_code, 401)
        self.assertEqual(self.other.get("/api/watchlist").status_code, 401)
        self.assertEqual(self.client.post(url, headers=self.headers, json={"nickname": "  "}).status_code, 400)
        data = {"nickname": "量化小助手"}
        self.assertEqual(self.client.post(url, json=data).status_code, 403)
        self.assertEqual(self.client.post(url, headers=self.headers, json=data).json, data)
        prefs = {"theme": "gold", "density": "compact"}
        self.assertEqual(self.client.post("/api/settings", headers=self.headers, json=prefs).json, prefs)
        login = self.login(self.other, "TEST-USER")
        self.assertEqual(login.json["id"], created.json["id"])
        self.assertFalse(login.json["created"])
        self.assertEqual(login.json["nickname"], data["nickname"])
        self.assertEqual(self.other.get("/api/settings").json, prefs)
        page = self.other.get("/").get_data(as_text=True)
        self.assertIn(">量化小助</span>", page)
        self.assertIn('data-theme="gold"', page)
        self.assertTrue(self.login(self.other, "second-user").json["created"])
        self.assertEqual(self.other.get("/api/settings").json["theme"], "royal")
        self.assertNotIn(data["nickname"], self.other.get("/").get_data(as_text=True))
        stale = {**self.headers, "X-Panel-Account": str(created.json["id"])}
        self.assertEqual(self.other.post(url, headers=stale, json=data).status_code, 401)

    def test_password_change_keeps_only_current_session(self):
        self.login(self.client)
        self.login(self.other)
        url = "/api/account/password"
        credentials = {"current_password": "incorrect", "new_password": "new-password"}
        self.assertEqual(self.client.post(url, headers=self.headers, json=credentials).status_code, 400)
        credentials["current_password"] = "test-password"
        self.assertEqual(self.client.post(url, headers=self.headers, json=credentials).status_code, 200)
        self.assertEqual(self.client.get("/api/watchlist").status_code, 200)
        self.assertEqual(self.other.get("/api/watchlist").status_code, 401)
        self.assertEqual(self.login(self.other).status_code, 401)
        self.assertEqual(self.login(self.other, password="new-password").status_code, 200)
