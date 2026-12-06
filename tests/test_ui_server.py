from __future__ import annotations

import gzip
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from trinitite.ui_server import make_server


class FakeModel:
    model = "qwen2.5-0.5b-instruct"
    embedding_model = "nomic-embed-text"

    def __init__(self):
        self.available = False
        self.messages = []

    def is_available(self):
        return self.available

    def health(self):
        return {
            "connected": self.available,
            "model_available": self.available,
            "chat_model_available": self.available,
            "embedding_model_available": self.available,
            "model": self.model,
            "embedding_model": self.embedding_model,
            "error": None if self.available else "Model unavailable",
        }

    def chat(self, messages, tools=None):
        self.messages.append(messages)
        return {"content": "Keep clear of damaged power lines. [S1]"}

    def embed(self, texts):
        return [
            [0.0, 1.0] if "alien" in text.casefold() else [1.0, 0.0]
            for text in texts
        ]


class FakeRouter:
    available = True

    def __init__(self):
        self.plan_calls = []

    def map_snapshot(self):
        return {
            "attribution": "© OpenStreetMap contributors",
            "bbox": {"south": 52.0, "west": 21.0, "north": 52.1, "east": 21.1},
            "roads": [
                {
                    "highway": "residential",
                    "name": ["Test Street"],
                    "coordinates": [[52.0, 21.0], [52.01, 21.01]],
                }
            ],
        }

    def plan_route(self, origin, destination, *, avoid_roads=None):
        self.plan_calls.append((origin, destination, avoid_roads))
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
        self.map_tiles = self.root / "warsaw.mbtiles"
        with closing(sqlite3.connect(self.map_tiles)) as connection, connection:
            connection.execute(
                "CREATE TABLE tiles "
                "(zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER, "
                "tile_data BLOB)"
            )
            connection.execute(
                "INSERT INTO tiles VALUES (12, 2233, 1370, ?)",
                (b"test-webp",),
            )
        self.server = make_server(
            data_directory=self.data_directory,
            model=self.model,
            router=self.router,
            allowed_source_urls={"https://www.gov.pl/web/rcb/blackout"},
            map_tiles=self.map_tiles,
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
        self.assertEqual(response["mode"], "local-search")
        self.assertIn("1 matching passages", response["answer"])
        self.assertEqual(response["articles"][0]["id"], "blackout.txt")
        self.assertIn("damaged power lines", response["articles"][0]["text"])

    def test_chat_routes_explicit_request_when_model_is_unavailable(self):
        status, response = self._json_request(
            "/api/chat",
            method="POST",
            payload={
                "message": "Zaplanuje trasę z Wioślarska 8 do Plac Defilad 1"
            },
        )

        self.assertEqual(status, 200)
        self.assertEqual(response["mode"], "local-tools")
        self.assertEqual(
            self.router.plan_calls,
            [("Wioślarska 8", "Plac Defilad 1", [])],
        )
        self.assertEqual(response["answer"], "Trasę wyświetliłem na mapie.")
        self.assertNotIn("Wioślarska", response["answer"])
        self.assertEqual(response["routes"][0]["distance_km"], 1.2)
        self.assertFalse(self.model.messages)

    def test_chat_uses_local_model_with_retrieved_passages(self):
        self.model.available = True
        (self.data_directory / "blackout.json").write_text(
            '{"url":"https://www.gov.pl/web/rcb/blackout"}',
            encoding="utf-8",
        )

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
        self.assertIn('"source": "blackout.txt"', self.model.messages[0][0]["content"])
        self.assertNotIn(str(self.data_directory), self.model.messages[0][0]["content"])
        process = response["process"]
        self.assertEqual(process["question"], "blackout torch")
        self.assertTrue(
            any(event["type"] == "model_request" for event in process["events"])
        )
        self.assertEqual(response["articles"][0]["citation"], "[S1]")
        self.assertEqual(
            response["articles"][0]["source_url"],
            "https://www.gov.pl/web/rcb/blackout",
        )
        search_event = next(
            event
            for event in process["events"]
            if event["type"] == "tool" and event["name"] == "search_knowledge"
        )
        self.assertEqual(search_event["status"], "completed")
        self.assertIn('"citation": "[S1]"', search_event["result"])

    def test_chat_answers_without_local_sources_and_discloses_the_fallback(self):
        self.model.available = True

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
        (self.data_directory / "blackout.json").write_text(
            '{"url":"https://www.gov.pl/web/rcb/blackout"}',
            encoding="utf-8",
        )
        status, response = self._json_request("/api/articles?query=blackout")

        self.assertEqual(status, 200)
        self.assertEqual(response["articles"][0]["source"], "blackout.txt")
        self.assertEqual(
            response["articles"][0]["source_url"],
            "https://www.gov.pl/web/rcb/blackout",
        )

    def test_source_endpoint_serves_cached_local_file(self):
        with patch("trinitite.ui_server._source_is_online", return_value=False):
            with urlopen(self.base_url + "/api/source/blackout.txt") as response:
                self.assertEqual(response.status, 200)
                self.assertIn("text/plain", response.headers["Content-Type"])
                self.assertIn("torch", response.read().decode("utf-8"))

    def test_source_endpoint_rejects_path_traversal(self):
        request = Request(self.base_url + "/api/source/%2E%2E%2Fsecret.txt")
        with self.assertRaises(HTTPError) as raised:
            urlopen(request)
        self.assertEqual(raised.exception.code, 400)
        raised.exception.close()

    def test_source_endpoint_redirects_to_online_official_source(self):
        source = self.data_directory / "blackout.txt"
        source.with_suffix(".json").write_text(
            '{"url":"https://www.gov.pl/web/rcb/blackout"}',
            encoding="utf-8",
        )

        class NoRedirectHandler(HTTPRedirectHandler):
            def redirect_request(self, request, response, code, message, headers, new_url):
                return None

        request = Request(self.base_url + "/api/source/blackout.txt")
        with patch("trinitite.ui_server._source_is_online", return_value=True):
            with self.assertRaises(HTTPError) as raised:
                build_opener(NoRedirectHandler()).open(request)
        self.assertEqual(raised.exception.code, 302)
        self.assertEqual(
            raised.exception.headers["Location"],
            "https://www.gov.pl/web/rcb/blackout",
        )
        raised.exception.close()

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

    def test_map_endpoint_compresses_json_for_gzip_clients(self):
        request = Request(
            self.base_url + "/api/map",
            headers={"Accept-Encoding": "gzip"},
        )
        with urlopen(request) as response:
            compressed = response.read()
            self.assertEqual(response.headers["Content-Encoding"], "gzip")
            self.assertEqual(response.headers["Vary"], "Accept-Encoding")

        payload = json.loads(gzip.decompress(compressed))
        self.assertEqual(payload["attribution"], "© OpenStreetMap contributors")

    def test_map_uses_routing_graph_when_vector_tiles_are_missing(self):
        self.map_tiles.unlink()

        status, style = self._json_request("/map-style.json")
        self.assertEqual(status, 200)
        self.assertEqual(style["name"], "Trinitite offline routing map")
        self.assertEqual(
            style["sources"]["routing-roads"]["data"],
            f"{self.base_url}/api/map.geojson",
        )
        self.assertNotIn("openmaptiles", style["sources"])

        status, geojson = self._json_request("/api/map.geojson")
        self.assertEqual(status, 200)
        road = geojson["features"][0]
        self.assertEqual(road["properties"]["name"], "Test Street")
        self.assertEqual(
            road["geometry"]["coordinates"],
            [[21.0, 52.0], [21.01, 52.01]],
        )

    def test_local_vector_tile_endpoint_serves_gzipped_pbf(self):
        tile_data = gzip.compress(b"test-pbf", mtime=0)
        with closing(sqlite3.connect(self.map_tiles)) as connection, connection:
            connection.execute(
                "UPDATE tiles SET tile_data = ? WHERE zoom_level = 12",
                (tile_data,),
            )

        with urlopen(self.base_url + "/vector-tiles/12/2233/2725.pbf") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(
                response.headers["Content-Type"],
                "application/vnd.mapbox-vector-tile",
            )
            self.assertEqual(response.headers["Content-Encoding"], "gzip")
            self.assertEqual(response.headers["Cache-Control"], "public, max-age=86400")
            self.assertEqual(response.read(), tile_data)

    def test_local_vector_tile_endpoint_rejects_invalid_coordinates(self):
        request = Request(self.base_url + "/vector-tiles/12/4096/0.pbf")
        with self.assertRaises(HTTPError) as raised:
            urlopen(request)
        self.assertEqual(raised.exception.code, 400)
        raised.exception.close()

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
            app_script = response.read()
            self.assertEqual(response.status, 200)
            self.assertIn(b"/api/chat", app_script)
            self.assertIn(b"/map-style.json", app_script)
            self.assertIn(b"planned-route", app_script)
            self.assertNotIn(b"tile.openstreetmap.org", app_script)
        with urlopen(self.base_url + "/styles.css") as response:
            self.assertEqual(response.status, 200)
        for asset_path in (
            "/vendor/maplibre/maplibre-gl.css",
            "/vendor/maplibre/maplibre-gl.js",
            "/vendor/maplibre/LICENSE.txt",
            "/vendor/openfreemap/sprites/ofm.json",
            "/vendor/openfreemap/fonts/Noto%20Sans%20Regular/0-255.pbf",
        ):
            with urlopen(self.base_url + asset_path) as response:
                self.assertEqual(response.status, 200, asset_path)
                self.assertGreater(len(response.read()), 0)

        with urlopen(self.base_url + "/map-style.json") as response:
            style = json.loads(response.read())
        self.assertEqual(
            style["sources"]["openmaptiles"]["tiles"],
            [f"{self.base_url}/vector-tiles/{{z}}/{{x}}/{{y}}.pbf"],
        )
        self.assertEqual(
            style["glyphs"],
            f"{self.base_url}/vendor/openfreemap/fonts/{{fontstack}}/{{range}}.pbf",
        )
        self.assertEqual(style["sprite"], f"{self.base_url}/vendor/openfreemap/sprites/ofm")
        self.assertNotIn("ne2_shaded", style["sources"])
        self.assertNotIn("natural_earth", {layer["id"] for layer in style["layers"]})

        status, health = self._json_request("/api/health")
        self.assertEqual(status, 200)
        self.assertFalse(health["llm_connected"])
        self.assertTrue(health["offline"])


if __name__ == "__main__":
    unittest.main()
