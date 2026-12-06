"""Offline routing and user-reported road closures for the Warsaw OSM extract."""

from __future__ import annotations

import difflib
import gzip
import heapq
import json
import math
import os
import re
import tempfile
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


class RoutePlanningError(ValueError):
    """Raised when a location, closure, or route cannot be resolved."""


_COORDINATES = re.compile(
    r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;]\s*(-?\d{1,3}(?:\.\d+)?)\s*$"
)
_HOUSE_NUMBER = re.compile(r"^(?P<street>.+?)\s+(?P<number>\d+[a-z]?(?:/\d+[a-z]?)?)$")
_PREFIXES = {"al", "aleja", "aleje", "plac", "pl", "rondo", "ul", "ulica"}
_DEFAULT_SPEEDS_KPH = {
    "motorway": 90,
    "motorway_link": 50,
    "trunk": 70,
    "trunk_link": 50,
    "primary": 50,
    "primary_link": 40,
    "secondary": 50,
    "secondary_link": 40,
    "tertiary": 40,
    "tertiary_link": 30,
    "unclassified": 30,
    "residential": 30,
    "living_street": 15,
    "service": 15,
}
_MAP_ROAD_CLASSES = {
    "motorway",
    "motorway_link",
    "trunk",
    "trunk_link",
    "primary",
    "primary_link",
    "secondary",
    "secondary_link",
    "tertiary",
    "tertiary_link",
}


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    ascii_text = "".join(char for char in decomposed if not unicodedata.combining(char))
    tokens = re.findall(r"[a-z0-9]+", ascii_text)
    if tokens and tokens[0] in _PREFIXES:
        tokens.pop(0)
    return " ".join(tokens)


def _normalize_location_query(value: str) -> str:
    normalized = _normalize(value)
    return re.sub(r"\s+(?:w\s+)?(?:warszawie|warszawa)$", "", normalized)


def _tag_values(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if item]
    return []


def _distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    value = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    value = min(1.0, max(0.0, value))
    return 6_371_000 * 2 * math.atan2(math.sqrt(value), math.sqrt(1 - value))


