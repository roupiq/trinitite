"""Build compact, local WebP map tiles from an OSM XML extract."""

from __future__ import annotations

import argparse
import gzip
from io import BytesIO
import json
import math
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXTRACT = ROOT / "data" / "osm" / "warsaw.osm.gz"
DEFAULT_OUTPUT = ROOT / "data" / "osm" / "warsaw.mbtiles"
TILE_SIZE = 256
ROAD_LABEL_REPEAT_DISTANCE = 220
MAX_MERCATOR_LAT = 85.05112878
BACKGROUND = (244, 242, 237)
Point = tuple[float, float]
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
ROAD_ORDER = {
    "motorway": 0,
    "trunk": 1,
    "primary": 2,
    "secondary": 3,
    "tertiary": 4,
    "unclassified": 5,
    "residential": 6,
    "living_street": 7,
    "service": 8,
}
ROAD_ZOOM = {
    "motorway": 8,
    "trunk": 8,
    "primary": 9,
    "secondary": 10,
    "tertiary": 11,
    "unclassified": 12,
    "residential": 12,
    "living_street": 13,
    "service": 14,
}
ROAD_COLORS = {
    "motorway": ((211, 131, 111), (246, 180, 155)),
    "trunk": ((202, 174, 132), (248, 218, 164)),
    "primary": ((205, 184, 155), (255, 227, 184)),
    "secondary": ((208, 204, 190), (255, 247, 221)),
    "tertiary": ((213, 211, 202), (255, 255, 255)),
    "unclassified": ((216, 214, 205), (255, 255, 255)),
    "residential": ((218, 216, 207), (255, 255, 255)),
    "living_street": ((214, 212, 202), (255, 255, 255)),
    "service": ((221, 219, 211), (250, 249, 246)),
}
POLYGON_COLORS = {
    "water": (174, 211, 224),
    "green": (222, 235, 213),
    "landuse": (235, 231, 220),
    "building": (218, 213, 204),
}


def _element_tags(element: ElementTree.Element) -> dict[str, str]:
    return {
        child.attrib["k"]: child.attrib["v"]
        for child in element
        if child.tag == "tag" and "k" in child.attrib and "v" in child.attrib
    }


def _bounds_from_coordinates(coordinates: list[list[float]]) -> tuple[float, ...]:
    latitudes = [point[0] for point in coordinates]
    longitudes = [point[1] for point in coordinates]
    return min(longitudes), min(latitudes), max(longitudes), max(latitudes)


def _area_kind(tags: dict[str, str]) -> str | None:
    if tags.get("building") not in {None, "no"}:
        return "building"
    if tags.get("natural") in {"water", "wetland", "bay", "glacier"} or tags.get(
        "water"
    ):
        return "water"
    if tags.get("natural") in {"wood", "scrub", "grassland", "heath"}:
        return "green"
    if tags.get("leisure") in {
        "park",
        "garden",
        "nature_reserve",
        "golf_course",
        "pitch",
        "playground",
        "common",
    }:
        return "green"
    if tags.get("landuse") in {
        "forest",
        "grass",
        "meadow",
        "orchard",
        "recreation_ground",
        "village_green",
        "allotments",
        "cemetery",
    }:
        return "green"
    if tags.get("landuse") or tags.get("amenity") in {
        "school",
        "hospital",
        "university",
        "college",
    }:
        return "landuse"
    return None


def _way_kind(tags: dict[str, str], closed: bool) -> str | None:
    if closed:
        area_kind = _area_kind(tags)
        if area_kind:
            return area_kind
    if tags.get("highway") and tags.get("area") != "yes":
        return "road"
    if tags.get("railway") in {"rail", "light_rail", "tram", "subway", "narrow_gauge"}:
        return "railway"
    if tags.get("waterway") in {"river", "canal", "stream", "drain", "ditch"}:
        return "waterway"
    if tags.get("boundary") in {"administrative", "national_park", "protected_area"}:
        return "boundary"
    return None


def _way_min_zoom(kind: str, tags: dict[str, str]) -> int:
    if kind == "road":
        highway = tags.get("highway", "")
        base = highway.removesuffix("_link")
        return ROAD_ZOOM.get(base, 14 if highway in {"track", "path", "footway", "cycleway"} else 13)
    if kind == "building":
        return 15
    if kind == "green":
        return 10
    if kind == "landuse":
        return 11
    if kind == "water":
        return 9
    return 10


def _point_kind(tags: dict[str, str]) -> str | None:
    if tags.get("place") in {
        "city",
        "town",
        "village",
        "suburb",
        "quarter",
        "neighbourhood",
        "hamlet",
    }:
        return "place"
    if any(
        key in tags
        for key in ("amenity", "tourism", "shop", "public_transport", "railway")
    ):
        return "poi"
    return None


def _point_min_zoom(kind: str, tags: dict[str, str]) -> int:
    if kind == "place":
        return {
            "city": 8,
            "town": 9,
            "village": 10,
            "hamlet": 11,
            "suburb": 12,
            "quarter": 13,
            "neighbourhood": 14,
        }.get(tags.get("place", ""), 12)
    return 16


