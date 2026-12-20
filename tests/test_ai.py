import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import app
from providers.ai import endpoint, AnalysisError


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, self.headers["Authorization"], body))
        self.send_response(self.server.status)
        self.send_header("Location", "/redirect")
        self.end_headers()
        self.wfile.write(b'{"choices":[{"message":{"content":"summary"}}]}')


class AIClientTests(unittest.TestCase):
    def setUp(self):
        server = HTTPServer(("127.0.0.1", 0), Stub)
        server.requests = []
        server.status = 200
        Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.server = server
        self.client = app.app.test_client()
        self.headers = {"Authorization": "Bearer test-only"}
        self.options = dict(base_url=f"http://127.0.0.1:{server.server_port}/v1", model="user-model")

    def post(self, path, **kwargs):
        return self.client.post(path, json={**self.options, **kwargs}, headers=self.headers)

    def test_connection_and_news(self):
        self.assertEqual(self.post("/api/ai/test").status_code, 200)
        result = self.post("/api/news/analyze", title="市场消息")
        self.assertEqual(result.json, {"content": "summary"})
        path, auth, body = self.server.requests[-1]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(auth, self.headers["Authorization"])
        self.assertEqual(body["model"], "user-model")
        self.assertEqual(body["messages"][-1]["content"], "市场消息")

    @patch("providers.ai.requests.get")
    def test_research_and_full_endpoint(self, get):
        get.return_value.content = b'<div class="ctx-content">public report</div>'
        result = self.post("/api/research/analyze", id="AP123456789012",
                           base_url=self.options["base_url"] + "/chat/completions")
        self.assertEqual(result.json, {"content": "summary"})
        path, _, body = self.server.requests[-1]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["messages"][-1]["content"], "public report")
        self.assertNotIn("Authorization", str(get.call_args))
        get.return_value.content = b"<html></html>"
        self.assertEqual(self.post("/api/research/analyze", id="AP123456789012").status_code, 502)
        self.assertEqual(len(self.server.requests), 1)

    def test_rejected_input(self):
        for url in ("http://example.org", "https://127.0.0.2", "https://u:p@example.org", "https://a?key=x"):
            self.assertEqual(self.post("/api/ai/test", base_url=url).status_code, 400)
        self.assertEqual(self.client.post("/api/ai/test", json=self.options).status_code, 401)
        with self.assertRaises(AnalysisError):
            endpoint(self.options["base_url"], False)
        self.assertFalse(self.server.requests)

    def test_no_redirects(self):
        for status, expected in [(307, 502), (401, 401), (403, 403), (429, 429), (500, 502)]:
            self.server.status = status
            self.assertEqual(self.post("/api/ai/test").status_code, expected)
        self.assertEqual(len(self.server.requests), 5)

    def test_settings_never_store_key(self):
        with TemporaryDirectory() as directory, patch.object(app, "DB_PATH", Path(directory) / "test.db"):
            result = self.client.post("/api/settings", json={"theme": "red", "ai_api_key": "test-only"})
            self.assertEqual(result.json, {"theme": "red", "density": "comfortable"})
            db = app.db()
            try:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM settings").fetchone()[0], 1)
            finally:
                db.close()
