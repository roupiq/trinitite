"""Download a routable Warsaw extract and named OSM locations."""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree


DEFAULT_OUTPUT = (
    Path(__file__).resolve().parent.parent / "data" / "osm" / "warsaw_drive.json.gz"
)
PLACE_TAGS = {
    "amenity": [
        "bus_station",
        "fire_station",
        "fuel",
        "hospital",
        "police",
        "shelter",
    ],
    "place": ["neighbourhood", "suburb", "square", "town", "village"],
    "public_transport": ["station"],
    "railway": ["halt", "station"],
    "tourism": ["attraction", "museum"],
}
BBBIKE_WARSAW_URL = "https://download.bbbike.org/osm/bbbike/Warsaw/Warsaw.osm.gz"
NON_DRIVING_HIGHWAYS = {
    "bridleway",
    "bus_guideway",
    "construction",
    "corridor",
    "cycleway",
    "elevator",
    "footway",
    "path",
    "pedestrian",
    "platform",
    "proposed",
    "raceway",
    "steps",
}
_PLACE_TAG_VALUES = {
    key: set(values) for key, values in PLACE_TAGS.items()
}
_MAJOR_HIGHWAYS = {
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


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if item]
    return []


def _iter_osm_elements(extract_path: Path):
    opener = gzip.open if extract_path.suffix == ".gz" else open
    with opener(extract_path, "rb") as source:
        for _, element in ElementTree.iterparse(source, events=("end",)):
            if element.tag in {"bounds", "node", "way"}:
                yield element
                element.clear()


def _element_tags(element: ElementTree.Element) -> dict[str, str]:
    return {
        tag.attrib["k"]: tag.attrib["v"]
        for tag in element
        if tag.tag == "tag" and "k" in tag.attrib and "v" in tag.attrib
    }


def _is_drivable(tags: dict[str, str]) -> bool:
    highway = tags.get("highway", "")
    return bool(highway) and highway not in NON_DRIVING_HIGHWAYS and not (
        tags.get("area") == "yes"
        or tags.get("access") in {"no", "private"}
        or tags.get("vehicle") == "no"
        or tags.get("motor_vehicle") == "no"
        or tags.get("motorcar") == "no"
    )


def _edge_length(coordinates: list[list[float]]) -> float:
    earth_radius_m = 6_371_000
    length = 0.0
    for (lat1, lon1), (lat2, lon2) in zip(coordinates, coordinates[1:]):
        lat1, lon1, lat2, lon2 = map(
            math.radians, (lat1, lon1, lat2, lon2)
        )
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        value = (
            math.sin(dlat / 2) ** 2
            + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        )
        length += earth_radius_m * 2 * math.atan2(
            math.sqrt(value), math.sqrt(max(0.0, 1 - value))
        )
    return max(0.1, length)


