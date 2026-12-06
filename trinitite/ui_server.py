"""Serve the local UI and expose local-knowledge search over HTTP."""

from __future__ import annotations

import argparse
import asyncio
import gzip
import json
import logging
import mimetypes
import os
import sqlite3
from contextlib import closing
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from trinitite.agent import ChatModel, CrisisAgent
from trinitite.govpl import load_sources
from trinitite.knowledge import LocalKnowledgeBase, SearchResult
from trinitite.local_model import LocalModelError, OllamaClient
from trinitite.routing import RoutePlanningError, WarsawRouter

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UI_DIRECTORY = ROOT / "ui"
DEFAULT_OSM_MAP = ROOT / "data" / "osm" / "warsaw_drive.json.gz"
DEFAULT_MAP_TILES = ROOT / "data" / "osm" / "warsaw-openfreemap.mbtiles"
DEFAULT_MAP_STYLE = DEFAULT_UI_DIRECTORY / "vendor" / "openfreemap" / "liberty-style.json"
MAX_REQUEST_BYTES = 16_384
MAX_QUERY_LENGTH = 500
MAX_SOURCE_BYTES = 20 * 1024 * 1024
LOGGER = logging.getLogger(__name__)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def _source_is_online(source_url: str) -> bool:
    request = Request(
        source_url,
        headers={"Range": "bytes=0-0", "User-Agent": "TrinititeSourceCheck/1.0"},
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=2) as response:
            response.read(1)
            return 200 <= response.status < 500
    except HTTPError as error:
        return 300 <= error.code < 400
    except (URLError, TimeoutError, OSError):
        return False


def _serialize_result(result: SearchResult, knowledge: LocalKnowledgeBase) -> dict[str, str]:
    source_path = Path(result.source).resolve()
    try:
        article_id = source_path.relative_to(knowledge.directory.resolve()).as_posix()
    except ValueError as error:
        raise ValueError("Search result is outside the local knowledge directory.") from error
    serialized = {
        "id": article_id,
        "title": getattr(result, "title", None) or source_path.name,
        "source": source_path.name,
        "section": result.section,
        "text": result.text,
    }
    source_url = getattr(result, "source_url", None)
    if source_url:
        serialized["source_url"] = source_url
    return serialized


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _read_map_tile(
    database_path: Path, zoom: int, x: int, y: int
) -> bytes | None:
    if not database_path.is_file():
        return None
    tms_y = (1 << zoom) - 1 - y
    database_uri = f"{database_path.as_uri()}?mode=ro"
    with closing(sqlite3.connect(database_uri, uri=True)) as connection:
        row = connection.execute(
            """
            SELECT tile_data FROM tiles
            WHERE zoom_level = ? AND tile_column = ? AND tile_row = ?
            """,
            (zoom, x, tms_y),
        ).fetchone()
    return row[0] if row else None


def _routing_map_geojson(snapshot: dict[str, Any]) -> dict[str, Any]:
    features: list[dict[str, Any]] = []
    for road in snapshot["roads"]:
        coordinates = road.get("coordinates")
        if not isinstance(coordinates, list) or len(coordinates) < 2:
            continue
        line: list[list[float]] = []
        for coordinate in coordinates:
            if (
                not isinstance(coordinate, (list, tuple))
                or len(coordinate) < 2
                or not isinstance(coordinate[0], (int, float))
                or not isinstance(coordinate[1], (int, float))
            ):
                line = []
                break
            latitude, longitude = coordinate[:2]
            line.append([float(longitude), float(latitude)])
        if len(line) < 2:
            continue
        names = road.get("name")
        name = names[0] if isinstance(names, list) and names else ""
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "highway": road.get("highway", "unclassified"),
                    "name": name if isinstance(name, str) else "",
                },
                "geometry": {"type": "LineString", "coordinates": line},
            }
        )
    return {"type": "FeatureCollection", "features": features}