def _insert_feature(
    connection: sqlite3.Connection,
    *,
    kind: str,
    tags: dict[str, str],
    geometry_type: str,
    geometry: Any,
    min_zoom: int,
    bbox: tuple[float, float, float, float] | None = None,
) -> bool:
    coordinates = (
        [geometry]
        if geometry_type == "point"
        else [
            point
            for path in geometry
            for point in (
                path["coordinates"] if isinstance(path, dict) else path
            )
        ]
    )
    if not coordinates:
        return False
    west, south, east, north = _bounds_from_coordinates(coordinates)
    if bbox and (
        east < bbox[0] or west > bbox[2] or north < bbox[1] or south > bbox[3]
    ):
        return False
    cursor = connection.execute(
        "INSERT INTO features(kind, tags, geometry_type, geometry, min_zoom) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            kind,
            json.dumps(tags, ensure_ascii=False, separators=(",", ":")),
            geometry_type,
            json.dumps(geometry, ensure_ascii=False, separators=(",", ":")),
            min_zoom,
        ),
    )
    connection.execute(
        "INSERT INTO feature_index VALUES (?, ?, ?, ?, ?)",
        (cursor.lastrowid, west, south, east, north),
    )
    return True


def _index_source(
    extract: Path,
    connection: sqlite3.Connection,
    bbox: tuple[float, float, float, float] | None = None,
) -> tuple[dict[str, float], int]:
    connection.executescript(
        """
        CREATE TABLE nodes(id INTEGER PRIMARY KEY, lat REAL NOT NULL, lon REAL NOT NULL);
        CREATE TABLE features(
            id INTEGER PRIMARY KEY,
            kind TEXT NOT NULL,
            tags TEXT NOT NULL,
            geometry_type TEXT NOT NULL,
            geometry TEXT NOT NULL,
            min_zoom INTEGER NOT NULL
        );
        CREATE VIRTUAL TABLE feature_index USING rtree(id, min_lon, min_lat, max_lon, max_lat);
        CREATE TABLE relations(id INTEGER PRIMARY KEY, tags TEXT NOT NULL);
        CREATE TABLE member_way_nodes(
            way_id INTEGER PRIMARY KEY,
            references_json TEXT NOT NULL
        );
        CREATE TABLE relation_members(
            relation_id INTEGER NOT NULL,
            seq INTEGER NOT NULL,
            role TEXT NOT NULL,
            way_id INTEGER NOT NULL
        );
        """
    )
    opener = gzip.open if extract.suffix == ".gz" else open
    bounds: dict[str, float] = {}
    node_batch: list[tuple[int, float, float]] = []
    feature_count = 0
    with opener(extract, "rb") as source:
        root = None
        for event, element in ElementTree.iterparse(source, events=("start", "end")):
            if event == "start":
                if root is None:
                    root = element
                continue
            if element.tag == "bounds":
                bounds = {
                    "west": float(element.attrib["minlon"]),
                    "south": float(element.attrib["minlat"]),
                    "east": float(element.attrib["maxlon"]),
                    "north": float(element.attrib["maxlat"]),
                }
            elif element.tag == "node":
                node_id = int(element.attrib["id"])
                lat = float(element.attrib["lat"])
                lon = float(element.attrib["lon"])
                node_batch.append((node_id, lat, lon))
                tags = _element_tags(element)
                point_kind = _point_kind(tags)
                if point_kind and (tags.get("name") or tags.get("name:pl")):
                    inserted = _insert_feature(
                        connection,
                        kind=point_kind,
                        tags=tags,
                        geometry_type="point",
                        geometry=[lat, lon],
                        min_zoom=_point_min_zoom(point_kind, tags),
                        bbox=bbox,
                    )
                    feature_count += int(inserted)
                if len(node_batch) >= 20_000:
                    connection.executemany(
                        "INSERT INTO nodes VALUES (?, ?, ?)", node_batch
                    )
                    node_batch.clear()
            elif element.tag == "relation":
                tags = _element_tags(element)
                relation_type = tags.get("type")
                if relation_type in {"multipolygon", "boundary"} and (
                    _area_kind(tags)
                    or tags.get("boundary")
                    in {"administrative", "national_park", "protected_area"}
                ):
                    relation_id = int(element.attrib["id"])
                    connection.execute(
                        "INSERT INTO relations VALUES (?, ?)",
                        (relation_id, json.dumps(tags, ensure_ascii=False)),
                    )
                    members = [
                        (relation_id, index, child.attrib.get("role", "outer"), int(child.attrib["ref"]))
                        for index, child in enumerate(element)
                        if child.tag == "member"
                        and child.attrib.get("type") == "way"
                        and child.attrib.get("ref", "").isdigit()
                    ]
                    connection.executemany(
                        "INSERT INTO relation_members VALUES (?, ?, ?, ?)", members
                    )
            if element.tag in {"node", "way", "relation", "bounds"}:
                element.clear()
                if root is not None:
                    root.clear()
    if node_batch:
        connection.executemany("INSERT INTO nodes VALUES (?, ?, ?)", node_batch)
    if not bounds:
        row = connection.execute(
            "SELECT MIN(lat), MIN(lon), MAX(lat), MAX(lon) FROM nodes"
        ).fetchone()
        if row[0] is None:
            raise RuntimeError("The OSM extract contains no nodes or bounds.")
        bounds = {"south": row[0], "west": row[1], "north": row[2], "east": row[3]}
    connection.commit()
    return bounds, feature_count


def _coordinates_for_refs(
    connection: sqlite3.Connection, references: list[int]
) -> list[list[float]]:
    coordinates: dict[int, list[float]] = {}
    for offset in range(0, len(references), 500):
        batch = references[offset : offset + 500]
        placeholders = ",".join("?" for _ in batch)
        for node_id, lat, lon in connection.execute(
            f"SELECT id, lat, lon FROM nodes WHERE id IN ({placeholders})", batch
        ):
            coordinates[node_id] = [lat, lon]
    return [coordinates[ref] for ref in references if ref in coordinates]


