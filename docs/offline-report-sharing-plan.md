# Plan: offline sharing and credibility of field reports

## Purpose

Let nearby devices exchange map observations during an internet outage and
forward reports they previously received. Build a useful, eventually
consistent picture of local incidents without treating an unverified report as
authoritative map data.

This is an implementation plan, not a claim that reports prove an event or its
author's real-world identity.

## Current project baseline

- [routing.py](../trinitite/routing.py) stores road closures in a JSON array
  beside the map. A new closure for a road replaces the prior one, closures
  expire, and clearing a closure removes it. Records currently have no report
  ID or author identity.
- [agent.py](../trinitite/agent.py) can report, clear, and list closures.
  `save_report` uses an authorization callback, but the road-closure tool
  currently relies on its prompt instructions rather than a separate
  confirmation gate. New persistent or shared reports should require explicit
  user confirmation.
- [ui_server.py](../trinitite/ui_server.py) serves the UI and API on loopback.
  Keep that boundary; do not make the entire UI/API remotely accessible just
  to support device sync.
- [osm_map.py](../trinitite/osm_map.py) currently downloads and builds the
  Warsaw map. [Makefile](../Makefile) exposes this as `make map`.
- The existing Warsaw map is a static base. Shared reports should be a
  separate overlay and should not rewrite or claim to update OpenStreetMap.

## Product and data principles

1. **Store and forward.** A device may forward reports it received, retaining
   the original report ID and author. A relay is not a new witness.
2. **Immutable observations.** Correct, retract, or resolve a report by adding
   a new linked record, not silently rewriting its original contents.
3. **Separate source reliability from incident confidence.** A reporter's
   history and the evidence for one particular event are different signals.
4. **Preserve uncertainty.** Show source count, age, status, and disagreement.
   Do not present an unverified report as verified or as live traffic data.
5. **No internet dependency.** Pairing, export, import, and local transfer must
   work without internet. No cloud account or service is required.
6. **Minimize personal data.** Use pseudonymous keys; do not require names,
   phone numbers, or continuous location tracking.

## Proposed records

### Observation/report

Each independently created observation gets a stable, globally unique
`report_id` (for example, a UUID). Suggested fields:

- `report_id`
- `origin_key_id`: stable pseudonymous identity for the originating reporter
- `kind`: a bounded type such as closure, hazard, damaged infrastructure, or
  resource availability
- `observed_at` in UTC, plus a separate local `received_at`
- coordinates and, where available, a normalized OSM road reference
- short structured details, optional evidence reference/hash, and `expires_at`
- optional `supersedes_report_id` or `withdraws_report_id`
- origin signature over the immutable report payload, if signing is available

Keep transport provenance (who sent the package to this device and when)
separate from the origin fields. Never change `origin_key_id` or create a new
`report_id` when forwarding a report.

### Event/incident

An event groups reports that appear to describe the same real-world incident.
It contains a set of report IDs, not copied report bodies. Initially, grouping
can be a local, reviewable association based on type, time, and distance.
Preserve the original reports if devices disagree about grouping; allow a
user to split or combine groups. Do not assume independently created event
IDs will match across devices.

Count at most one independent contribution per origin key for an event.
Multiple reports from one origin may update that origin's observation, but
must not increase the independent-source count.

### Local source history

Keep a receiver-local record keyed by `origin_key_id`, with counts of:

- later confirmed observations
- later disproven observations
- unresolved/unknown observations (tracked, but not scored as wrong)
- last assessment time and the IDs of reports supporting each assessment

Do not import another device's final reputation score as truth. In the first
version, exchange signed observations and compute source history locally.
This avoids reputation feedback loops and makes clear that trust can differ
between devices.

## Credibility and confidence

### Source reliability

- New sources start as **unrated**, not untrustworthy.
- Only an explicit later assessment of *confirmed* or *disproven* affects
  reliability. “Not corroborated” or “not seen again” remains unknown.
- Display the assessed sample size with any reliability summary. Avoid a
  definitive “trusted person” badge.
- Keep assessments attributable and reversible; correcting an assessment
  should add an audit record rather than erase its history.
- A Bayesian estimate with a neutral prior (for example Beta(2, 2)) is one
  candidate for a later score. Do not select thresholds until example cases
  and UI wording are reviewed.

### Event confidence

Show separate signals for:

- number of distinct origin keys with unexpired reports
- report age and expiry
- source-history summaries, when there is enough assessed history
- conflicting reports and any explicit confirmations/retractions

Prefer labels such as **single report**, **corroborated by distinct sources**,
and **conflicting reports**, with counts and timestamps. Do not use a precise
percentage until it has a defensible, tested interpretation.

Distinct keys do not prove distinct people. A malicious user may create
multiple keys (a Sybil attack). A public key proves continuity of a pseudonym,
not a person's real identity. Pairing/invites can reduce casual abuse in a
known group, but offline software cannot fully prevent Sybil attacks without
some trusted enrollment process.

## Synchronization and transports

### First milestone: explicit package exchange

Implement a versioned export/import package containing immutable report
payloads, origin signatures (if adopted), and a manifest. Import should:

- validate schema, sizes, timestamps, IDs, and signatures before writing
- deduplicate by `report_id` and be safe to repeat (idempotent)
- import atomically; reject malformed packages without partial updates
- preserve origin and add local receive/relay metadata
- retain conflicting observations instead of silently choosing a winner
- require an explicit user action before import or forwarding

Use QR codes only for a single report or a very small bundle. Use a file/share
sheet for larger bundles. Do not make QR the map-transfer mechanism.

### Later milestone: nearby sync

Add a transport interface selected by platform capability and package size:

- Bluetooth for small nearby report batches, if platform APIs permit it.
- Local Wi-Fi/hotspot for larger report bundles and map-region packages.
- Manual file transfer remains the fallback.

Pair devices explicitly (for example, scan a one-time pairing QR). Authenticate
the peer and, if needed, encrypt the transfer using established cryptographic
libraries/APIs; never implement custom cryptography. A signature identifies
the signing key but does not establish a real-world identity.

If synchronization uses a network listener, create a separate opt-in sync
surface with authentication, strict request limits, and a narrow API. Do not
change the UI server's loopback binding to `0.0.0.0`.

### Map-region packages

Only synchronize a map when a device needs a region it does not have or has
an older package. A map manifest should include region/bounds, source, extract
date, graph/schema version, checksum, and required OpenStreetMap attribution
and license information. Preserve reports separately from map versions; road
references may not match after a map update.

The current map builder/router is Warsaw-specific. Generalizing downloads and
routing to named regions is a prerequisite for useful map exchange outside
Warsaw. If no nearby device has the new region, the map must have been
downloaded or transferred before the internet outage.

## Persistence and migration

Prefer durable, transactional storage for reports and source assessments
(SQLite is already used elsewhere in the project). Keep raw reports
append-only; derive active closures and event summaries from them.

When migrating `road_closures.json`:

1. Preserve every still-active closure as a legacy report.
2. Mark its origin as unknown/local-legacy; do not assign it a trustworthy
   person or fabricate independent-source IDs.
3. Preserve its existing reported and expiry times where valid.
4. Write the new store atomically and retain a recoverable backup until
   migration verification succeeds.
5. Continue to show legacy reports as unverified.

Treat closure expiry as a type-specific policy, not a universal event lifetime.
Expired reports may remain in history but must not affect active routing or
current corroboration.

## Suggested implementation phases

### Phase 0 — settle protocol decisions

- Choose stable pseudonymous origin keys and pairing/bootstrap behavior.
- Decide report types, required fields, expiry policies, and correction rules.
- Choose package encoding, signing/encryption libraries, and size limits.
- Define how reports are grouped into events and how users assess outcomes.
- Document that independent keys are not proof of independent people.

### Phase 1 — report storage and legacy migration

- Add a report-store module and SQLite schema for reports, provenance,
  event links, and local source assessments.
- Add migration for existing closure JSON with rollback/recovery behavior.
- Keep existing routing behavior by deriving active road closures from
  unexpired reports.
- Add focused tests for atomic migration, expiry, corrections, and preserving
  multiple reports for the same road.

### Phase 2 — event aggregation and source history

- Add idempotent event/report association and one-contribution-per-origin
  aggregation.
- Add explicit confirmed/disproven/unknown assessments with audit history.
- Display source counts and sample sizes before adding any numeric score.
- Test repeated reports, relayed duplicates, conflicting reports, unknown
  outcomes, and small sample behavior.

### Phase 3 — export/import

- Add versioned package creation, validation, and atomic import.
- Preserve origin IDs/signatures; record local relay metadata separately.
- Add a UI flow for preview, consent, import result, and export.
- Test tampering, malformed/oversized packages, duplicate imports, clock skew,
  expired reports, and unknown schema versions.

### Phase 4 — nearby transport

- Measure real payload sizes and device support before choosing Bluetooth or
  local Wi-Fi/hotspot as the first automatic transport.
- Implement explicit pairing and transfer consent using the transport
  interface; keep file exchange available as fallback.
- Test that sync works with internet disabled and that the UI server remains
  loopback-only.

### Phase 5 — regional map packages

- Generalize the Warsaw-only map pipeline to explicit region packages.
- Add package manifests/checksums and a UI for selecting/importing missing
  regions.
- Test map-version mismatches and report-to-road matching without rewriting
  the original observation.

## Acceptance criteria

- Two devices can exchange reports with no internet; relaying a report does
  not change its ID, origin, or independent-source count.
- Importing the same package repeatedly has no additional effect.
- One origin cannot count multiple times for the same event.
- Unknown outcomes do not reduce source reliability.
- Conflicting or stale reports remain inspectable and are not represented as
  verified/current.
- Existing active-closure routing continues to work after migration.
- No unauthenticated network listener or cloud dependency is introduced.
- Tests cover malformed input, size limits, tampering, migration, expiry,
  deduplication, and trust-score edge cases.

## Explicit non-goals for the first version

- Real-world identity verification or a global reputation authority.
- Automatic background mesh routing or guaranteed delivery.
- Treating a source score as proof that an individual report is correct.
- Automatically changing the OSM base map from user reports.
- Full-map synchronization on every contact.
