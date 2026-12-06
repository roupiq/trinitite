#!/usr/bin/env bash
set -eu

ROOT="$(cd -- "$(dirname -- "$0")/.." && pwd)"
OSM_INPUT="${OSM_INPUT:-data/osm/tmp4ea66br1.osm.gz}"
case "$OSM_INPUT" in
  /*) ;;
  *) OSM_INPUT="$ROOT/$OSM_INPUT" ;;
esac
OSM_DOWNLOAD_URL="https://download.bbbike.org/osm/bbbike/Warsaw/Warsaw.osm.gz"
OUTPUT="$ROOT/data/osm/warsaw-openfreemap.mbtiles"
TOOL_DIR="$ROOT/data/osm/.planetiler-openmaptiles"
SOURCE_DIR="$ROOT/data/osm/openmaptiles-sources"
PLANETILER_COMMIT="af9ee965723a85bdbc61e3712d55d4250f5de68a"

for tool in curl git gzip java osmium; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    printf 'Required command not found: %s\n' "$tool" >&2
    exit 1
  fi
done

JAVA_MAJOR="$(java -version 2>&1 | sed -n '1s/.*version "\([0-9][0-9]*\).*/\1/p')"
if [ -z "$JAVA_MAJOR" ] || [ "$JAVA_MAJOR" -lt 25 ]; then
  printf 'JDK 25 or newer is required to build the pinned Planetiler profile.\n' >&2
  exit 1
fi

mkdir -p "$(dirname "$TOOL_DIR")" "$(dirname "$OSM_INPUT")"
TEMP_DIR="$(mktemp -d "$(dirname "$OSM_INPUT")/.map-build.XXXXXX")"
cleanup() {
  rm -f -- "$TEMP_DIR/source.osm.pbf" "$TEMP_DIR/source.osm.gz"
  rmdir -- "$TEMP_DIR"
}
trap cleanup EXIT

if [ ! -f "$OSM_INPUT" ]; then
  printf 'Downloading Warsaw OSM extract from %s…\n' "$OSM_DOWNLOAD_URL"
  curl --fail --location --retry 3 \
    --output "$TEMP_DIR/source.osm.gz" "$OSM_DOWNLOAD_URL"
  gzip -t "$TEMP_DIR/source.osm.gz"
  mv -- "$TEMP_DIR/source.osm.gz" "$OSM_INPUT"
fi
gzip -t "$OSM_INPUT"

if [ -d "$TOOL_DIR/.git" ]; then
  if [ -n "$(git -C "$TOOL_DIR" status --porcelain)" ]; then
    printf 'Refusing to overwrite local changes in %s\n' "$TOOL_DIR" >&2
    exit 1
  fi
elif [ -e "$TOOL_DIR" ]; then
  printf 'Builder directory exists but is not a Git checkout: %s\n' "$TOOL_DIR" >&2
  exit 1
else
  git clone --filter=blob:none --no-checkout \
    https://github.com/openmaptiles/planetiler-openmaptiles.git "$TOOL_DIR"
fi

git -C "$TOOL_DIR" fetch --quiet --depth 1 origin "$PLANETILER_COMMIT"
git -C "$TOOL_DIR" checkout --quiet --detach "$PLANETILER_COMMIT"

JAR="$TOOL_DIR/target/planetiler-openmaptiles-3.16.1-SNAPSHOT-with-deps.jar"
if [ ! -f "$JAR" ]; then
  (cd "$TOOL_DIR" && ./mvnw -q -DskipTests package)
fi

osmium cat "$OSM_INPUT" \
  --output="$TEMP_DIR/source.osm.pbf" \
  --output-format=pbf

mkdir -p "$SOURCE_DIR"
cd "$ROOT"
java -Xmx4g -jar "$JAR" \
  --osm-path="$TEMP_DIR/source.osm.pbf" \
  --output="$OUTPUT" \
  --bounds=20.653,52.041,21.408,52.451 \
  --minzoom=8 \
  --maxzoom=15 \
  --download-dir="$SOURCE_DIR" \
  --tmpdir="$ROOT/data/osm/.planetiler-tmp" \
  --force

printf 'Built %s\n' "$OUTPUT"