def _index_ways(
    extract: Path,
    connection: sqlite3.Connection,
    bbox: tuple[float, float, float, float] | None = None,
) -> tuple[int, int]:
    connection.execute("CREATE INDEX relation_members_by_way ON relation_members(way_id)")
    member_ways = {
        row[0] for row in connection.execute("SELECT DISTINCT way_id FROM relation_members")
    }
    member_batch: list[tuple[int, str]] = []
    feature_count = 0
    way_count = 0
    opener = gzip.open if extract.suffix == ".gz" else open
    with opener(extract, "rb") as source:
        root = None
        for event, element in ElementTree.iterparse(source, events=("start", "end")):
            if event == "start":
                if root is None:
                    root = element
                continue
            if element.tag != "way":
                continue
            way_id = int(element.attrib["id"])
            references = [
                int(child.attrib["ref"])
                for child in element
                if child.tag == "nd" and child.attrib.get("ref", "").isdigit()
            ]
            if len(references) >= 2:
                tags = _element_tags(element)
                closed = references[0] == references[-1]
                kind = _way_kind(tags, closed)
                if way_id in member_ways:
                    member_batch.append(
                        (way_id, json.dumps(references, separators=(",", ":")))
                    )
                    if len(member_batch) >= 10_000:
                        connection.executemany(
                            "INSERT OR REPLACE INTO member_way_nodes VALUES (?, ?)",
                            member_batch,
                        )
                        member_batch.clear()
                if kind:
                    coordinates = _coordinates_for_refs(connection, references)
                    if len(coordinates) >= 2:
                        if kind in {"water", "green", "landuse", "building"} and closed:
                            geometry = [{"role": "outer", "coordinates": coordinates}]
                            geometry_type = "polygon"
                        else:
                            geometry = [coordinates]
                            geometry_type = "line"
                        inserted = _insert_feature(
                            connection,
                            kind=kind,
                            tags=tags,
                            geometry_type=geometry_type,
                            geometry=geometry,
                            min_zoom=_way_min_zoom(kind, tags),
                            bbox=bbox,
                        )
                        feature_count += int(inserted)
                        way_count += int(inserted)
            element.clear()
            if root is not None:
                root.clear()
    if member_batch:
        connection.executemany(
            "INSERT OR REPLACE INTO member_way_nodes VALUES (?, ?)", member_batch
        )
    connection.commit()
    return way_count, feature_count


def _join_member_rings(segments: list[list[int]]) -> list[list[int]]:
    remaining = [segment[:] for segment in segments if len(segment) >= 2]
    rings: list[list[int]] = []
    while remaining:
        ring = remaining.pop()
        changed = True
        while ring[0] != ring[-1] and changed:
            changed = False
            for index, segment in enumerate(remaining):
                if ring[-1] == segment[0]:
                    ring.extend(segment[1:])
                elif ring[-1] == segment[-1]:
                    ring.extend(reversed(segment[:-1]))
                elif ring[0] == segment[-1]:
                    ring = segment[:-1] + ring
                elif ring[0] == segment[0]:
                    ring = list(reversed(segment[1:])) + ring
                else:
                    continue
                remaining.pop(index)
                changed = True
                break
        if ring[0] == ring[-1]:
            rings.append(ring)
    return rings


def _index_relations(
    connection: sqlite3.Connection,
    bbox: tuple[float, float, float, float] | None = None,
) -> int:
    relation_count = 0
    for relation_id, encoded_tags in connection.execute(
        "SELECT id, tags FROM relations"
    ):
        tags = json.loads(encoded_tags)
        kind = _area_kind(tags)
        boundary = tags.get("boundary") in {
            "administrative",
            "national_park",
            "protected_area",
        }
        if not kind and boundary:
            kind = "boundary"
        if not kind:
            continue
        member_segments: dict[str, list[list[int]]] = {"outer": [], "inner": []}
        for role, way_id in connection.execute(
            "SELECT role, way_id FROM relation_members "
            "WHERE relation_id = ? ORDER BY seq",
            (relation_id,),
        ):
            row = connection.execute(
                "SELECT references_json FROM member_way_nodes WHERE way_id = ?",
                (way_id,),
            ).fetchone()
            if row:
                member_segments.setdefault(role or "outer", []).append(json.loads(row[0]))
        outer_rings = _join_member_rings(member_segments.get("outer", []))
        if not outer_rings:
            continue
        inner_rings = _join_member_rings(member_segments.get("inner", []))
        geometry: list[dict[str, Any]] = []
        for role, rings in (("outer", outer_rings), ("inner", inner_rings)):
            for ring in rings:
                coordinates = _coordinates_for_refs(connection, ring)
                if len(coordinates) >= 4:
                    geometry.append({"role": role, "coordinates": coordinates})
        if not geometry:
            continue
        geometry_type = "line" if boundary else "polygon"
        if geometry_type == "line":
            geometry = [
                ring["coordinates"]
                for ring in geometry
                if ring["role"] == "outer"
            ]
        inserted = _insert_feature(
            connection,
            kind=kind,
            tags=tags,
            geometry_type=geometry_type,
            geometry=geometry,
            min_zoom=_way_min_zoom(kind, tags),
            bbox=bbox,
        )
        relation_count += int(inserted)
    connection.commit()
    return relation_count


