# Offline map handoff

## Current state

- The full local vector map is `data/osm/warsaw-openfreemap.mbtiles` (5,890
  PBF tiles, about 108 MiB; zooms 8–15). Generated MBTiles files are ignored
  by Git.
- The browser uses the vendored MapLibre GL JS renderer and Liberty style;
  glyphs, sprites, and vector tiles are served locally. The UI does not depend
  on public tile servers.
- Route planning still uses the local road graph. Its GeoJSON route overlay is
  rendered above the map labels.
- `bash scripts/build_offline_map.sh` reproduces the database from the complete
  local OSM extract using a pinned Planetiler OpenMapTiles profile.

## Work to continue

1. Re-run the browser-level offline check after future renderer changes:
   block external requests and test panning, zooming, and the
   Wioślarska 8 → Plac Defilad 1 route.
2. The dataset intentionally ends at zoom 15 and only covers the available
   Warsaw extract. Broaden extent or zoom only with a corresponding complete
   local source and a measured storage/build budget.

## Verification already completed

- The generated MBTiles has 5,890 tiles, `format=pbf`, gzip tile compression,
  and bounds matching the local Warsaw extract.
- Firefox loaded 4 local vector tiles and 5,256 rendered map features with
  external connections blocked. It verified zoom 12→13, drag panning, and the
  Wioślarska 8 → Plac Defilad 1 route overlay; the page made no external
  resource requests.
- Full-screen entry and exit resized the MapLibre canvas correctly.
- `.venv/bin/python -m unittest discover -s tests -v`: 50 tests passed.
- `git diff --check`, JavaScript-in-browser parsing, Python compilation, and
  `bash -n scripts/build_offline_map.sh` passed.
- The 108 MiB MBTiles database was already generated locally and was used for
  browser verification; the first-time builder bootstrap was not rerun.
