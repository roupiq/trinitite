import gzip
import json
import tempfile
import unittest
from pathlib import Path

from trinitite.osm_map import _build_map


class OSMMapBuilderTests(unittest.TestCase):
    def test_builds_simplified_routes_without_osmnx_graph(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            extract = root / "map.osm"
            output = root / "map.json.gz"
            nodes = [
                f'<node id="{index}" lat="52.0" lon="{21 + index * 0.00001}">'
                '<tag k="highway" v="traffic_signals"/>'
                + (
                    '<tag k="name" v="Central Hospital"/>'
                    '<tag k="amenity" v="hospital"/>'
                    if index == 0
                    else ""
                )
                + "</node>"
                for index in range(1_001)
            ]
            nodes.extend(
                [
                    '<node id="1001" lat="52.01" lon="21.005"/>',
                    '<node id="1002" lat="52.02" lon="21.006"/>',
                    '<node id="1003" lat="52.03" lon="21.007"/>',
                    '<node id="2000" lat="52.0" lon="21.1"/>',
                    '<node id="2001" lat="52.01" lon="21.1"/>',
                ]
            )
            main_refs = "".join(f'<nd ref="{index}"/>' for index in range(1_001))
            extract.write_text(
                '<?xml version="1.0"?><osm>'
                '<bounds minlat="51.9" minlon="20.8" maxlat="52.1" maxlon="21.2"/>'
                + "".join(nodes)
                + f'<way id="main">{main_refs}'
                '<tag k="highway" v="residential"/>'
                '<tag k="name" v="Main Street"/></way>'
                '<way id="cross"><nd ref="2000"/><nd ref="500"/>'
                '<nd ref="2001"/><tag k="highway" v="residential"/>'
                '<tag k="name" v="Cross Street"/></way>'
                '<way id="oneway"><nd ref="1001"/><nd ref="1002"/>'
                '<nd ref="1003"/><tag k="highway" v="service"/>'
                '<tag k="oneway" v="-1"/></way>'
                '<way id="footway"><nd ref="2000"/><nd ref="2001"/>'
                '<tag k="highway" v="footway"/></way>'
                "</osm>",
                encoding="utf-8",
            )

            counts = _build_map(extract, output)

            with gzip.open(output, "rt", encoding="utf-8") as handle:
                result = json.load(handle)
            edges = result["edges"]
            main_edges = [edge for edge in edges if edge["osmid"] == ["main"]]
            one_way_edges = [edge for edge in edges if edge["osmid"] == ["oneway"]]
            self.assertEqual(counts["edges"], len(edges))
            self.assertIn("0", {node["id"] for node in result["nodes"]})
            self.assertTrue(any(edge["u"] == "500" for edge in main_edges))
            self.assertEqual(
                [(edge["u"], edge["v"]) for edge in one_way_edges],
                [("1003", "1001")],
            )
            self.assertFalse(any(edge["osmid"] == ["footway"] for edge in edges))
            self.assertEqual(result["places"][0]["names"], ["Central Hospital"])
            self.assertEqual(result["bbox"]["west"], 20.8)


if __name__ == "__main__":
    unittest.main()