def _tile_xy(lon: float, lat: float, zoom: int) -> tuple[float, float]:
    lat = math.radians(max(-MAX_MERCATOR_LAT, min(MAX_MERCATOR_LAT, lat)))
    scale = TILE_SIZE * (2**zoom)
    x = (lon + 180.0) / 360.0 * scale
    y = (1.0 - math.asinh(math.tan(lat)) / math.pi) / 2.0 * scale
    return x, y


def _tile_bounds(x: int, y: int, zoom: int) -> tuple[float, float, float, float]:
    scale = 2**zoom
    west = x / scale * 360.0 - 180.0
    east = (x + 1) / scale * 360.0 - 180.0

    def latitude(tile_y: int) -> float:
        value = math.pi * (1 - 2 * tile_y / scale)
        return math.degrees(math.atan(math.sinh(value)))

    return west, latitude(y + 1), east, latitude(y)


def _label_text(tags: dict[str, str]) -> str:
    return (tags.get("name:pl") or tags.get("name") or tags.get("ref") or "").strip()


def _road_style(tags: dict[str, str], zoom: int) -> tuple[tuple[int, int, int], tuple[int, int, int], float]:
    highway = tags.get("highway", "residential")
    base = highway.removesuffix("_link")
    casing, fill = ROAD_COLORS.get(base, ROAD_COLORS["service"])
    factor = min(1.45, max(0.55, 2 ** ((zoom - 15) / 3)))
    width = {
        "motorway": 4.0,
        "trunk": 3.5,
        "primary": 3.0,
        "secondary": 2.5,
        "tertiary": 2.0,
        "unclassified": 1.7,
        "residential": 1.55,
        "living_street": 1.55,
        "service": 1.25,
    }.get(base, 1.1) * factor
    return casing, fill, max(0.75, width)


def _polyline_length(points: list[Point]) -> float:
    return sum(
        math.hypot(end[0] - start[0], end[1] - start[1])
        for start, end in zip(points, points[1:])
    )


def _point_and_angle_at_distance(
    points: list[Point], distance: float
) -> tuple[Point, float]:
    remaining = distance
    last_angle = 0.0
    for start, end in zip(points, points[1:]):
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        segment_length = math.hypot(dx, dy)
        if segment_length == 0:
            continue
        last_angle = math.atan2(dy, dx)
        if remaining <= segment_length:
            fraction = remaining / segment_length
            return (start[0] + dx * fraction, start[1] + dy * fraction), last_angle
        remaining -= segment_length
    return points[-1], last_angle


def _path_label_layout(
    name: str,
    points: list[Point],
    font: ImageFont.FreeTypeFont,
    draw: ImageDraw.ImageDraw,
) -> tuple[Point, tuple[float, float, float, float], float, int, int] | None:
    path = points[:]
    if len(path) < 2:
        return None
    if path[-1][0] < path[0][0] or (
        path[-1][0] == path[0][0] and path[-1][1] < path[0][1]
    ):
        path.reverse()

    text_width = draw.textlength(name, font=font)
    path_length = _polyline_length(path)
    if text_width > 160 or text_width + 8 > path_length:
        return None

    center, angle = _point_and_angle_at_distance(path, path_length / 2)
    angle_degrees = math.degrees(angle)
    if angle_degrees > 90:
        angle_degrees -= 180
    elif angle_degrees < -90:
        angle_degrees += 180

    text_box = draw.textbbox((0, 0), name, font=font, anchor="mm", stroke_width=2)
    width = math.ceil(max(text_width, text_box[2] - text_box[0])) + 8
    height = text_box[3] - text_box[1] + 8
    radians = math.radians(angle_degrees)
    rotated_width = math.ceil(
        width * abs(math.cos(radians)) + height * abs(math.sin(radians))
    )
    rotated_height = math.ceil(
        width * abs(math.sin(radians)) + height * abs(math.cos(radians))
    )
    bounds = (
        center[0] - rotated_width / 2,
        center[1] - rotated_height / 2,
        center[0] + rotated_width / 2,
        center[1] + rotated_height / 2,
    )
    return center, bounds, angle_degrees, width, height


def _draw_path_label(
    image: Image.Image,
    name: str,
    layout: tuple[Point, tuple[float, float, float, float], float, int, int],
    font: ImageFont.FreeTypeFont,
    color: tuple[int, int, int],
) -> None:
    center, _, angle, width, height = layout
    label = Image.new("RGBA", (width, height))
    ImageDraw.Draw(label).text(
        (width / 2, height / 2),
        name,
        font=font,
        fill=color,
        anchor="mm",
        stroke_width=2,
        stroke_fill=BACKGROUND,
    )
    rotated = label.rotate(
        -angle,
        resample=Image.Resampling.BICUBIC,
        expand=True,
    )
    image.paste(
        rotated,
        (round(center[0] - rotated.width / 2), round(center[1] - rotated.height / 2)),
        rotated,
    )