def _offline_map_style(
    tile_origin: str, *, vector_tiles_available: bool = True
) -> dict[str, Any]:
    if not vector_tiles_available:
        return {
            "version": 8,
            "name": "Trinitite offline routing map",
            "sources": {
                "routing-roads": {
                    "type": "geojson",
                    "data": f"{tile_origin}/api/map.geojson",
                }
            },
            "layers": [
                {
                    "id": "background",
                    "type": "background",
                    "paint": {"background-color": "#f3f1ec"},
                },
                {
                    "id": "routing-roads",
                    "type": "line",
                    "source": "routing-roads",
                    "layout": {
                        "line-cap": "round",
                        "line-join": "round",
                    },
                    "paint": {
                        "line-color": [
                            "match",
                            ["get", "highway"],
                            "motorway",
                            "#e89a70",
                            "trunk",
                            "#e8b77c",
                            "primary",
                            "#f0d091",
                            "#ffffff",
                        ],
                        "line-width": [
                            "interpolate",
                            ["linear"],
                            ["zoom"],
                            8,
                            1,
                            15,
                            4,
                        ],
                    },
                },
            ],
        }

    style = json.loads(DEFAULT_MAP_STYLE.read_text(encoding="utf-8"))
    sources = style["sources"]
    sources.pop("ne2_shaded", None)
    vector_source = sources["openmaptiles"]
    vector_source.pop("url", None)
    vector_source["tiles"] = [f"{tile_origin}/vector-tiles/{{z}}/{{x}}/{{y}}.pbf"]
    vector_source["minzoom"] = 8
    vector_source["maxzoom"] = 15
    vector_source["bounds"] = [20.653, 52.041, 21.408, 52.451]
    vector_source["attribution"] = (
        "© OpenFreeMap © OpenMapTiles © OpenStreetMap contributors"
    )
    style["sprite"] = f"{tile_origin}/vendor/openfreemap/sprites/ofm"
    style["glyphs"] = (
        f"{tile_origin}/vendor/openfreemap/fonts/{{fontstack}}/{{range}}.pbf"
    )
    style["layers"] = [
        layer for layer in style["layers"] if layer.get("id") != "natural_earth"
    ]
    return style


