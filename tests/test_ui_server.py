from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from unittest.mock import patch

from trinitite.local_model import LocalModelError
from trinitite.ui_server import make_server


class NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


class FakeModel:
    def __init__(self):
        self.error = None
        self.messages = []

    def chat(self, messages, tools=None):
        if self.error is not None:
            raise self.error
        self.messages.append(messages)
        return {"content": "Keep clear of damaged power lines. [S1]"}

    def embed(self, texts):
        vectors = []
        for text in texts:
            folded = text.casefold()
            if "aliens" in folded:
                vectors.append([-1.0, 0.0])
            elif any(term in folded for term in ("torch", "lighting")):
                vectors.append([1.0, 0.0])
            elif "flood" in folded or "upstairs" in folded:
                vectors.append([0.0, 1.0])
            else:
                vectors.append([-1.0, 0.0])
        return vectors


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
        (self.data_directory / "blackout.json").write_text(
            json.dumps(
                {
                    "url": "https://www.gov.pl/web/rcb/blackout",
                    "title": "Blackout safety guidance",
                }
            ),
            encoding="utf-8",
        )
        (self.data_directory / "flood.txt").write_text(
            "Move valuables upstairs when flood water rises.",
            encoding="utf-8",
        )
        self.model = FakeModel()
        self.router = FakeRouter()
        self.server = make_server(
            data_directory=self.data_directory,
            model=self.model,
            router=self.router,
            allowed_source_urls={"https://www.gov.pl/web/rcb/blackout"},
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
            "/api/chat",
            method="POST",
            payload={"message": "How do I keep portable lighting during a power cut?"},
        )

        self.assertEqual(status, 200)
        self.assertEqual(response["mode"], "local-llm")
        self.assertIn("Keep clear", response["answer"])
        self.assertEqual(response["articles"][0]["id"], "blackout.txt")
        self.assertEqual(response["articles"][0]["title"], "Blackout safety guidance")
        self.assertIn("damaged power lines", response["articles"][0]["text"])
        self.assertEqual(
            response["articles"][0]["source_url"],
            "https://www.gov.pl/web/rcb/blackout",
        )
        self.assertNotIn(str(self.root), response["answer"])
        self.assertNotIn("Źródła lokalne:", response["answer"])
        self.assertNotIn("https://www.gov.pl/web/rcb/blackout", response["answer"])
        self.assertIn(
            "https://www.gov.pl/web/rcb/blackout",
            self.model.messages[0][0]["content"],
        )
        process = response["process"]
        self.assertEqual(process["question"], "How do I keep portable lighting during a power cut?")
        model_request = next(
            event for event in process["events"] if event["type"] == "model_request"
        )
        self.assertEqual(model_request["messages"], self.model.messages[0])
        self.assertIn(
            "search_knowledge",
            [tool["function"]["name"] for tool in model_request["tools"]],
        )
        search_event = next(
            event
            for event in process["events"]
            if event["type"] == "tool" and event["name"] == "search_knowledge"
        )
        self.assertIn(
            "damaged power lines",
            json.loads(search_event["result"])["results"][0]["text"],
        )
        self.assertNotIn("source_id", search_event["result"])
        self.assertNotIn(str(self.root), json.dumps(process))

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
        payload = json.loads(raised.exception.read())
        self.assertIn("Ollama is unavailable", payload["error"])
        self.assertTrue(payload["process"]["events"])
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
        self.assertIn("Blackout safety guidance", self.model.messages[0][0]["content"])
        self.assertNotIn("source_id", self.model.messages[0][0]["content"])

    def test_source_link_redirects_to_official_page_when_online(self):
        with patch("trinitite.ui_server._source_is_online", return_value=True):
            with self.assertRaises(HTTPError) as raised:
                build_opener(NoRedirectHandler()).open(
                    self.base_url + "/api/source/blackout.txt"
                )

        self.assertEqual(raised.exception.code, 302)
        self.assertEqual(
            raised.exception.headers["Location"],
            "https://www.gov.pl/web/rcb/blackout",
        )
        raised.exception.close()

    def test_source_link_opens_cached_file_when_offline(self):
        with patch("trinitite.ui_server._source_is_online", return_value=False):
            with urlopen(self.base_url + "/api/source/blackout.txt") as response:
                content = response.read().decode("utf-8")

        self.assertEqual(content, "During a blackout, use a torch and keep clear of damaged power lines.")
        self.assertEqual(response.headers["Content-Type"], "text/plain; charset=utf-8")

    def test_source_link_rejects_path_traversal(self):
        request = Request(self.base_url + "/api/source/%2e%2e/README.md")

        with self.assertRaises(HTTPError) as raised:
            urlopen(request)

        self.assertEqual(raised.exception.code, 400)
        raised.exception.close()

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