def _draw_tile(
    rows: list[tuple[str, str, str, str]],
    zoom: int,
    tile_x: int,
    tile_y: int,
    font: ImageFont.FreeTypeFont,
    label_context: dict[str, list[tuple[float, float, float]]] | None = None,
) -> Image.Image:
    image = Image.new("RGB", (TILE_SIZE, TILE_SIZE), BACKGROUND)
    draw = ImageDraw.Draw(image)
    polygon_rows: list[tuple[str, dict[str, str], Any]] = []
    line_rows: list[tuple[str, dict[str, str], Any]] = []
    point_rows: list[tuple[dict[str, str], list[float]]] = []
    labels: list[
        tuple[int, str, Point, tuple[int, int, int], list[Point] | None, int]
    ] = []
    for kind, encoded_tags, geometry_type, encoded_geometry in rows:
        tags = json.loads(encoded_tags)
        geometry = json.loads(encoded_geometry)
        if geometry_type == "point":
            point_rows.append((tags, geometry))
        elif geometry_type == "polygon":
            polygon_rows.append((kind, tags, geometry))
        else:
            line_rows.append((kind, tags, geometry))

    def local_points(coordinates: list[list[float]]) -> list[tuple[float, float]]:
        return [
            (x - tile_x * TILE_SIZE, y - tile_y * TILE_SIZE)
            for x, y in (_tile_xy(lon, lat, zoom) for lat, lon in coordinates)
        ]

    layer_order = {"water": 0, "green": 1, "landuse": 2, "building": 3}
    for kind, tags, rings in sorted(
        polygon_rows, key=lambda row: layer_order.get(row[0], 4)
    ):
        fill = POLYGON_COLORS.get(kind, POLYGON_COLORS["landuse"])
        for ring in rings:
            points = local_points(ring["coordinates"])
            if len(points) < 3:
                continue
            if ring["role"] == "inner":
                draw.polygon(points, fill=BACKGROUND)
            else:
                draw.polygon(points, fill=fill)
                if kind in {"water", "green"}:
                    draw.line(points, fill=fill, width=1)
        name = _label_text(tags)
        if name and zoom >= 12 and kind in {"water", "green"}:
            coordinates = rings[0]["coordinates"]
            midpoint = coordinates[len(coordinates) // 2]
            mx, my = _tile_xy(midpoint[1], midpoint[0], zoom)
            labels.append(
                (
                    2,
                    name,
                    (mx - tile_x * TILE_SIZE, my - tile_y * TILE_SIZE),
                    (83, 112, 91),
                    None,
                    12,
                )
            )

    def line_order(row: tuple[str, dict[str, str], Any]) -> tuple[int, int]:
        kind, tags, _ = row
        return (
            0 if kind == "waterway" else 1 if kind == "railway" else 2 if kind == "boundary" else 3,
            ROAD_ORDER.get(tags.get("highway", "").removesuffix("_link"), 9),
        )

    for kind, tags, paths in sorted(line_rows, key=line_order):
        highway = tags.get("highway", "")
        label_paths: list[list[Point]] = []
        for path in paths:
            points = local_points(path)
            if len(points) < 2:
                continue
            label_paths.append(points)
            if kind == "road":
                casing, fill, width = _road_style(tags, zoom)
                draw.line(points, fill=casing, width=max(1, round(width + 2)), joint="curve")
                draw.line(points, fill=fill, width=max(1, round(width)), joint="curve")
            elif kind == "waterway":
                draw.line(points, fill=(150, 195, 211), width=2 if zoom >= 13 else 1)
            elif kind == "railway":
                draw.line(points, fill=(153, 143, 132), width=2)
                draw.line(points, fill=BACKGROUND, width=1)
            elif kind == "boundary":
                draw.line(points, fill=(180, 151, 129), width=1)
        name = _label_text(tags)
        if not name or not label_paths:
            continue
        if kind == "road":
            road_type = tags.get("highway", "").removesuffix("_link")
            min_label_zoom = ROAD_ZOOM.get(road_type, 13) + 1
            if road_type in {
                "residential",
                "unclassified",
                "living_street",
                "service",
            }:
                min_label_zoom += 1
            priority = ROAD_ORDER.get(
                road_type, 9
            )
            color = (90, 91, 87)
        elif kind == "waterway":
            min_label_zoom, priority, color = 14, 2, (89, 133, 149)
        elif kind == "railway":
            min_label_zoom, priority, color = 15, 3, (107, 101, 95)
        else:
            min_label_zoom, priority, color = 13, 1, (113, 100, 91)
        if zoom < min_label_zoom:
            continue
        label_path = max(label_paths, key=_polyline_length)
        point, _ = _point_and_angle_at_distance(
            label_path, _polyline_length(label_path) / 2
        )
        labels.append(
            (priority, name, point, color, label_path, min_label_zoom)
        )

    for tags, coordinate in point_rows:
        px, py = _tile_xy(coordinate[1], coordinate[0], zoom)
        point = (px - tile_x * TILE_SIZE, py - tile_y * TILE_SIZE)
        if not (-8 <= point[0] <= TILE_SIZE + 8 and -8 <= point[1] <= TILE_SIZE + 8):
            continue
        place = tags.get("place")
        if place:
            color = (120, 94, 65)
            priority = 0 if place in {"city", "town"} else 1
        else:
            color = (161, 99, 73)
            priority = 4
        name = _label_text(tags)
        if name:
            label_min_zoom = _point_min_zoom("place", tags) if place else 16
            labels.append(
                (priority, name, point, color, None, label_min_zoom)
            )

    occupied: list[tuple[float, float, float, float]] = []
    placed_names: dict[str, list[tuple[float, float, float]]] = {}
    for priority, name, point, color, path, min_label_zoom in sorted(
        labels, key=lambda label: label[0]
    ):
        if not (0 <= point[0] < TILE_SIZE and 0 <= point[1] < TILE_SIZE):
            continue
        if zoom < min_label_zoom:
            continue
        path_layout = (
            _path_label_layout(name, path, font, draw)
            if path is not None
            else None
        )
        if path is not None and path_layout is None:
            continue
        if path_layout is None:
            left, top, right, bottom = draw.textbbox(
                (point[0], point[1]), name, font=font, anchor="mm"
            )
        else:
            point, (left, top, right, bottom), _, _, _ = path_layout
        if (
            right - left > 160
            or left < 0
            or top < 0
            or right >= TILE_SIZE
            or bottom >= TILE_SIZE
        ):
            continue
        normalized_name = name.casefold()
        repeat_distance = max(ROAD_LABEL_REPEAT_DISTANCE, right - left + 24)
        if any(
            (point[0] - x) ** 2 + (point[1] - y) ** 2 < max(
                repeat_distance, other_distance
            ) ** 2
            for x, y, other_distance in placed_names.get(normalized_name, [])
        ):
            continue
        world_point = (
            tile_x * TILE_SIZE + point[0],
            tile_y * TILE_SIZE + point[1],
        )
        if path is not None and label_context and any(
            (world_point[0] - x) ** 2 + (world_point[1] - y) ** 2
            < max(repeat_distance, other_distance) ** 2
            for x, y, other_distance in label_context.get(normalized_name, [])
        ):
            continue
        candidate = (left - 2, top - 2, right + 2, bottom + 2)
        if any(
            candidate[0] < other[2]
            and candidate[2] > other[0]
            and candidate[1] < other[3]
            and candidate[3] > other[1]
            for other in occupied
        ):
            continue
        if path_layout is not None:
            _draw_path_label(image, name, path_layout, font, color)
        else:
            draw.text(
                point,
                name,
                font=font,
                fill=color,
                anchor="mm",
                stroke_width=2,
                stroke_fill=BACKGROUND,
            )
        occupied.append(candidate)
        placed_names.setdefault(normalized_name, []).append(
            (point[0], point[1], repeat_distance)
        )
        if path is not None and label_context is not None:
            label_context.setdefault(normalized_name, []).append(
                (*world_point, repeat_distance)
            )
        if len(occupied) >= 90:
            break
    return image


def _build_tile_database(
    connection: sqlite3.Connection,
    feature_connection: sqlite3.Connection,
    bounds: dict[str, float],
    min_zoom: int,
    max_zoom: int,
) -> int:
    connection.executescript(
        """
        CREATE TABLE metadata(name TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE tiles(
            zoom_level INTEGER NOT NULL,
            tile_column INTEGER NOT NULL,
            tile_row INTEGER NOT NULL,
            tile_data BLOB NOT NULL,
            PRIMARY KEY(zoom_level, tile_column, tile_row)
        );
        """
    )
    metadata = {
        "name": "Warsaw offline OSM",
        "type": "baselayer",
        "version": "1",
        "description": "Locally rendered OpenStreetMap raster tiles",
        "format": "webp",
        "bounds": ",".join(
            str(bounds[key]) for key in ("west", "south", "east", "north")
        ),
        "minzoom": str(min_zoom),
        "maxzoom": str(max_zoom),
        "attribution": "© OpenStreetMap contributors · ODbL 1.0",
    }
    connection.executemany(
        "INSERT INTO metadata VALUES (?, ?)", metadata.items()
    )
    font = (
        ImageFont.truetype(FONT_PATH, 11)
        if Path(FONT_PATH).is_file()
        else ImageFont.load_default(size=11)
    )
    tile_count = 0
    for zoom in range(min_zoom, max_zoom + 1):
        scale = 2**zoom
        west_x = max(0, int((bounds["west"] + 180) / 360 * scale))
        east_x = min(scale - 1, int((bounds["east"] + 180) / 360 * scale))
        north_y = max(0, int(_tile_xy(0, bounds["north"], zoom)[1] / TILE_SIZE))
        south_y = min(scale - 1, int(_tile_xy(0, bounds["south"], zoom)[1] / TILE_SIZE))
        print(
            f"Rendering z{zoom}: {((east_x - west_x + 1) * (south_y - north_y + 1)):,} tiles…",
            flush=True,
        )
        label_context: dict[str, list[tuple[float, float, float]]] = {}
        for tile_y in range(north_y, south_y + 1):
            _, south, _, north = _tile_bounds(west_x, tile_y, zoom)
            if tile_y > north_y:
                context_start_y = (
                    tile_y * TILE_SIZE - ROAD_LABEL_REPEAT_DISTANCE
                )
                label_context = {
                    name: [
                        position
                        for position in positions
                        if position[1] >= context_start_y
                    ]
                    for name, positions in label_context.items()
                }
            for tile_x in range(west_x, east_x + 1):
                west, _, east, _ = _tile_bounds(tile_x, tile_y, zoom)
                rows = list(
                    feature_connection.execute(
                        """
                        SELECT f.kind, f.tags, f.geometry_type, f.geometry
                        FROM feature_index AS r
                        JOIN features AS f ON f.id = r.id
                        WHERE r.min_lon <= ? AND r.max_lon >= ?
                          AND r.min_lat <= ? AND r.max_lat >= ?
                          AND f.min_zoom <= ?
                        """,
                        (east, west, north, south, zoom),
                    )
                )
                image = _draw_tile(
                    rows, zoom, tile_x, tile_y, font, label_context
                )
                encoded = BytesIO()
                image.save(encoded, format="WEBP", quality=50, method=0)
                tms_y = scale - 1 - tile_y
                connection.execute(
                    "INSERT INTO tiles VALUES (?, ?, ?, ?)",
                    (zoom, tile_x, tms_y, encoded.getvalue()),
                )
                tile_count += 1
                if tile_count % 5_000 == 0:
                    connection.commit()
                    print(f"  Rendered {tile_count:,} tiles…", flush=True)
    connection.commit()
    return tile_count


def build_tiles(
    extract: Path = DEFAULT_EXTRACT,
    output: Path = DEFAULT_OUTPUT,
    *,
    min_zoom: int = 8,
    max_zoom: int = 16,
    bbox: tuple[float, float, float, float] | None = None,
) -> dict[str, int]:
    """Create an MBTiles database without network access."""
    extract = extract.resolve()
    output = output.resolve()
    if not extract.is_file():
        raise FileNotFoundError(f"OSM extract does not exist: {extract}")
    if not 0 <= min_zoom <= max_zoom <= 19:
        raise ValueError("Zoom levels must satisfy 0 <= min_zoom <= max_zoom <= 19.")
    if bbox is not None:
        _validate_bbox(bbox)
    output.parent.mkdir(parents=True, exist_ok=True)
    work_path: str | None = None
    tile_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            suffix=".sqlite", dir=output.parent, delete=False
        ) as work_file:
            work_path = work_file.name
        with tempfile.NamedTemporaryFile(
            suffix=".mbtiles", dir=output.parent, delete=False
        ) as tile_file:
            tile_path = tile_file.name
        connection = sqlite3.connect(work_path)
        try:
            connection.execute("PRAGMA journal_mode=OFF")
            connection.execute("PRAGMA synchronous=OFF")
            connection.execute("PRAGMA temp_store=FILE")
            connection.execute("PRAGMA cache_size=-65536")
            print("Indexing OSM nodes and named points in SQLite…", flush=True)
            bounds, point_count = _index_source(extract, connection, bbox)
            tile_bounds = bounds.copy()
            if bbox is not None:
                tile_bounds = {
                    "west": max(bounds["west"], bbox[0]),
                    "south": max(bounds["south"], bbox[1]),
                    "east": min(bounds["east"], bbox[2]),
                    "north": min(bounds["north"], bbox[3]),
                }
                if (
                    tile_bounds["west"] >= tile_bounds["east"]
                    or tile_bounds["south"] >= tile_bounds["north"]
                ):
                    raise ValueError("The bbox does not intersect the OSM extract.")
            print("Indexing roads, buildings, landuse and water…", flush=True)
            way_count, way_features = _index_ways(extract, connection, bbox)
            relation_count = _index_relations(connection, bbox)
            feature_count = point_count + way_features + relation_count
            if not feature_count:
                raise RuntimeError("No map features were found in the OSM extract.")
            tile_connection = sqlite3.connect(tile_path)
            try:
                tile_connection.execute("PRAGMA journal_mode=OFF")
                tile_connection.execute("PRAGMA synchronous=OFF")
                tile_connection.execute("PRAGMA cache_size=-65536")
                tile_count = _build_tile_database(
                    tile_connection,
                    connection,
                    tile_bounds,
                    min_zoom,
                    max_zoom,
                )
            finally:
                tile_connection.close()
        finally:
            connection.close()
        os.replace(tile_path, output)
        tile_path = None
        return {
            "features": feature_count,
            "ways": way_count,
            "relations": relation_count,
            "tiles": tile_count,
        }
    finally:
        for temporary_path in (work_path, tile_path):
            if temporary_path and os.path.exists(temporary_path):
                os.unlink(temporary_path)


