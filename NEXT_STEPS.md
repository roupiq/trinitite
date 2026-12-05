# Offline map handoff

## Current state

- The full local map is `data/osm/warsaw.mbtiles` (90,607 WebP tiles, about
  248.4 MiB). Generated MBTiles files are ignored by Git.
- A central-Warsaw renderer test map is `data/osm/warsaw-test.mbtiles`
  (813 tiles, about 4.7 MiB). The UI using it is available at
  `http://127.0.0.1:8002/`.
- The map is served locally, route planning still uses the local road graph,
  and the full-screen map control was tested in Firefox.
- The fast `--crop-from` path copied 813 tiles in 0.134 seconds. It crops an
  existing MBTiles file; it does not rerender tiles with changed styles.

## Work to continue

1. Make renderer iteration from raw OSM data take under one minute. Building
   the 813-tile bbox directly from the 259 MB compressed XML still takes more
   than two minutes because the generator scans the full extract. Investigate
   a reusable feature-index cache or a small, correctly clipped OSM extract;
   preserve ways crossing the bbox and multipolygon relations.
2. Keep using `--crop-from data/osm/warsaw.mbtiles` for fast UI and routing
   checks when style changes do not need to be rerendered. See the example in
   `README.md`.
3. Continue visual review of the custom raster style at zooms 13, 16, and 17,
   especially label density, label placement across tile edges, and OSM
   attribution. The current renderer is OSM-derived but is not a full Mapnik
   cartographic style.

## Verification already completed

- `python -m unittest discover -s tests -v`: 44 tests passed.
- `git diff --check`: passed.
- Firefox verified local tiles, zoom, route overlay, and full-screen enter/exit.
- The production MBTiles passed SQLite integrity checks and was not modified
  while generating the smaller test map.
