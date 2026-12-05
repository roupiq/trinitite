from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from trinitite.local_model import LocalModelError
from trinitite.ui_server import make_server


class FakeModel:
    def __init__(self):
        self.error = None
        self.messages = []

    def chat(self, messages, tools=None):
        if self.error is not None:
            raise self.error
        self.messages.append(messages)
        return {"content": "Keep clear of damaged power lines. [S1]"}


class FakeRouter:
    available = True

    def map_snapshot(self):
        return {
            "attribution": "© OpenStreetMap contributors",
            "bbox": {"south": 52.0, "west": 21.0, "north": 52.1, "east": 21.1},
            "roads": [],
        }

    def plan_route(self, origin, destination, *, avoid_roads=None):
        return {
            "origin": origin,
            "destination": destination,
            "distance_km": 1.2,
            "estimated_minutes": 4,
            "estimate_note": "No live traffic.",
            "avoided_roads": avoid_roads or [],
            "steps": [{"road": "Test Street", "distance_km": 1.2}],
            "coordinates": [[52.0, 21.0], [52.01, 21.01]],
            "attribution": "© OpenStreetMap contributors",
        }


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
        self.model = FakeModel()
        self.router = FakeRouter()
        self.server = make_server(
            data_directory=self.data_directory,
            model=self.model,
            router=self.router,
            port=0,
        )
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
        self.assertEqual(response["mode"], "local-llm")
        self.assertIn("Keep clear", response["answer"])
        self.assertEqual(response["articles"][0]["id"], "blackout.txt")
        self.assertIn("damaged power lines", response["articles"][0]["text"])

    def test_chat_reports_local_model_errors_as_service_unavailable(self):
        self.model.error = LocalModelError("Ollama is unavailable.")
        request = Request(
            self.base_url + "/api/chat",
            data=json.dumps({"message": "blackout"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        with self.assertRaises(HTTPError) as raised:
            urlopen(request)

        self.assertEqual(raised.exception.code, 503)
        self.assertIn("Ollama is unavailable", raised.exception.read().decode("utf-8"))
        raised.exception.close()

    def test_chat_uses_local_model_with_retrieved_passages(self):
        status, response = self._json_request(
            "/api/chat", method="POST", payload={"message": "blackout torch"}
        )

        self.assertEqual(status, 200)
        self.assertEqual(response["mode"], "local-llm")
        self.assertIn("[S1]", response["answer"])
        self.assertIn(
            "damaged power lines",
            self.model.messages[0][0]["content"],
        )
        self.assertIn('"citation": "[S1]"', self.model.messages[0][0]["content"])
        self.assertIn("blackout.txt", self.model.messages[0][0]["content"])

    def test_chat_answers_without_local_sources_and_discloses_the_fallback(self):
        status, response = self._json_request(
            "/api/chat", method="POST", payload={"message": "aliens"}
        )

        self.assertEqual(status, 200)
        self.assertEqual(response["mode"], "local-llm")
        self.assertIn("Keep clear", response["answer"])
        self.assertNotIn("[S1]", response["answer"])
        self.assertIn("nie ma lokalnych cytowań", response["answer"])
        self.assertTrue(self.model.messages)

    def test_article_search_uses_local_knowledge_files(self):
        status, response = self._json_request("/api/articles?query=blackout")

        self.assertEqual(status, 200)
        self.assertEqual(response["articles"][0]["source"], "blackout.txt")

    def test_route_api_returns_route_from_local_router(self):
        status, response = self._json_request(
            "/api/route",
            method="POST",
            payload={
                "origin": "52.0, 21.0",
                "destination": "52.01, 21.01",
                "avoid_roads": ["S8"],
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(response["route"]["avoided_roads"], ["S8"])
        self.assertEqual(response["route"]["steps"][0]["road"], "Test Street")

    def test_map_endpoint_returns_osm_attribution_and_roads(self):
        status, response = self._json_request("/api/map")

        self.assertEqual(status, 200)
        self.assertEqual(response["attribution"], "© OpenStreetMap contributors")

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
        self.assertTrue(health["llm_connected"])
        self.assertTrue(health["model_available"])
        self.assertEqual(health["mode"], "local-llm")
        self.assertTrue(health["offline"])


if __name__ == "__main__":
    unittest.main()