def make_server(
    *,
    data_directory: Path,
    ui_directory: Path = DEFAULT_UI_DIRECTORY,
    port: int = 8000,
    model: OllamaClient | None = None,
    router: WarsawRouter | None = None,
    allowed_source_urls: set[str] | None = None,
    map_tiles: Path = DEFAULT_MAP_TILES,
) -> ThreadingHTTPServer:
    """Create a loopback-only server for the UI and local search API."""
    data_directory = data_directory.resolve()
    ui_directory = ui_directory.resolve()
    if allowed_source_urls is None:
        allowed_source_urls = set(load_sources(ROOT / "config" / "govpl_sources.txt"))
    map_tiles = map_tiles.resolve()
    if not ui_directory.is_dir():
        raise FileNotFoundError(f"UI directory does not exist: {ui_directory}")

    knowledge = LocalKnowledgeBase(data_directory)
    model = model or OllamaClient()
    router = router or WarsawRouter(DEFAULT_OSM_MAP)
    agent = CrisisAgent(knowledge, model=model, router=router)

    class RequestHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(ui_directory), **kwargs)

        def _has_loopback_host(self) -> bool:
            host_header = self.headers.get("Host", "")
            try:
                parsed_host = urlsplit(f"//{host_header}")
                port = parsed_host.port
            except ValueError:
                return False
            return parsed_host.hostname in {"127.0.0.1", "localhost"} and port in {
                None,
                self.server.server_port,
            }

        def _send_json(
            self,
            status: int,
            payload: dict[str, Any],
            *,
            compress: bool = False,
        ) -> None:
            body = _json_bytes(payload)
            accepts_gzip = "gzip" in self.headers.get("Accept-Encoding", "").lower()
            if compress and accepts_gzip:
                body = gzip.compress(body, compresslevel=6, mtime=0)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if compress:
                self.send_header("Vary", "Accept-Encoding")
                if accepts_gzip:
                    self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            self.wfile.write(body)

        def _search_results(self, query: str) -> list[dict[str, str]]:
            if not query.strip():
                return []
            if len(query) > MAX_QUERY_LENGTH:
                raise ValueError(f"Search query must be at most {MAX_QUERY_LENGTH} characters.")
            return [
                _serialize_result(result, knowledge)
                for result in knowledge.search(query)
            ]

        def do_GET(self) -> None:
            if not self._has_loopback_host():
                self._send_json(403, {"error": "Only loopback hostnames are allowed."})
                return
            parsed = urlsplit(self.path)
            if parsed.path == "/api/health":
                model_status = model.health()
                model_connected = model_status["connected"]
                self._send_json(
                    200,
                    {
                        "status": (
                            "ok" if model_status["model_available"] else "unavailable"
                        ),
                        "mode": (
                            "local-llm"
                            if model_status["model_available"]
                            else "local-search"
                        ),
                        "llm_connected": model_connected,
                        "model_available": model_status["model_available"],
                        "chat_model_available": model_status["chat_model_available"],
                        "embedding_model_available": model_status[
                            "embedding_model_available"
                        ],
                        "model": model.model,
                        "embedding_model": model.embedding_model,
                        "error": model_status["error"],
                        "route_planner_ready": router.available,
                        "offline": True,
                    },
                )
                return
            source_prefix = "/api/source/"
            if parsed.path.startswith(source_prefix):
                source_id = unquote(parsed.path[len(source_prefix) :])
                relative_path = Path(source_id)
                if (
                    not source_id
                    or "\x00" in source_id
                    or relative_path.is_absolute()
                    or ".." in relative_path.parts
                ):
                    self._send_json(400, {"error": "Invalid local source identifier."})
                    return
                try:
                    source_path = (knowledge.directory / relative_path).resolve()
                    source_path.relative_to(knowledge.directory.resolve())
                except (OSError, ValueError):
                    self._send_json(404, {"error": "Local source not found."})
                    return
                if (
                    not source_path.is_file()
                    or source_path.suffix.lower() not in knowledge.SUPPORTED_SUFFIXES
                ):
                    self._send_json(404, {"error": "Local source not found."})
                    return
                if source_path.stat().st_size > MAX_SOURCE_BYTES:
                    self._send_json(413, {"error": "Local source is too large to open."})
                    return

                source_url = knowledge.source_url(source_path)
                if (
                    source_url in allowed_source_urls
                    and _source_is_online(source_url)
                ):
                    self.send_response(302)
                    self.send_header("Location", source_url)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                content = source_path.read_bytes()
                content_type, _ = mimetypes.guess_type(source_path.name)
                if content_type is None:
                    content_type = "application/octet-stream"
                if content_type.startswith("text/"):
                    content_type += "; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header(
                    "Content-Disposition",
                    f"inline; filename*=UTF-8''{quote(source_path.name)}",
                )
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if content_type.startswith("text/html"):
                    self.send_header(
                        "Content-Security-Policy",
                        "default-src 'none'; img-src data: https:; "
                        "style-src 'unsafe-inline' https:; base-uri 'none'",
                    )
                self.end_headers()
                try:
                    self.wfile.write(content)
                except (
                    BrokenPipeError,
                    ConnectionAbortedError,
                    ConnectionResetError,
                ):
                    LOGGER.debug("Client disconnected while receiving a source file.")
                return
            if parsed.path == "/api/map":
                if not router.available:
                    self._send_json(
                        503,
                        {"error": "Warsaw's offline OSM map has not been downloaded."},
                    )
                    return
                self._send_json(200, router.map_snapshot(), compress=True)
                return
            if parsed.path == "/api/map.geojson":
                if not router.available:
                    self._send_json(
                        503,
                        {"error": "Warsaw's offline OSM map has not been downloaded."},
                    )
                    return
                self._send_json(
                    200,
                    _routing_map_geojson(router.map_snapshot()),
                    compress=True,
                )
                return
            if parsed.path == "/map-style.json":
                request_host = urlsplit(f"//{self.headers['Host']}")
                tile_origin = f"http://{request_host.hostname}:{self.server.server_port}"
                self._send_json(
                    200,
                    _offline_map_style(
                        tile_origin, vector_tiles_available=map_tiles.is_file()
                    ),
                )
                return
            if parsed.path.startswith("/vector-tiles/"):
                parts = parsed.path.strip("/").split("/")
                if (
                    len(parts) != 4
                    or not parts[3].endswith(".pbf")
                    or not all(part.isdigit() for part in parts[1:3])
                ):
                    self._send_json(400, {"error": "Invalid map tile path."})
                    return
                zoom = int(parts[1])
                x = int(parts[2])
                y_text = parts[3][:-4]
                if (
                    not y_text.isdigit()
                    or not 0 <= zoom <= 19
                    or not 0 <= x < (1 << zoom)
                    or not 0 <= int(y_text) < (1 << zoom)
                ):
                    self._send_json(400, {"error": "Invalid map tile coordinates."})
                    return
                tile = _read_map_tile(map_tiles, zoom, x, int(y_text))
                if tile is None:
                    self.send_error(404, "Offline map tile not found.")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.mapbox-vector-tile")
                self.send_header("Content-Length", str(len(tile)))
                self.send_header("Cache-Control", "public, max-age=86400")
                if tile.startswith(b"\x1f\x8b"):
                    self.send_header("Content-Encoding", "gzip")
                self.end_headers()
                self.wfile.write(tile)
                return
            if parsed.path == "/api/articles":
                query = parse_qs(parsed.query).get("query", [""])[0]
                try:
                    results = self._search_results(query)
                except ValueError as error:
                    self._send_json(400, {"error": str(error)})
                    return
                self._send_json(200, {"query": query, "articles": results})
                return
            if parsed.path.startswith("/api/"):
                self._send_json(404, {"error": "API endpoint not found."})
                return
            super().do_GET()

        def do_POST(self) -> None:
            if not self._has_loopback_host():
                self._send_json(403, {"error": "Only loopback hostnames are allowed."})
                return
            endpoint = urlsplit(self.path).path
            if endpoint not in {"/api/chat", "/api/route"}:
                self._send_json(404, {"error": "API endpoint not found."})
                return
            route_endpoint = endpoint == "/api/route"
            content_length = self.headers.get("Content-Length")
            if content_length is None:
                self._send_json(411, {"error": "Content-Length is required."})
                return
            try:
                size = int(content_length)
            except ValueError:
                self._send_json(400, {"error": "Invalid Content-Length."})
                return
            if size < 0 or size > MAX_REQUEST_BYTES:
                self._send_json(413, {"error": "Request body is too large."})
                return
            try:
                payload = json.loads(self.rfile.read(size))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._send_json(400, {"error": "Request body must be valid JSON."})
                return
            if route_endpoint:
                if not isinstance(payload, dict):
                    self._send_json(400, {"error": "Request body must be an object."})
                    return
                origin = payload.get("origin")
                destination = payload.get("destination")
                avoid_roads = payload.get("avoid_roads", [])
                if (
                    not isinstance(origin, str)
                    or not isinstance(destination, str)
                    or not isinstance(avoid_roads, list)
                    or any(not isinstance(road, str) for road in avoid_roads)
                ):
                    self._send_json(
                        400,
                        {
                            "error": (
                                "Route requests need text 'origin', 'destination', "
                                "and a list of text 'avoid_roads'."
                            )
                        },
                    )
                    return
                try:
                    route = router.plan_route(
                        origin, destination, avoid_roads=avoid_roads
                    )
                except RoutePlanningError as error:
                    status = 503 if not router.available else 400
                    self._send_json(status, {"error": str(error)})
                    return
                self._send_json(200, {"mode": "route", "route": route})
                return
            if not isinstance(payload, dict) or not isinstance(payload.get("message"), str):
                self._send_json(400, {"error": "A text 'message' field is required."})
                return
            query = payload["message"].strip()
            if not query:
                self._send_json(400, {"error": "Message must not be empty."})
                return
            try:
                results = self._search_results(query)
            except ValueError as error:
                self._send_json(400, {"error": str(error)})
                return
            deterministic_query = agent.can_answer_without_model(query)
            model_available = model.health()["model_available"]
            if not model_available and not deterministic_query:
                self._send_json(
                    200,
                    {
                        "mode": "local-search",
                        "answer": (
                            f"Found {len(results)} matching passages in local files."
                            if results
                            else "No matching passages were found in local files."
                        ),
                        "articles": results,
                        "routes": [],
                    },
                )
                return

            routes: list[dict[str, Any]] = []
            articles_by_citation: dict[str, dict[str, str]] = {}
            process_events: list[dict[str, Any]] = []
            tool_events: dict[str, dict[str, Any]] = {}
            model_name = getattr(model, "model", "injected")
            if not isinstance(model_name, str):
                model_name = "injected"

            async def authorize_report(call_id: str, report: str) -> bool:
                return False

            async def on_tool_update(
                call_id: str,
                name: str,
                arguments: dict[str, Any],
                result: str | None,
                status: str,
            ) -> None:
                event = tool_events.get(call_id)
                if event is None:
                    event = {
                        "type": "tool",
                        "name": name,
                        "arguments": json.loads(
                            json.dumps(arguments, ensure_ascii=False)
                        ),
                        "status": status,
                        "result": result,
                    }
                    process_events.append(event)
                    tool_events[call_id] = event
                else:
                    event["status"] = status
                    event["result"] = result
                if name == "plan_route" and status == "completed" and result:
                    route = json.loads(result)
                    if isinstance(route, dict):
                        routes.append(route)
                if name == "search_knowledge" and status == "completed" and result:
                    search_result = json.loads(result)
                    matches = search_result.get("results")
                    if not isinstance(matches, list):
                        raise LocalModelError(
                            "Agent returned invalid local search results."
                        )
                    for match in matches:
                        if not isinstance(match, dict):
                            raise LocalModelError(
                                "Agent returned an invalid local source."
                            )
                        source_id = match.get("source")
                        section = match.get("section")
                        text = match.get("text")
                        title = match.get("title")
                        citation = match.get("citation")
                        if (
                            not isinstance(source_id, str)
                            or not isinstance(section, str)
                            or not isinstance(text, str)
                            or not isinstance(title, str)
                            or not isinstance(citation, str)
                        ):
                            raise LocalModelError(
                                "Agent returned incomplete local source information."
                            )
                        relative_path = Path(source_id)
                        if relative_path.is_absolute() or ".." in relative_path.parts:
                            raise LocalModelError(
                                "Agent returned an invalid local source identifier."
                            )
                        source_path = (knowledge.directory / relative_path).resolve()
                        try:
                            source_path.relative_to(knowledge.directory.resolve())
                        except ValueError as error:
                            raise LocalModelError(
                                "Agent returned a source outside the local library."
                            ) from error
                        source_url = knowledge.source_url(source_path)
                        article = _serialize_result(
                            SearchResult(
                                text=text,
                                source=str(source_path),
                                section=section,
                                source_url=source_url,
                                title=title,
                            ),
                            knowledge,
                        )
                        article["citation"] = citation
                        articles_by_citation[citation] = article

            async def on_model_request(
                messages: list[dict[str, Any]],
                tools: list[dict[str, Any]],
            ) -> None:
                process_events.append(
                    {
                        "type": "model_request",
                        "messages": json.loads(
                            json.dumps(messages, ensure_ascii=False)
                        ),
                        "tools": json.loads(json.dumps(tools, ensure_ascii=False)),
                    }
                )

            def process_trace() -> dict[str, Any]:
                return {
                    "question": query,
                    "model": model_name,
                    "stream": False,
                    "events": process_events,
                }

            def response_articles() -> list[dict[str, str]]:
                return list(articles_by_citation.values()) or results

            try:
                answer = asyncio.run(
                    agent.answer(
                        query,
                        authorize_report=authorize_report,
                        on_tool_update=on_tool_update,
                        on_model_request=on_model_request,
                    )
                )
            except LocalModelError as error:
                for event in process_events:
                    if event["type"] == "tool" and event["status"] == "in_progress":
                        event["status"] = "failed"
                        event["result"] = json.dumps(
                            {"error": str(error)}, ensure_ascii=False
                        )
                self._send_json(
                    502,
                    {
                        "error": str(error),
                        "articles": response_articles(),
                        "routes": routes,
                        "process": process_trace(),
                    },
                )
                return
            if routes:
                answer = "Trasę wyświetliłem na mapie."
            self._send_json(
                200,
                {
                    "mode": "local-tools" if deterministic_query else "local-llm",
                    "answer": answer,
                    "articles": response_articles(),
                    "routes": routes,
                    "process": process_trace(),
                },
            )

    class LoopbackHTTPServer(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    return LoopbackHTTPServer(("127.0.0.1", port), RequestHandler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the local Trinitite UI.")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(os.environ.get("TRINITITE_DATA_DIR", ROOT / "data" / "govpl")),
        help="Directory containing local knowledge files.",
    )
    parser.add_argument(
        "--map-tiles",
        type=Path,
        default=DEFAULT_MAP_TILES,
        help="MBTiles database to serve.",
    )
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")

    server = make_server(
        data_directory=args.data_dir,
        port=args.port,
        map_tiles=args.map_tiles,
    )
    print(f"Trinitite UI listening at http://127.0.0.1:{server.server_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Trinitite UI.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
