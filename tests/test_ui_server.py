from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from trinitite.ui_server import make_server


class UIServerTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.data_directory = self.root / "knowledge"
        self.data_directory.mkdir()
        (self.data_directory / "blackout.txt").write_text(
            "During a blackout, use a torch and keep clear of damaged power lines.",
            encoding="utf-8",
        )
        self.server = make_server(data_directory=self.data_directory, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temporary_directory.cleanup()

    def _json_request(self, path: str, *, method: str = "GET", payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(self.base_url + path, data=data, method=method)
        with urlopen(request) as response:
            return response.status, json.loads(response.read())

    def test_chat_returns_matching_local_article_and_discloses_search_mode(self):
        status, response = self._json_request(
            "/api/chat", method="POST", payload={"message": "blackout torch"}
        )

        self.assertEqual(status, 200)
        self.assertEqual(response["mode"], "local-search")
        self.assertIn("1 matching passages", response["answer"])
        self.assertEqual(response["articles"][0]["id"], "blackout.txt")
        self.assertIn("damaged power lines", response["articles"][0]["text"])

    def test_article_search_uses_local_knowledge_files(self):
        status, response = self._json_request("/api/articles?query=blackout")

        self.assertEqual(status, 200)
        self.assertEqual(response["articles"][0]["source"], "blackout.txt")

    def test_empty_chat_message_is_rejected(self):
        request = Request(
            self.base_url + "/api/chat",
            data=b'{"message":"  "}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request)

        self.assertEqual(raised.exception.code, 400)
        self.assertIn("must not be empty", raised.exception.read().decode("utf-8"))
        raised.exception.close()

    def test_ui_and_health_endpoint_are_served(self):
        with urlopen(self.base_url + "/") as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"Trinitite", response.read())
        with urlopen(self.base_url + "/app.js") as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"/api/chat", response.read())
        with urlopen(self.base_url + "/styles.css") as response:
            self.assertEqual(response.status, 200)

        status, health = self._json_request("/api/health")
        self.assertEqual(status, 200)
        self.assertFalse(health["llm_connected"])
        self.assertTrue(health["offline"])


if __name__ == "__main__":
    unittest.main()
