# 11 — The Perception Contract

Status: implemented (`engine/observations.py`, `tools/ingest.py`) · Owner: ML + engineering
Schema: `obsidian.observations/1`

> Everything above this line is a model. Everything below it is arithmetic and policy. The
> boundary between them is where real integrations fail — and they fail the same way every time:
> bounding boxes in normalised coordinates, confidences as percentages, distances in millimetres, a
> timestamp that goes backwards, a zone id that does not exist. Each of those silently disables part
> of the product, and none of them raises anything a commissioning engineer would notice.
>
> So the contract is **enforced**, not documented. `tools/ingest.py validate` names the record and
> the field, because the person reading the message is standing on a ladder at 19:00.

---

## 1. Why a contract exists at all

Three consequences, in order of how much they cost if you skip the contract:

1. **The reasoning layer can be built and tested before any model exists.** `Track` takes readings;
   a scenario or a spreadsheet or a human annotator can produce them. This is how the precision
   logic in `docs/01` was written and debugged with no footage.
2. **Models can be replaced without touching policy.** Swapping detectors is an exporter change.
   Swapping rules is a config change. Neither one requires the other.
3. **An event can name its provenance.** Every stored event is tied to a `model_version` and a
   `ruleset_hash` (`docs/07` §3b). A stream without a model version is rejected, because an event
   that cannot say which model produced it cannot be defended in a dispute six months later.

---

## 2. Format

JSONL: one JSON object per line, UTF-8, no trailing commas. One line per camera tick. Blank lines and
lines starting with `#` are ignored, so a stream can be commented during commissioning.

### 2.1 Header (recommended; required for provenance)

```json
{"type": "header", "schema": "obsidian.observations/1",
 "site_id": "site-riverside-phase2", "model_version": "yolo11m+ppe-v3",
 "ruleset": "config/rules/mvp.yaml", "produced_by": "edge-01 / pipeline 2.4.1",
 "cameras": {"cam-01": {"sigma_m": 0.21, "resolution": "2688x1520"},
             "cam-02": {"sigma_m": 0.6,  "resolution": "1920x1080"},
             "cam-03": {"sigma_m": null, "resolution": "1280x720"}}}
```

`model_version` is mandatory — `validate` and `run` both refuse a stream that cannot name the model
that produced it. `sigma_m` is the **measured** calibration error from `tools/calibrate.py`
(`docs/09` §5), not an estimate.

### 2.2 Frame

```json
{"type": "frame", "camera_id": "cam-01", "ts": 32463.8, "scene_ok": true,
 "tracks": [
   {"track_id": "w1",
    "bbox": [430.0, 510.0, 502.2, 700.0],
    "person_confidence": 0.94,
    "occlusion": 0.05, "blur": 180.0, "lux": 900.0,
    "truncated": false, "torso_upright": 1.0,
    "zones": ["z-l3-north-edge"],
    "edge_distance_m": 1.2, "world_sigma_m": 0.35,
    "attributes": {
      "helmet": {"state": "non_compliant", "confidence": 0.91, "part_px": 26.0, "visible": true}
    }}]}
```

| Field | Units | Notes |
|---|---|---|
| `ts` | seconds, float | **monotonic per camera**; cameras may interleave freely |
| `bbox` | **pixels** | `[x1, y1, x2, y2]`, origin top-left, x2>x1, y2>y1 |
| `occlusion` | fraction 0–1 | estimated fraction of the person hidden |
| `blur` | variance-of-Laplacian proxy | higher is sharper; the envelope thresholds are tuned to this |
| `lux` | proxy | any consistent scale works as long as it is the same across the site |
| `torso_upright` | 0–1 | 1.0 upright, 0.0 horizontal; used only by `person.down` |
| `zones` | ids | **must match `config/site/*.yaml` exactly** |
| `edge_distance_m` | **metres** | ground-plane distance to the nearest leading edge |
| `world_sigma_m` | **metres** | error for *this* measurement; travels with the distance |
| `attributes.*.state` | enum | `compliant` \| `non_compliant` \| `unknown` |
| `attributes.*.confidence` | fraction 0–1 | not a percentage |
| `attributes.*.part_px` | pixels | size of the region actually classified (head, torso, hand) |

Attributes the reasoning layer knows: `helmet`, `vest`, `harness`, `glasses`, `gloves`. Anything else
is rejected — an attribute with no observability envelope can never be asserted, and accepting it
silently would let an integrator believe a detection is live when it is not. Adding one is a change
to `engine/compliance.py` (`docs/03` §2), not to an exporter.

---

## 3. The seven checks that catch real integrations

Each of these has caused a lost week somewhere. `validate` reports all of them per record, with the
path (`attributes.helmet.confidence`) rather than just the line number.