def _validate_bbox(bbox: tuple[float, float, float, float]) -> None:
    if (
        len(bbox) != 4
        or not all(math.isfinite(value) for value in bbox)
        or not -180 <= bbox[0] < bbox[2] <= 180
        or not -90 <= bbox[1] < bbox[3] <= 90
    ):
        raise ValueError(
            "The bbox must be west,south,east,north with valid geographic coordinates."
        )


def crop_tiles(
    source: Path,
    output: Path,
    bbox: tuple[float, float, float, float],
    *,
    min_zoom: int = 0,
    max_zoom: int = 19,
) -> int:
    """Copy an existing MBTiles database into a smaller geographic subset."""
    source = source.resolve()
    output = output.resolve()
    _validate_bbox(bbox)
    if not 0 <= min_zoom <= max_zoom <= 19:
        raise ValueError("Zoom levels must satisfy 0 <= min_zoom <= max_zoom <= 19.")
    if not source.is_file():
        raise FileNotFoundError(f"MBTiles database does not exist: {source}")
    if source == output:
        raise ValueError("The output must not overwrite the source MBTiles database.")
    output.parent.mkdir(parents=True, exist_ok=True)

    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            suffix=".mbtiles", dir=output.parent, delete=False
        ) as temporary_file:
            temporary_path = temporary_file.name
        source_connection = sqlite3.connect(
            f"{source.as_uri()}?mode=ro", uri=True
        )
        try:
            metadata = dict(
                source_connection.execute("SELECT name, value FROM metadata")
            )
            try:
                source_bounds = tuple(
                    float(value) for value in metadata["bounds"].split(",")
                )
            except (KeyError, ValueError) as error:
                raise ValueError("The source MBTiles has invalid bounds metadata.") from error
            _validate_bbox(source_bounds)
            clipped_bbox = (
                max(source_bounds[0], bbox[0]),
                max(source_bounds[1], bbox[1]),
                min(source_bounds[2], bbox[2]),
                min(source_bounds[3], bbox[3]),
            )
            if (
                clipped_bbox[0] >= clipped_bbox[2]
                or clipped_bbox[1] >= clipped_bbox[3]
            ):
                raise ValueError("The bbox does not intersect the source MBTiles.")

            output_connection = sqlite3.connect(temporary_path)
            try:
                output_connection.execute("PRAGMA journal_mode=OFF")
                output_connection.execute("PRAGMA synchronous=OFF")
                output_connection.executescript(
                    """
                    CREATE TABLE metadata(name TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE tiles(
                        zoom_level INTEGER NOT NULL,
                        tile_column INTEGER NOT NULL,
                        tile_row INTEGER NOT NULL,
                        tile_data BLOB NOT NULL,
                        PRIMARY KEY(zoom_level, tile_column, tile_row)
                    );
                    """
                )
                metadata["name"] = f"{metadata.get('name', 'Offline OSM')} (subset)"
                metadata["bounds"] = ",".join(str(value) for value in clipped_bbox)
                tile_count = 0
                zooms = [
                    row[0]
                    for row in source_connection.execute(
                        "SELECT DISTINCT zoom_level FROM tiles ORDER BY zoom_level"
                    )
                ]
                copied_zooms: list[int] = []
                for zoom in zooms:
                    if not min_zoom <= zoom <= max_zoom:
                        continue
                    scale = 1 << zoom
                    west_x = max(
                        0, int((clipped_bbox[0] + 180) / 360 * scale)
                    )
                    east_x = min(
                        scale - 1, int((clipped_bbox[2] + 180) / 360 * scale)
                    )
                    north_y = max(
                        0, int(_tile_xy(0, clipped_bbox[3], zoom)[1] / TILE_SIZE)
                    )
                    south_y = min(
                        scale - 1, int(_tile_xy(0, clipped_bbox[1], zoom)[1] / TILE_SIZE)
                    )
                    tms_south = scale - 1 - south_y
                    tms_north = scale - 1 - north_y
                    rows = source_connection.execute(
                        """
                        SELECT zoom_level, tile_column, tile_row, tile_data
                        FROM tiles
                        WHERE zoom_level = ?
                          AND tile_column BETWEEN ? AND ?
                          AND tile_row BETWEEN ? AND ?
                        """,
                        (zoom, west_x, east_x, tms_south, tms_north),
                    )
                    copied_at_zoom = 0
                    while batch := rows.fetchmany(500):
                        output_connection.executemany(
                            "INSERT INTO tiles VALUES (?, ?, ?, ?)", batch
                        )
                        copied_at_zoom += len(batch)
                    if copied_at_zoom:
                        copied_zooms.append(zoom)
                        tile_count += copied_at_zoom
                if not tile_count:
                    raise ValueError("The bbox contains no tiles in the source MBTiles.")
                metadata["minzoom"] = str(min(copied_zooms))
                metadata["maxzoom"] = str(max(copied_zooms))
                output_connection.executemany(
                    "INSERT INTO metadata VALUES (?, ?)", metadata.items()
                )
                output_connection.commit()
            finally:
                output_connection.close()
        finally:
            source_connection.close()
        os.replace(temporary_path, output)
        temporary_path = None
        return tile_count
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _parse_bbox(value: str) -> tuple[float, float, float, float]:
    try:
        coordinates = tuple(float(part) for part in value.split(","))
    except ValueError as error:
        raise argparse.ArgumentTypeError("bbox coordinates must be numbers.") from error
    if len(coordinates) != 4:
        raise argparse.ArgumentTypeError(
            "bbox must be WEST,SOUTH,EAST,NORTH."
        )
    bbox = coordinates
    try:
        _validate_bbox(bbox)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error
    return bbox


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build or crop a local OSM MBTiles map."
    )
    parser.add_argument("--extract", type=Path, default=DEFAULT_EXTRACT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--min-zoom", type=int, default=8)
    parser.add_argument("--max-zoom", type=int, default=16)
    parser.add_argument(
        "--crop-from",
        type=Path,
        help="Crop tiles from an existing MBTiles file without re-reading OSM.",
    )
    parser.add_argument(
        "--bbox",
        type=_parse_bbox,
        metavar="WEST,SOUTH,EAST,NORTH",
        help="Limit the map to a smaller geographic area.",
    )
    args = parser.parse_args(argv)
    try:
        if args.crop_from:
            if args.bbox is None:
                parser.error("--crop-from requires --bbox.")
            tile_count = crop_tiles(
                args.crop_from,
                args.output,
                args.bbox,
                min_zoom=args.min_zoom,
                max_zoom=args.max_zoom,
            )
            counts = None
        else:
            counts = build_tiles(
                args.extract,
                args.output,
                min_zoom=args.min_zoom,
                max_zoom=args.max_zoom,
                bbox=args.bbox,
            )
    except (OSError, sqlite3.Error, ElementTree.ParseError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    size_mib = args.output.stat().st_size / (1024 * 1024)
    if counts is None:
        print(
            f"Saved {args.output} ({size_mib:.1f} MiB): "
            f"{tile_count:,} cropped tiles from {args.crop_from}."
        )
    else:
        print(
            f"Saved {args.output} ({size_mib:.1f} MiB): "
            f"{counts['tiles']:,} tiles from "
            f"{counts['features']:,} OSM features "
            f"({counts['ways']:,} ways, {counts['relations']:,} relations)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