def _build_map(extract_path: Path, output: Path) -> dict[str, int]:
    output.parent.mkdir(parents=True, exist_ok=True)
    database_path: str | None = None
    output_temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            suffix=".sqlite", dir=output.parent, delete=False
        ) as database_file:
            database_path = database_file.name
        connection = sqlite3.connect(database_path)
        try:
            connection.execute("PRAGMA journal_mode=OFF")
            connection.execute("PRAGMA synchronous=OFF")
            connection.execute("PRAGMA temp_store=FILE")
            connection.execute("PRAGMA cache_size=-65536")
            connection.executescript(
                """
                CREATE TABLE nodes (
                    id TEXT PRIMARY KEY,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    retain INTEGER NOT NULL
                );
                CREATE TABLE places (
                    names TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lon REAL NOT NULL,
                    kind TEXT NOT NULL
                );
                CREATE TABLE ways (
                    id TEXT PRIMARY KEY,
                    tags TEXT NOT NULL
                );
                CREATE TABLE way_nodes (
                    way_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    node_id TEXT NOT NULL
                );
                CREATE TABLE segments (
                    source TEXT NOT NULL,
                    target TEXT NOT NULL,
                    length_m REAL NOT NULL,
                    name TEXT NOT NULL,
                    ref TEXT NOT NULL,
                    highway TEXT NOT NULL,
                    osmid TEXT NOT NULL,
                    maxspeed TEXT NOT NULL,
                    coordinates TEXT NOT NULL
                );
                """
            )
            print("Reading OSM nodes to a disk-backed index…", flush=True)
            bounds: dict[str, float] = {}
            node_count = 0
            for element in _iter_osm_elements(extract_path):
                if element.tag == "bounds":
                    bounds = {
                        "west": float(element.attrib["minlon"]),
                        "south": float(element.attrib["minlat"]),
                        "east": float(element.attrib["maxlon"]),
                        "north": float(element.attrib["maxlat"]),
                    }
                elif element.tag == "node":
                    tags = _element_tags(element)
                    node_id = element.attrib["id"]
                    lat = float(element.attrib["lat"])
                    lon = float(element.attrib["lon"])
                    retain = any(
                        key in tags
                        for key in ("highway", "railway", "barrier", "public_transport")
                    )
                    connection.execute(
                        "INSERT INTO nodes VALUES (?, ?, ?, ?)",
                        (node_id, lat, lon, int(retain)),
                    )
                    names = _strings(tags.get("name"))
                    street = tags.get("addr:street")
                    house_number = tags.get("addr:housenumber")
                    if street and house_number:
                        names.append(f"{street} {house_number}")
                    if names and any(
                        tags.get(key) in values
                        for key, values in _PLACE_TAG_VALUES.items()
                    ):
                        kind = next(
                            (
                                tags[key]
                                for key in _PLACE_TAG_VALUES
                                if tags.get(key) in _PLACE_TAG_VALUES[key]
                            ),
                            "place",
                        )
                        connection.execute(
                            "INSERT INTO places VALUES (?, ?, ?, ?)",
                            (
                                json.dumps(list(dict.fromkeys(names)), ensure_ascii=False),
                                lat,
                                lon,
                                kind,
                            ),
                        )
                    node_count += 1
                    if node_count % 100_000 == 0:
                        connection.commit()
                        print(f"  Indexed {node_count:,} nodes…", flush=True)
                element.clear()
            connection.commit()
            print(f"Indexed {node_count:,} nodes; reading drivable ways…", flush=True)

            way_count = 0
            for element in _iter_osm_elements(extract_path):
                if element.tag != "way":
                    continue
                tags = _element_tags(element)
                if not _is_drivable(tags):
                    element.clear()
                    continue
                way_id = element.attrib["id"]
                references = [
                    (way_id, index, child.attrib["ref"])
                    for index, child in enumerate(element)
                    if child.tag == "nd" and "ref" in child.attrib
                ]
                if len(references) >= 2:
                    connection.execute(
                        "INSERT INTO ways VALUES (?, ?)",
                        (way_id, json.dumps(tags, ensure_ascii=False)),
                    )
                    connection.executemany(
                        "INSERT INTO way_nodes VALUES (?, ?, ?)", references
                    )
                    way_count += 1
                    if way_count % 25_000 == 0:
                        connection.commit()
                        print(f"  Indexed {way_count:,} drivable ways…", flush=True)
                element.clear()
            connection.commit()
            if not bounds:
                row = connection.execute(
                    "SELECT MIN(lat), MIN(lon), MAX(lat), MAX(lon) FROM nodes"
                ).fetchone()
                if row[0] is None:
                    raise RuntimeError("The OSM extract contains no nodes.")
                bounds = {
                    "south": row[0],
                    "west": row[1],
                    "north": row[2],
                    "east": row[3],
                }

            connection.executescript(
                """
                CREATE INDEX way_nodes_by_id ON way_nodes(way_id, seq);
                CREATE INDEX way_nodes_by_node ON way_nodes(node_id);
                CREATE TABLE node_usage AS
                    SELECT node_id, COUNT(*) AS uses
                    FROM way_nodes GROUP BY node_id;
                CREATE UNIQUE INDEX node_usage_by_id ON node_usage(node_id);
                """
            )
            print(
                f"Found {way_count:,} drivable ways; simplifying intersections…",
                flush=True,
            )
            way_cursor = connection.execute("SELECT id, tags FROM ways")
            for way_id, encoded_tags in way_cursor:
                tags = json.loads(encoded_tags)
                rows = connection.execute(
                    """
                    SELECT wn.node_id, n.lat, n.lon, n.retain,
                           COALESCE(nu.uses, 0)
                    FROM way_nodes AS wn
                    JOIN nodes AS n ON n.id = wn.node_id
                    LEFT JOIN node_usage AS nu ON nu.node_id = wn.node_id
                    WHERE wn.way_id = ?
                    ORDER BY wn.seq
                    """,
                    (way_id,),
                ).fetchall()
                if len(rows) < 2:
                    continue
                split_points = [0]
                split_points.extend(
                    index
                    for index, row in enumerate(rows[1:-1], start=1)
                    if row[3] or row[4] > 1
                )
                split_points.append(len(rows) - 1)
                oneway = tags.get("oneway", "").lower()
                is_reverse = oneway == "-1"
                is_oneway = (
                    oneway in {"yes", "true", "1", "-1"}
                    if oneway
                    else tags.get("junction") in {"roundabout", "circular"}
                    or tags.get("highway") in {"motorway", "motorway_link"}
                )
                names = _strings(tags.get("name"))
                refs = _strings(tags.get("ref"))
                maxspeeds = _strings(tags.get("maxspeed"))
                for start_index, end_index in zip(
                    split_points, split_points[1:]
                ):
                    if start_index == end_index:
                        continue
                    segment = rows[start_index : end_index + 1]
                    source = segment[0][0]
                    target = segment[-1][0]
                    coordinates = [[row[1], row[2]] for row in segment]
                    if is_reverse:
                        source, target = target, source
                        coordinates.reverse()
                    edge = (
                        source,
                        target,
                        _edge_length(coordinates),
                        json.dumps(names, ensure_ascii=False),
                        json.dumps(refs, ensure_ascii=False),
                        json.dumps([tags["highway"]], ensure_ascii=False),
                        json.dumps([way_id], ensure_ascii=False),
                        json.dumps(maxspeeds, ensure_ascii=False),
                        json.dumps(coordinates, separators=(",", ":")),
                    )
                    connection.execute(
                        "INSERT INTO segments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        edge,
                    )
                    if not is_oneway:
                        connection.execute(
                            "INSERT INTO segments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                target,
                                source,
                                edge[2],
                                edge[3],
                                edge[4],
                                edge[5],
                                edge[6],
                                edge[7],
                                json.dumps(list(reversed(coordinates)), separators=(",", ":")),
                            ),
                        )
            connection.commit()

            edge_count = connection.execute("SELECT COUNT(*) FROM segments").fetchone()[0]
            node_count = connection.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT source AS id FROM segments
                    UNION
                    SELECT target AS id FROM segments
                )
                """
            ).fetchone()[0]
            place_count = connection.execute("SELECT COUNT(*) FROM places").fetchone()[0]
            if node_count < 1_000 or edge_count == 0:
                raise RuntimeError(
                    "The OSM extract is unexpectedly small; refusing to save it."
                )

            with tempfile.NamedTemporaryFile(
                dir=output.parent, delete=False
            ) as output_file:
                output_temporary_path = output_file.name
            print(
                f"Writing {node_count:,} nodes, {edge_count:,} directed road "
                f"segments, and {place_count:,} named places…",
                flush=True,
            )
            with gzip.open(
                output_temporary_path, "wt", encoding="utf-8"
            ) as compressed:
                compressed.write('{"source":"OpenStreetMap","attribution":')
                json.dump("© OpenStreetMap contributors", compressed, ensure_ascii=False)
                compressed.write(',"downloaded_at":')
                json.dump(datetime.now(timezone.utc).isoformat(), compressed)
                compressed.write(',"bbox":')
                json.dump(bounds, compressed, separators=(",", ":"))
                compressed.write(',"nodes":[')
                first = True
                for node_id, lat, lon in connection.execute(
                    """
                    SELECT id, lat, lon FROM nodes
                    WHERE id IN (
                        SELECT source FROM segments UNION SELECT target FROM segments
                    )
                    """
                ):
                    if not first:
                        compressed.write(",")
                    json.dump(
                        {"id": node_id, "lat": lat, "lon": lon},
                        compressed,
                        separators=(",", ":"),
                    )
                    first = False
                compressed.write('],"edges":[')
                first = True
                for row in connection.execute(
                    """
                    SELECT source, target, length_m, name, ref, highway, osmid,
                           maxspeed, coordinates FROM segments
                    """
                ):
                    if not first:
                        compressed.write(",")
                    json.dump(
                        {
                            "u": row[0],
                            "v": row[1],
                            "length_m": row[2],
                            "name": json.loads(row[3]),
                            "ref": json.loads(row[4]),
                            "highway": json.loads(row[5]),
                            "osmid": json.loads(row[6]),
                            "maxspeed": json.loads(row[7]),
                            "coordinates": json.loads(row[8]),
                        },
                        compressed,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    first = False
                compressed.write('],"places":[')
                first = True
                for names, lat, lon, kind in connection.execute(
                    "SELECT names, lat, lon, kind FROM places"
                ):
                    if not first:
                        compressed.write(",")
                    json.dump(
                        {
                            "names": json.loads(names),
                            "lat": lat,
                            "lon": lon,
                            "kind": kind,
                        },
                        compressed,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    first = False
                compressed.write("]}")
            os.replace(output_temporary_path, output)
            output_temporary_path = None
            return {
                "nodes": node_count,
                "edges": edge_count,
                "places": place_count,
            }
        finally:
            connection.close()
    finally:
        for temporary_path in (database_path, output_temporary_path):
            if temporary_path is not None and os.path.exists(temporary_path):
                os.unlink(temporary_path)


def download_warsaw_map(
    output: Path = DEFAULT_OUTPUT,
    *,
    extract_path: Path | None = None,
) -> dict[str, int]:
    output.parent.mkdir(parents=True, exist_ok=True)
    if extract_path is not None:
        if not extract_path.is_file():
            raise FileNotFoundError(f"OSM extract does not exist: {extract_path}")
        return _build_map(extract_path, output)

    import requests

    with tempfile.NamedTemporaryFile(suffix=".osm.gz", dir=output.parent) as extract:
        print(f"Downloading Warsaw OSM extract from {BBBIKE_WARSAW_URL}…", flush=True)
        with requests.get(
            BBBIKE_WARSAW_URL,
            stream=True,
            timeout=(30, 300),
        ) as response:
            response.raise_for_status()
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    extract.write(chunk)
        extract.flush()
        print(
            f"Download complete ({extract.tell() / (1024 * 1024):.0f} MiB).",
            flush=True,
        )
        return _build_map(Path(extract.name), output)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download the Warsaw OSM road map.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--extract",
        type=Path,
        help="Build the map from an already downloaded .osm or .osm.gz extract.",
    )
    args = parser.parse_args(argv)
    counts = download_warsaw_map(args.output, extract_path=args.extract)
    print(
        f"Saved {args.output}: {counts['nodes']} nodes, "
        f"{counts['edges']} directed roads, {counts['places']} named places."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