| # | Check | What it catches |
|---|---|---|
| 1 | **Normalised bbox** — all coordinates ≤ 1.0 | the training framework's export format |
| 2 | **Confidence outside 0–1** | a UI that wanted percentages |
| 3 | **`edge_distance_m` > 100** | a CAD drawing in millimetres |
| 4 | **Timestamp going backwards** per camera | a decoder that dropped frames and kept stale timestamps |
| 5 | **Unknown zone id** | a typo that disables every zone rule on that camera, silently |
| 6 | **Unknown attribute** | a detector whose output nothing consumes |
| 7 | **Duplicate `track_id` in one frame** | an exporter merging two subjects, or emitting a subject twice |

Check 4 deserves a note: the engine's persistence windows assume monotonic time. A backwards step
does not crash anything — it makes a sustained condition look intermittent, so the rule never
confirms, and the camera looks quiet. Silent under-detection is the worst failure mode in this
product, so it is an outright rejection.

Check 5 deserves another: an unmatched zone id means the rule evaluates `track.in_zone` as false for
ever. The site looks covered, the dashboard looks green, and nothing fires. This is why zone ids are
validated against the site file rather than trusted.

---

## 4. Using it

```bash
# 1. Validate before you debug anything else.
python3 tools/ingest.py validate stream.jsonl --site config/site/example-site.yaml

# 2. Run it through the engine, with or without persistence.
python3 tools/ingest.py run stream.jsonl --store out/ingest.db

# 3. There is a sample to test an exporter against.
python3 tools/ingest.py sample --frames 0 --out out/observations.jsonl
```

`run` prints the events, the severity split, the abstention breakdown and per-camera coverage. With
`--store` it also writes the run, events, audit chain and coverage, so `tools/report.py` and
`tools/triage.py` work on real data with no code changes.

Exit codes: `0` ok, `1` invalid stream, `2` configuration or input problem. That is deliberate — a
commissioning script can tell "the stream is malformed" from "the site file is wrong".

---

## 5. What the perception layer must **not** do

The contract is narrow on purpose. Rejected because they belong on the other side of the line:

- **Deciding compliance.** Emit `state` and `confidence`; the envelope and three-valued logic decide
  whether that is assertable (`docs/03` §2). A model that pre-filters on a threshold of its own makes
  the abstention statistics unknowable.
- **Deciding persistence.** No "confirmed" flags. The engine owns time.
- **Deciding severity.** Severity comes from the rule and the zone (`docs/01` §5.3), never from
  confidence.
- **Emitting identity.** No face embeddings, no re-identification keys, no names. `track_id` is
  camera-local and may be recycled between shifts (`docs/05`).
- **Emitting free text as a field.** `note` is for diagnostics, not for logic.
- **Guessing `unknown`.** If the region cannot be assessed, send `state: "unknown"`. Sending
  `non_compliant` with a low confidence does not express the same thing: one is a claim, the other is
  an admission, and only one of them is honest.

---

## 6. Clock and calibration handoff

Two things that are not in the frame and must be right:

**Clock.** `ts` must be the capture time, not the processing time. If an edge node buffers, the
buffered frames carry their original capture timestamps and may arrive out of order *between*
cameras — that is legal. Within a camera, order is assumed. NTP drift between the camera and the
event store shows up as an event whose evidence clip does not contain the incident, which is the
single most embarrassing failure in a pilot review.

**Calibration.** `sigma_m` in the header comes from `tools/calibrate.py` and is a property of the
mount, not of the tick. If a frame also carries `calibration_sigma_m` and the two disagree, the
header wins and a warning is raised — two sources of truth is how one camera asserts distances and
another with the same optics abstains. Re-aiming a camera invalidates its calibration and must
trigger a re-survey (`docs/09` §7).

---

## 7. Versioning

`schema` is `obsidian.observations/<major>`; this build reads major `1` and rejects anything else
with the supported version in the message. Additive fields do not bump the major: unknown keys are
ignored, so an exporter may ship ahead of the engine. Removing or reinterpreting a field does bump it,
because that is the change that silently corrupts history.

The engine records the `model_version` and a `ruleset_hash` on every run (`engine/store.py`), so the
question *"which model, under which policy, produced this alert"* is answerable from the database
alone. Verify it with `python3 tools/obsidian.py store out/ingest.db`.

---

## 8. Integration checklist

- [ ] Exporter emits a header with `schema`, `model_version`, and per-camera `sigma_m`
- [ ] Bounding boxes in pixels, verified against one real frame by hand
- [ ] Confidences are fractions
- [ ] Distances in metres, with `world_sigma_m` alongside every `edge_distance_m`
- [ ] `zones` come from the site file, not from a hard-coded list in the model repo
- [ ] `ts` is capture time; NTP configured on camera and edge node, drift monitored
- [ ] `validate` passes with zero warnings on a full shift of real data
- [ ] `unknown` is emitted rather than a low-confidence guess
- [ ] The stream is retained long enough to re-run a week of events after a model change