class WarsawRouter:
    def __init__(
        self,
        map_path: Path,
        closures_path: Path | None = None,
        *,
        max_snap_distance_m: float = 2_500,
    ) -> None:
        self.map_path = map_path
        self.closures_path = closures_path or map_path.with_name("road_closures.json")
        self.max_snap_distance_m = max_snap_distance_m
        self._loaded_path: Path | None = None
        self._nodes: dict[str, tuple[float, float]] = {}
        self._edges: list[dict[str, Any]] = []
        self._adjacency: dict[str, list[dict[str, Any]]] = {}
        self._places: dict[str, list[tuple[str, tuple[float, float]]]] = {}
        self._roads: dict[str, list[tuple[str, tuple[float, float]]]] = {}
        self._bounds: dict[str, float] = {}
        self._map_roads: list[dict[str, Any]] = []

    @property
    def available(self) -> bool:
        return self.map_path.is_file()

    def _load(self) -> None:
        if self._loaded_path == self.map_path and self._nodes:
            return
        if not self.map_path.is_file():
            raise RoutePlanningError(
                "Warsaw's offline OSM map is not downloaded. "
                "Run `python3 -m trinitite.osm_map` first."
            )
        try:
            with gzip.open(self.map_path, "rt", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as error:
            raise RoutePlanningError(f"Could not read the OSM map: {error}") from error
        if data.get("source") != "OpenStreetMap":
            raise RoutePlanningError("The route graph is not an OpenStreetMap extract.")

        self._nodes = {
            str(node["id"]): (float(node["lat"]), float(node["lon"]))
            for node in data.get("nodes", [])
        }
        self._edges = data.get("edges", [])
        self._bounds = data.get("bbox", {})
        self._adjacency = defaultdict(list)
        road_points: dict[str, list[tuple[float, float, float]]] = defaultdict(list)
        road_labels: dict[str, str] = {}
        map_roads: list[dict[str, Any]] = []
        seen_map_edges: set[tuple[str, str, str]] = set()

        for edge in self._edges:
            source = str(edge.get("u", ""))
            target = str(edge.get("v", ""))
            if source not in self._nodes or target not in self._nodes:
                continue
            edge["u"] = source
            edge["v"] = target
            edge["length_m"] = max(0.1, float(edge.get("length_m", 0.1)))
            self._adjacency[source].append(edge)
            center = self._edge_midpoint(edge)
            for label in _tag_values(edge.get("name")) + _tag_values(edge.get("ref")):
                normalized = _normalize(label)
                if normalized:
                    road_labels.setdefault(normalized, label)
                    road_points[normalized].append(
                        (center[0], center[1], edge["length_m"])
                    )

            highway = _tag_values(edge.get("highway"))
            road_class = highway[0] if highway else "unclassified"
            if road_class not in _MAP_ROAD_CLASSES:
                continue
            map_key = tuple(sorted((source, target))) + (
                "|".join(_tag_values(edge.get("osmid"))),
            )
            if map_key in seen_map_edges:
                continue
            seen_map_edges.add(map_key)
            map_roads.append(
                {
                    "highway": road_class,
                    "name": _tag_values(edge.get("name"))[:1],
                    "coordinates": edge.get("coordinates", []),
                }
            )

        self._roads = {
            label: [
                (
                    road_labels[label],
                    (
                        sum(lat * length for lat, _, length in points)
                        / sum(length for _, _, length in points),
                        sum(lon * length for _, lon, length in points)
                        / sum(length for _, _, length in points),
                    ),
                )
            ]
            for label, points in road_points.items()
        }
        place_points: dict[str, list[tuple[str, tuple[float, float]]]] = defaultdict(list)
        for place in data.get("places", []):
            point = (float(place["lat"]), float(place["lon"]))
            for label in place.get("names", []):
                normalized = _normalize(str(label))
                if normalized:
                    place_points[normalized].append((str(label), point))
        self._places = dict(place_points)
        self._map_roads = map_roads
        self._loaded_path = self.map_path

    @staticmethod
    def _edge_midpoint(edge: dict[str, Any]) -> tuple[float, float]:
        coordinates = edge.get("coordinates") or []
        if coordinates:
            return tuple(map(float, coordinates[len(coordinates) // 2]))
        return (0.0, 0.0)

    def map_snapshot(self) -> dict[str, Any]:
        self._load()
        return {
            "attribution": "© OpenStreetMap contributors",
            "bbox": self._bounds,
            "roads": self._map_roads,
        }

    def search_locations(self, query: str, *, limit: int = 5) -> dict[str, Any]:
        self._load()
        if not query.strip():
            raise RoutePlanningError("Enter a road or place name to search the map.")
        if not 1 <= limit <= 10:
            raise RoutePlanningError("Map search limit must be from 1 to 10.")

        normalized = _normalize_location_query(query)
        if not normalized:
            raise RoutePlanningError("Enter a road or place name to search the map.")
        labels = list(dict.fromkeys([*self._places, *self._roads]))
        if normalized not in labels:
            address_road = self._address_road(normalized)
            if address_road is not None:
                road_name, house_number, coordinates = address_road
                return {
                    "query": query,
                    "matches": [
                        {
                            "name": (
                                f"{road_name} (przybliżony punkt dla adresu "
                                f"{house_number})"
                            ),
                            "kind": "road",
                            "coordinates": list(coordinates),
                        }
                    ],
                }
        ordered_labels = []
        if normalized in labels:
            ordered_labels.append(normalized)
        ordered_labels.extend(
            label
            for label in labels
            if label != normalized and normalized in label
        )
        ordered_labels.extend(
            label
            for label in difflib.get_close_matches(
                normalized, labels, n=limit, cutoff=0.72
            )
            if label not in ordered_labels
        )

        matches = []
        for label in ordered_labels:
            if label in self._places:
                display_name, coordinates = self._places[label][0]
                kind = "place"
            else:
                display_name, coordinates = self._roads[label][0]
                kind = "road"
            matches.append(
                {
                    "name": display_name,
                    "kind": kind,
                    "coordinates": list(coordinates),
                }
            )
            if len(matches) == limit:
                break
        return {"query": query, "matches": matches}

    def _resolve(self, query: str) -> tuple[str, tuple[float, float]]:
        coordinate_match = _COORDINATES.fullmatch(query)
        if coordinate_match:
            point = (
                float(coordinate_match.group(1)),
                float(coordinate_match.group(2)),
            )
            if not self._in_bounds(point):
                raise RoutePlanningError(
                    f"Coordinates {query!r} are outside the downloaded Warsaw map."
                )
            return query, point

        normalized = _normalize_location_query(query)
        if not normalized:
            raise RoutePlanningError("Enter a road/place name or 'latitude, longitude'.")
        candidates = self._places.get(normalized) or self._roads.get(normalized)
        if candidates:
            label, point = candidates[0]
            return label, point
        address_road = self._address_road(normalized)
        if address_road is not None:
            road_name, house_number, point = address_road
            return f"{road_name} (przybliżony adres {house_number})", point

        labels = list(self._places) + list(self._roads)
        close = difflib.get_close_matches(normalized, labels, n=5, cutoff=0.72)
        if close:
            suggestions = ", ".join(
                self._places.get(candidate, self._roads.get(candidate))[0][0]
                for candidate in close
            )
            raise RoutePlanningError(
                f"Location {query!r} was not an exact match. Try: {suggestions}."
            )
        raise RoutePlanningError(
            f"Location {query!r} is not in the offline map. "
            "Use an OSM place/road name or decimal coordinates."
        )

    def _address_road(
        self, normalized: str
    ) -> tuple[str, str, tuple[float, float]] | None:
        address = _HOUSE_NUMBER.fullmatch(normalized)
        if address is None:
            return None
        roads = self._roads.get(address.group("street"))
        if not roads:
            return None
        road_name, coordinates = roads[0]
        return road_name, address.group("number"), coordinates

    def _in_bounds(self, point: tuple[float, float]) -> bool:
        lat, lon = point
        return (
            self._bounds.get("south", -90) <= lat <= self._bounds.get("north", 90)
            and self._bounds.get("west", -180) <= lon <= self._bounds.get("east", 180)
        )

    def _snap(self, point: tuple[float, float]) -> tuple[str, float]:
        node_id, distance = min(
            (
                (node_id, _distance_m(point, coordinates))
                for node_id, coordinates in self._nodes.items()
            ),
            key=lambda item: item[1],
        )
        if distance > self.max_snap_distance_m:
            raise RoutePlanningError(
                f"Nearest driveable road is {distance:.0f} m away; "
                "the location cannot be snapped safely."
            )
        return node_id, distance

    @staticmethod
    def _matches_blocked_road(edge: dict[str, Any], blocked: set[str]) -> bool:
        labels = _tag_values(edge.get("name")) + _tag_values(edge.get("ref"))
        normalized_labels = [_normalize(label) for label in labels]
        for road in blocked:
            if any(
                road == label
                or set(road.split()).issubset(set(label.split()))
                for label in normalized_labels
            ):
                return True
        return False

    def _active_closures(self) -> list[dict[str, str]]:
        if not self.closures_path.is_file():
            return []
        try:
            records = json.loads(self.closures_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise RoutePlanningError(
                f"Could not read saved road closures: {error}"
            ) from error
        now = datetime.now(timezone.utc)
        return [
            record
            for record in records
            if datetime.fromisoformat(record["expires_at"]) > now
        ]

    def _write_closures(self, records: list[dict[str, str]]) -> None:
        self.closures_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.closures_path.parent,
                delete=False,
            ) as handle:
                temporary_path = handle.name
                json.dump(records, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, self.closures_path)
        finally:
            if temporary_path is not None and os.path.exists(temporary_path):
                os.unlink(temporary_path)

    def report_closure(
        self,
        road_name: str,
        reason: str,
        *,
        duration_minutes: int = 120,
    ) -> dict[str, str]:
        self._load()
        if not road_name.strip() or not reason.strip():
            raise RoutePlanningError("A road name and closure reason are required.")
        if not 1 <= duration_minutes <= 1_440:
            raise RoutePlanningError("Closure duration must be from 1 to 1440 minutes.")
        normalized = _normalize(road_name)
        match = next(
            (label for label in self._roads if label == normalized),
            None,
        )
        if match is None:
            raise RoutePlanningError(f"Road {road_name!r} is not in the Warsaw map.")
        canonical_name = self._roads[match][0][0]
        now = datetime.now(timezone.utc)
        record = {
            "road_name": canonical_name,
            "reason": reason.strip(),
            "reported_at": now.isoformat(),
            "expires_at": (now + timedelta(minutes=duration_minutes)).isoformat(),
            "source": "user-reported",
        }
        existing = [
            item
            for item in self._active_closures()
            if _normalize(item["road_name"]) != normalized
        ]
        existing.append(record)
        self._write_closures(existing)
        return record

    def clear_closure(self, road_name: str) -> int:
        self._load()
        normalized = _normalize(road_name)
        current = self._active_closures()
        remaining = [
            record
            for record in current
            if _normalize(record["road_name"]) != normalized
        ]
        self._write_closures(remaining)
        return len(current) - len(remaining)

    def list_closures(self) -> list[dict[str, str]]:
        self._load()
        return self._active_closures()

    def plan_route(
        self,
        origin: str,
        destination: str,
        *,
        avoid_roads: list[str] | None = None,
    ) -> dict[str, Any]:
        self._load()
        if not origin.strip() or not destination.strip():
            raise RoutePlanningError("Both origin and destination are required.")
        if len(avoid_roads or []) > 20:
            raise RoutePlanningError("At most 20 roads may be avoided per route.")

        origin_name, origin_point = self._resolve(origin)
        destination_name, destination_point = self._resolve(destination)
        start, start_snap = self._snap(origin_point)
        goal, goal_snap = self._snap(destination_point)
        if start == goal:
            raise RoutePlanningError("Origin and destination snap to the same road point.")

        closures = self._active_closures()
        blocked_labels = [
            name.strip()
            for name in (avoid_roads or [])
            if isinstance(name, str) and name.strip()
        ]
        blocked_labels.extend(item["road_name"] for item in closures)
        blocked_names = {_normalize(name) for name in blocked_labels}
        distances = {start: 0.0}
        durations = {start: 0.0}
        previous: dict[str, tuple[str, dict[str, Any]]] = {}
        queue = [(0.0, start)]

        while queue:
            distance, node = heapq.heappop(queue)
            if distance != distances.get(node):
                continue
            if node == goal:
                break
            for edge in self._adjacency.get(node, []):
                if self._matches_blocked_road(edge, blocked_names):
                    continue
                target = edge["v"]
                edge_distance = edge["length_m"]
                candidate = distance + edge_distance
                if candidate >= distances.get(target, math.inf):
                    continue
                distances[target] = candidate
                highway = _tag_values(edge.get("highway"))
                speed = _speed_kph(_tag_values(edge.get("maxspeed")), highway)
                durations[target] = durations[node] + edge_distance / (
                    speed * 1_000 / 3_600
                )
                previous[target] = (node, edge)
                heapq.heappush(queue, (candidate, target))

        if goal not in distances:
            avoided = ", ".join(sorted(blocked_names))
            detail = f" while avoiding {avoided}" if avoided else ""
            raise RoutePlanningError(f"No route found between the locations{detail}.")

        path_edges: list[dict[str, Any]] = []
        cursor = goal
        while cursor != start:
            parent, edge = previous[cursor]
            path_edges.append(edge)
            cursor = parent
        path_edges.reverse()
        route_coordinates: list[list[float]] = []
        steps: list[dict[str, Any]] = []
        for edge in path_edges:
            coordinates = edge.get("coordinates") or [
                self._nodes[edge["u"]],
                self._nodes[edge["v"]],
            ]
            coordinates = [[float(lat), float(lon)] for lat, lon in coordinates]
            if (
                coordinates
                and _distance_m(tuple(coordinates[0]), self._nodes[edge["u"]])
                > _distance_m(tuple(coordinates[-1]), self._nodes[edge["u"]])
            ):
                coordinates.reverse()
            for point in coordinates:
                if not route_coordinates or point != route_coordinates[-1]:
                    route_coordinates.append(point)
            name = _edge_label(edge)
            length = edge["length_m"]
            if steps and steps[-1]["road"] == name:
                steps[-1]["distance_m"] += length
            else:
                steps.append({"road": name, "distance_m": length})

        return {
            "origin": origin_name,
            "destination": destination_name,
            "distance_km": round(distances[goal] / 1_000, 2),
            "estimated_minutes": round(durations[goal] / 60),
            "estimate_note": "Estimated from OSM road-class speeds; not live traffic.",
            "avoided_roads": sorted(set(blocked_labels), key=str.casefold),
            "active_closures": closures,
            "snap_distance_m": {
                "origin": round(start_snap),
                "destination": round(goal_snap),
            },
            "steps": [
                {
                    "road": step["road"],
                    "distance_km": round(step["distance_m"] / 1_000, 2),
                }
                for step in steps
            ],
            "coordinates": route_coordinates,
            "attribution": "© OpenStreetMap contributors",
        }

    def map_features(self) -> dict[str, Any]:
        self._load()
        return {
            "bbox": self._bounds,
            "roads": self._map_roads,
            "attribution": "© OpenStreetMap contributors",
        }


def _speed_kph(maxspeed: list[str], highway: list[str]) -> float:
    for speed in maxspeed:
        match = re.search(r"\d+(?:\.\d+)?", speed)
        if match:
            value = float(match.group())
            return value * 1.60934 if "mph" in speed.lower() else value
    return float(_DEFAULT_SPEEDS_KPH.get(highway[0] if highway else "", 30))


def _edge_label(edge: dict[str, Any]) -> str:
    names = _tag_values(edge.get("name"))
    refs = _tag_values(edge.get("ref"))
    highway = _tag_values(edge.get("highway"))
    return names[0] if names else (refs[0] if refs else (highway[0] if highway else "road"))
