from __future__ import annotations

import json
import math
import sqlite3
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageFont

from trinitite.offline_tiles import (
    BACKGROUND,
    _draw_tile,
    _tile_xy,
    build_tiles,
    crop_tiles,
)
from trinitite import offline_tiles


class OfflineTileTests(unittest.TestCase):
    def test_builds_named_osm_features_and_multipolygon_tiles(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            extract = root / "tiny.osm"
            output = root / "warsaw.mbtiles"
            extract.write_text(
                """<?xml version="1.0"?>
<osm version="0.6">
  <bounds minlat="52.228" minlon="21.010" maxlat="52.232" maxlon="21.014"/>
  <node id="1" lat="52.2290" lon="21.0100"/>
  <node id="2" lat="52.2295" lon="21.0130"/>
  <node id="3" lat="52.2300" lon="21.0100"/>
  <node id="4" lat="52.2310" lon="21.0100"/>
  <node id="5" lat="52.2310" lon="21.0110"/>
  <node id="6" lat="52.2300" lon="21.0110"/>
  <node id="7" lat="52.2293" lon="21.0120"><tag k="name" v="Local station"/><tag k="railway" v="station"/></node>
  <way id="10"><nd ref="1"/><nd ref="2"/><tag k="highway" v="residential"/><tag k="name" v="Local Street"/></way>
  <way id="11"><nd ref="3"/><nd ref="4"/><nd ref="5"/><nd ref="6"/><nd ref="3"/><tag k="building" v="yes"/></way>
  <way id="21"><nd ref="3"/><nd ref="4"/></way>
  <way id="22"><nd ref="4"/><nd ref="5"/></way>
  <way id="23"><nd ref="5"/><nd ref="6"/></way>
  <way id="24"><nd ref="6"/><nd ref="3"/></way>
  <relation id="30">
    <member type="way" ref="21" role="outer"/>
    <member type="way" ref="22" role="outer"/>
    <member type="way" ref="23" role="outer"/>
    <member type="way" ref="24" role="outer"/>
    <tag k="type" v="multipolygon"/><tag k="leisure" v="park"/><tag k="name" v="Local Park"/>
  </relation>
</osm>
""",
                encoding="utf-8",
            )

            bbox = (21.010, 52.228, 21.012, 52.231)
            counts = build_tiles(
                extract, output, min_zoom=8, max_zoom=14, bbox=bbox
            )

            self.assertEqual(counts["relations"], 1)
            self.assertGreaterEqual(counts["ways"], 2)
            with sqlite3.connect(output) as connection:
                row = connection.execute(
                    "SELECT tile_data FROM tiles WHERE zoom_level = 14 LIMIT 1"
                ).fetchone()
                metadata = dict(
                    connection.execute("SELECT name, value FROM metadata")
                )
            self.assertIsNotNone(row)
            self.assertEqual(
                metadata["bounds"], "21.01,52.228,21.012,52.231"
            )
            image = Image.open(BytesIO(row[0])).convert("RGB")
            self.assertEqual(image.size, (256, 256))
            self.assertIsNotNone(
                ImageChops.difference(
                    image, Image.new("RGB", image.size, BACKGROUND)
                ).getbbox()
            )

    def test_duplicate_place_labels_are_drawn_once(self):
        tags = json.dumps({"name": "Repeated place", "place": "suburb"})
        coordinates = [52.23, 21.02]
        rows = [
            ("place", tags, "point", json.dumps(coordinates)),
            ("place", tags, "point", json.dumps(coordinates)),
        ]
        pixel_x, pixel_y = _tile_xy(coordinates[1], coordinates[0], 16)
        tile_x, tile_y = int(pixel_x // 256), int(pixel_y // 256)
        drawn_labels = []
        original_text = ImageDraw.ImageDraw.text

        def capture_text(draw, xy, text, *args, **kwargs):
            if text == "Repeated place":
                drawn_labels.append(text)
            return original_text(draw, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", capture_text):
            _draw_tile(
                rows,
                16,
                tile_x,
                tile_y,
                ImageFont.load_default(size=11),
            )

        self.assertEqual(drawn_labels, ["Repeated place"])

    def test_street_name_label_follows_road_direction(self):
        zoom = 16
        center = [52.23, 21.02]
        pixel_x, pixel_y = _tile_xy(center[1], center[0], zoom)
        tile_x, tile_y = int(pixel_x // 256), int(pixel_y // 256)
        local_path = [(40, 140), (120, 80), (200, 140)]
        world_path = [
            (tile_x * 256 + x, tile_y * 256 + y) for x, y in local_path
        ]
        scale = 256 * (2**zoom)
        coordinates = []
        for x, y in world_path:
            lon = x / scale * 360 - 180
            lat = math.degrees(
                math.atan(math.sinh(math.pi * (1 - 2 * y / scale)))
            )
            coordinates.append([lat, lon])
        rows = [
            (
                "road",
                json.dumps({"highway": "residential", "name": "Curved Street"}),
                "line",
                json.dumps([coordinates]),
            )
        ]

        with patch(
            "trinitite.offline_tiles._draw_path_label",
            wraps=offline_tiles._draw_path_label,
        ) as draw_label:
            _draw_tile(
                rows,
                zoom,
                tile_x,
                tile_y,
                ImageFont.load_default(size=11),
            )

        self.assertEqual(draw_label.call_count, 1)
        angle = draw_label.call_args.args[2][2]
        self.assertGreater(abs(angle), 20)

    def test_same_street_name_is_not_repeated_within_short_distance(self):
        zoom = 16
        center = [52.23, 21.02]
        pixel_x, pixel_y = _tile_xy(center[1], center[0], zoom)
        tile_x, tile_y = int(pixel_x // 256), int(pixel_y // 256)
        scale = 256 * (2**zoom)

        def coordinate(x, y):
            world_x = tile_x * 256 + x
            world_y = tile_y * 256 + y
            lon = world_x / scale * 360 - 180
            lat = math.degrees(
                math.atan(math.sinh(math.pi * (1 - 2 * world_y / scale)))
            )
            return [lat, lon]

        tags = json.dumps({"highway": "residential", "name": "Wioślarska"})
        rows = [
            (
                "road",
                tags,
                "line",
                json.dumps([[coordinate(20, 120), coordinate(115, 120)]]),
            ),
            (
                "road",
                tags,
                "line",
                json.dumps([[coordinate(140, 120), coordinate(240, 120)]]),
            ),
        ]
        with patch(
            "trinitite.offline_tiles._draw_path_label",
            wraps=offline_tiles._draw_path_label,
        ) as draw_label:
            _draw_tile(
                rows,
                zoom,
                tile_x,
                tile_y,
                ImageFont.load_default(size=11),
            )

        self.assertEqual(draw_label.call_count, 1)

    def test_minor_street_names_are_hidden_until_zoom_fourteen(self):
        zoom = 13
        center = [52.23, 21.02]
        pixel_x, pixel_y = _tile_xy(center[1], center[0], zoom)
        tile_x, tile_y = int(pixel_x // 256), int(pixel_y // 256)
        scale = 256 * (2**zoom)

        def coordinate(x, y):
            world_x = tile_x * 256 + x
            world_y = tile_y * 256 + y
            lon = world_x / scale * 360 - 180
            lat = math.degrees(
                math.atan(math.sinh(math.pi * (1 - 2 * world_y / scale)))
            )
            return [lat, lon]

        rows = [
            (
                "road",
                json.dumps({"highway": "residential", "name": "Local Street"}),
                "line",
                json.dumps([[coordinate(30, 120), coordinate(220, 120)]]),
            )
        ]
        with patch("trinitite.offline_tiles._draw_path_label") as draw_label:
            _draw_tile(
                rows,
                zoom,
                tile_x,
                tile_y,
                ImageFont.load_default(size=11),
            )

        draw_label.assert_not_called()

    def test_same_street_name_is_not_repeated_across_tile_boundary(self):
        zoom = 16
        center = [52.23, 21.02]
        pixel_x, pixel_y = _tile_xy(center[1], center[0], zoom)
        tile_x, tile_y = int(pixel_x // 256), int(pixel_y // 256)
        scale = 256 * (2**zoom)

        def coordinate(tile_offset, x, y):
            world_x = (tile_x + tile_offset) * 256 + x
            world_y = tile_y * 256 + y
            lon = world_x / scale * 360 - 180
            lat = math.degrees(
                math.atan(math.sinh(math.pi * (1 - 2 * world_y / scale)))
            )
            return [lat, lon]

        tags = json.dumps({"highway": "primary", "name": "Same Street"})
        first_tile_rows = [
            (
                "road",
                tags,
                "line",
                json.dumps([[coordinate(0, 100, 120), coordinate(0, 250, 120)]]),
            )
        ]
        next_tile_rows = [
            (
                "road",
                tags,
                "line",
                json.dumps([[coordinate(1, 5, 120), coordinate(1, 155, 120)]]),
            )
        ]
        label_context = {}
        with patch(
            "trinitite.offline_tiles._draw_path_label",
            wraps=offline_tiles._draw_path_label,
        ) as draw_label:
            _draw_tile(
                first_tile_rows,
                zoom,
                tile_x,
                tile_y,
                ImageFont.load_default(size=11),
                label_context,
            )
            _draw_tile(
                next_tile_rows,
                zoom,
                tile_x + 1,
                tile_y,
                ImageFont.load_default(size=11),
                label_context,
            )

        self.assertEqual(draw_label.call_count, 1)

    def test_buildings_start_at_zoom_fifteen(self):
        self.assertEqual(
            offline_tiles._way_min_zoom("building", {"building": "yes"}), 15
        )

    def test_poi_labels_are_visible_at_zoom_sixteen(self):
        tags = json.dumps({"name": "Local cafe", "amenity": "cafe"})
        coordinates = [52.2297, 21.0122]
        rows = [("poi", tags, "point", json.dumps(coordinates))]
        pixel_x, pixel_y = _tile_xy(coordinates[1], coordinates[0], 16)
        tile_x, tile_y = int(pixel_x // 256), int(pixel_y // 256)
        drawn_labels = []
        original_text = ImageDraw.ImageDraw.text

        def capture_text(draw, xy, text, *args, **kwargs):
            if text == "Local cafe":
                drawn_labels.append(text)
            return original_text(draw, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", capture_text):
            _draw_tile(
                rows,
                15,
                tile_x // 2,
                tile_y // 2,
                ImageFont.load_default(size=11),
            )
            self.assertEqual(drawn_labels, [])
            _draw_tile(
                rows,
                16,
                tile_x,
                tile_y,
                ImageFont.load_default(size=11),
            )

        self.assertEqual(drawn_labels, ["Local cafe"])

    def test_named_points_do_not_render_placeholder_dots(self):
        tags = json.dumps({"name": "Local cafe", "amenity": "cafe"})
        coordinates = [52.2297, 21.0122]
        rows = [("poi", tags, "point", json.dumps(coordinates))]
        pixel_x, pixel_y = _tile_xy(coordinates[1], coordinates[0], 16)
        tile_x, tile_y = int(pixel_x // 256), int(pixel_y // 256)

        with patch.object(ImageDraw.ImageDraw, "ellipse") as draw_ellipse:
            _draw_tile(
                rows,
                16,
                tile_x,
                tile_y,
                ImageFont.load_default(size=11),
            )

        draw_ellipse.assert_not_called()

    def test_crops_existing_mbtiles_without_rebuilding_tiles(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "source.mbtiles"
            output = root / "subset.mbtiles"
            with sqlite3.connect(source) as connection:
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
                connection.executemany(
                    "INSERT INTO metadata VALUES (?, ?)",
                    [
                        ("name", "Test map"),
                        ("bounds", "-180,-85,180,85"),
                        ("minzoom", "2"),
                        ("maxzoom", "2"),
                        ("attribution", "© OpenStreetMap contributors"),
                    ],
                )
                connection.executemany(
                    "INSERT INTO tiles VALUES (2, ?, ?, ?)",
                    [
                        (x, y, f"{x},{y}".encode())
                        for x in range(4)
                        for y in range(4)
                    ],
                )
                connection.executemany(
                    "INSERT INTO tiles VALUES (3, ?, ?, ?)",
                    [
                        (x, y, f"{x},{y}".encode())
                        for x in range(8)
                        for y in range(8)
                    ],
                )

            count = crop_tiles(
                source, output, (-90, -66, 0, 0), min_zoom=2, max_zoom=2
            )

            self.assertEqual(count, 2)
            with sqlite3.connect(output) as connection:
                self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                metadata = dict(connection.execute("SELECT name, value FROM metadata"))
                self.assertEqual(connection.execute("SELECT count(*) FROM tiles").fetchone()[0], 2)
            self.assertEqual(metadata["name"], "Test map (subset)")
            self.assertEqual(metadata["maxzoom"], "2")
            self.assertEqual(metadata["attribution"], "© OpenStreetMap contributors")


if __name__ == "__main__":
    unittest.main()
