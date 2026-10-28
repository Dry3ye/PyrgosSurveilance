# 01 — System Design

Status: Phase 0 baseline · Owner: architecture · Last reviewed: 2026-10-28

---

## 1. Purpose and scope

Design a system that watches existing construction-site cameras and puts a **verifiable,
reviewable alert** in front of a supervisor within seconds of a hazardous condition appearing —
early enough that the condition can be corrected before it becomes an injury.

**In scope (this design):** multi-camera ingest, on-site inference, event reasoning, alerting,
evidence capture, dashboards, reporting, model lifecycle, the privacy architecture, and the pilot
evaluation design.

**Explicitly out of scope:** autonomous intervention or machine control, wearable sensor fusion,
3D reconstruction / digital twins, face recognition or worker identification, automatic
disciplinary action, legal determination of fault or fine generation.

The scope boundary matters more than it looks. "Automatic fine generation" and "identify the
worker" are the two features that would convert a safety aid into a legal and industrial-relations
problem, and both are cheap to add later if a customer demands them. Neither should be in the
architecture from day one.

---

## 2. Design principles

These are the load-bearing constraints. Everything downstream follows from them.

**P1 — Precision is the product.** In safety CV, a missed detection is a lost opportunity; a false
alarm is an active cost, because it teaches supervisors to ignore the channel. Published field work
shows why this is the central engineering problem: a standalone detector produced an **18.6% false
alarm rate** on real construction footage, and a hybrid detector + reasoning pipeline cut that to
**4.1% while retaining 89.2% detection rate** [R25]. The reasoning layer, not the detector, is
where the product lives.

**P2 — Never convert uncertainty into an accusation.** Every compliance judgement carries three
states: `compliant`, `non_compliant`, `unknown`. Only `non_compliant` can raise an alert. A person
who is 40 px tall, half-occluded by a rebar bundle, at dusk is `unknown` — not a violation.
`unknown` events are logged for model improvement, never shown as alerts. This single rule removes
the largest class of field false positives.

**P3 — Geometry beats pixels.** "Worker is near the excavator" in image space is meaningless: two
objects can be adjacent on screen and 15 m apart on the ground, or far apart on screen and 1 m
apart. Metric reasoning requires a site plan, a per-camera homography, and an honest error model
(research reports monocular ground-plane distance errors of ~0.33–0.9 m, growing roughly
quadratically with range [R24][R26]). Rules therefore threshold on *probability of being within X
metres*, not on a distance number, and treat over- and under-estimation asymmetrically.

**P4 — Alerts must survive the network.** Construction sites lose uplink regularly. Inference,
rule evaluation, alert fan-out (local siren, LAN dashboard, radio bridge) and evidence buffering
all run on the edge node. The cloud is for aggregation, reporting, and model distribution — never
on the critical path of an alert.

**P5 — Anonymous by architecture.** Tracks are ephemeral, camera-local, and not linked across
cameras by default. There is no face embedding, no gait signature, no badge fusion. A supervisor
can see that *someone* is at the leading edge on camera 7; the system cannot say who. This is a
deliberate capability limit: it removes the profiling capability that would make the system a
high-risk AI system by default, and it removes any biometric-identifier processing. It is the single
highest-leverage compliance decision in the design (see `05-privacy-and-compliance.md` §3).

**P6 — The audit trail cuts both ways.** A system that records a hazard and records that nobody
responded is worse than no system: it manufactures evidence of an unremedied hazard. Therefore
*every alert requires a recorded disposition* (acknowledge → action → close, or dismiss with a
reason code). Unacknowledged alerts escalate. This is a functional requirement, not a UX nicety.

**P7 — Assume the scene changes.** Scaffolding comes down, cameras get knocked, hoarding is
erected, a new crane arrives. Model and calibration drift are the normal case on a construction
site, not the exception. Coverage-gap and scene-change detection are first-class features.

---

## 3. System context

```
INPUT  IP cameras (ONVIF S/T) ──RTSP──► MediaMTX ingest ──WebRTC──► viewers
                                                     │ frames
EDGE                                                 ▼
       ┌─────────────────────────────────────────────────────────────┐
       │ decode (hardware)                                           │
       │   → gate detector @ 2–5 fps  (every frame, every camera)    │
       │   → escalate: crops, pose, segmentation (where needed)      │
       │   → tracker → scene graph + geometry against the site plan  │
       │   → rule engine → temporal confirmation → event             │
       │   → evidence ring buffer (10 s pre / 5 s post)              │
       └────────────┬───────────────────────────────┬────────────────┘
                    │                               │
                    │ local alert fan-out           │ store-and-forward
                    │ LAN UI · siren · radio · SMS  │ TLS/mTLS, idempotent
                    │                               ▼
                                                   ┌─────────────────────────────────────────────────────────────┐
                                                   │ ingest API → event store → object store (clips)             │
                                                   │ notification service (push, chat, SMS, webhook)             │
                                                   │ web dashboard · reporting · exports                         │
                                                   │ feedback + labelling queue → training pipeline              │
                                                   │ config/zone sync · model registry · device mgmt             │
                                                   │ signed model bundles · immutable audit log                  │
                                                   └─────────────────────────────────────────────────────────────┘

         Left branch is the critical path: alerts arrive with the uplink down.
         Right branch is everything that can be eventually consistent.
```

Two planes, deliberately separated: a **data plane** that must work at 3 a.m. with no internet,
and a **control plane** that can be cloud-hosted, multi-tenant, and eventually serve many sites.

---

## 4. Edge node

### 4.1 Pipeline stages

| Stage | Function | Notes |
|---|---|---|
| Ingest | Pull RTSP, normalise to a fixed internal format, timestamp | MediaMTX as the stream hub; it re-publishes to WebRTC for browser viewing without re-encoding, and provides a single place to handle reconnects [R23] |
| Decode | Hardware decode (NVDEC / VAAPI / NVDEC on Jetson) | Software decode caps you at 2–4 streams; hardware decode is the difference between 4 and 12+ cameras per box |
| Gate | Cheap low-resolution person detection at 2–5 fps | Decides whether the frame is "interesting". Runs on every camera, always |
| Escalate | Full-resolution person crops + targeted second-stage models | Only when a person exists and the zone's risk class warrants it |
| Track | Multi-object tracking with stable IDs, track lifetime, trajectory history | ByteTrack-class tracker; IDs are camera-local and expire |
| Attribute | Person-centric multi-label PPE classifier on crops | This is the crucial refactor — see §4.3 |
| Geometry | Map detections to site-plan coordinates; compute zones, distances, edges | Per-camera homography + error band |
| Reason | Rule engine over the scene graph | Produces candidate events |
| Confirm | Temporal persistence, hysteresis, cooldown, dedupe | Produces alerts |
| Evidence | Encode 10 s pre / 5 s post clip, snapshot with annotation overlay | Ring buffer in RAM; written only on event |
| Publish | Local fan-out + queue for central plane | Signed, retried, idempotent |

### 4.2 Compute budget — the honest arithmetic

The naive design (run full-frame detection at 25 fps on every stream) does not fit on affordable
edge hardware. The gate/escalate split is what makes 12–20 cameras per node realistic.

A worked example, to be replaced by a benchmark on the actual hardware:

- Gate: 1080p frame → letterbox to 640 px → YOLO26n/s-class detector at 5 fps.
  At ~8–12 ms per inference on a Jetson Orin NX-class GPU, batched across 12 streams, the gate
  costs roughly 0.5–0.8 of a GPU's capacity.
- Escalate: for each person track in a high-stakes zone, one crop → person-centric classifier.
  At 5 fps × 12 streams × ~2 persons average, that is ~120 crop inferences/s — the dominant cost,
  and the reason to keep the classifier small and crop resolution bounded (e.g. 256×384).
- Pose: only for behaviour rules (ladder, person-down, climbing), and only on escalated tracks.

The practical consequence: **detection frame rate is a product decision, not just a perf knob.**
3–5 fps is enough to catch a 4-second dwell condition; it is not enough to catch a worker
slipping. Anything requiring sub-second dynamics must be a separate trigger strategy.

### 4.3 Person-centric classification, not object soup

The instinct is to train one detector with classes `person, helmet, no-helmet, vest, no-vest,
harness, lanyard, …`. This is the wrong architecture, for four reasons:

1. **Small objects.** A helmet on a worker 25 m from the camera is ~15 px. Whole-frame detection at
   640 px cannot resolve it. A crop of the person, upscaled, can.
2. **Absence is not an object.** "No helmet" is not a thing in the world. Models trained to detect
   its absence learn background and shadow priors. Detecting *presence* of PPE on a located person
   and applying three-valued logic (§5.2) is far more stable — and per-crop multi-label PPE
   classification has been reported with AP ≈ 0.89–0.99 for helmet, vest and boots under
   calibration [R27b].
3. **Class explosion.** Each new PPE item multiplies annotation and evaluation work. Attributes on a
   person are additive; object classes are combinatorial.
4. **Interpretability.** "Person 12, attributes: helmet=absent(0.93), vest=present(0.88),
   harness=unknown" is auditable by a safety officer. A bag of 40 overlapping boxes is not.

### 4.4 Camera onboarding ("commissioning")

Each camera requires a repeatable, mostly-manual setup step. This is where most deployments fail
quietly, so it is specified as a product surface rather than a script:

1. **Discovery**: ONVIF WS-Discovery where available; RTSP URL otherwise. Record resolution, fps,
   codec, IR/night mode, PTZ capability.
2. **Purpose & coverage record** (also a POPIA/GDPR requirement — each camera must have a documented
   purpose, see `05-privacy-and-compliance.md` §5).
3. **Homography**: operator picks ≥4 ground control points against a site plan. Residual error is
   computed and displayed. If residual is large, the camera is flagged as *screening-grade only*
   (zone rules, no metric distance rules).
4. **Zone authoring**: polygons on the site plan — exclusion zones, leading edges, PPE-mandatory
   zones, egress paths, "no-go" areas, plus per-zone rule bindings and schedules.
5. **Observability envelope**: the system measures the pixel height of a calibration reference at
   several ranges and derives the maximum useful detection range for the PPE classifier. Beyond
   it, the camera reports `unknown` rather than `non_compliant`.
6. **Shadow period**: 72 h with alerts muted; the operator reviews the candidate stream and tunes
   thresholds before go-live. Non-negotiable — going live straight from commissioning is how you
   burn a supervisor's trust in the first afternoon.

---

## 5. Reasoning layer

### 5.1 Scene graph

Per frame, the edge builds a compact scene graph:

```
Frame(camera_id, ts_capture, ts_edge_mono)
  └─ Track(id, bbox, velocity, age, history[])
       ├─ person_conf, pose(optional)
       ├─ attributes{helmet: state, vest: state, harness: state, …}
       ├─ observability(pixel_height, occlusion, blur, lux, truncation)
       ├─ world_pos(x, y, σ)        # only if homography valid
       └─ zones[]                    # membership + dwell time per zone
  └─ Objects(class, bbox, track_id?)   # equipment, loads, ladders, rails, debris
  └─ SceneHealth(calibration_residual, visible_fraction, lighting, tamper_flag)
```

`σ` is a real number: the estimated positional uncertainty, propagated from calibration residual,
pixel height, and range. Rules consume `σ`; a rule whose threshold is inside the error band
degrades to `unknown`.

### 5.2 Three-valued compliance logic

For each (track, requirement) pair:

| Input | Result |
|---|---|
| PPE positively detected, confidence ≥ τ_present | `compliant` |
| PPE region fully visible, resolvable, and confidently absent | `non_compliant` |
| Occluded / truncated / below resolvable size / low light / calibration invalid / model OOD | `unknown` |

The formal gate is a **visibility predicate** that must be satisfied before an absence can be
asserted: the PPE region's pixel extent ≥ `min_px`, estimated occlusion ≤ `max_occ`, local contrast
and sharpness above thresholds, and the person's track age ≥ `min_age` frames. If any fails →
`unknown`, and the observation is written to the training queue instead of the alert queue.

This is the mechanism that turns the 18.6% → 4.1% false-alarm result into an engineering discipline.

### 5.3 Rule specification

Rules are declarative, versioned data — not code — so that a safety manager can review them and a
site can be reconfigured without a release.

An earlier draft of this document showed a general condition tree (nested `all:` / `not:`). The
reference implementation deliberately narrowed that to a **typed predicate set**: a flat, validated
schema per rule kind. The reasons are practical:

- a condition tree needs an expression grammar, a sandbox, and a test discipline of its own;
- a flat schema can be *validated at load time* — "a `ppe_absent` rule without an `attribute` can
  never fire" becomes a startup error rather than a silent no-op discovered three months later;
- reviewers can diff it, and a safety manager can read it without a manual.

```yaml
- id: ppe.helmet.absent_in_zone
  version: 1
  kind: ppe_absent                    # ppe_absent | zone_intrusion | edge_proximity | person_down
  severity: P2
  basis: standard                     # standard | site_policy | system  (drives alert wording)
  zone_class: head_protection_required
  attribute: helmet
  require_upright: true
  persistence_s: 4.0                  # condition must hold this long
  min_frames: 8                       # ...and be seen on this many frames
  max_gap_s: 0.6                      # a longer gap breaks the run
  cooldown_s: 600                     # one alert per sustained condition
  escalate_after_s: 300
  evidence_pre_s: 10
  evidence_post_s: 5
  description: Head protection not observed in a zone that requires it
  notes: "1926.100(a) ..."
```

The observability envelope (`min_person_px`, `min_part_px`, `max_occlusion`, blur, lux) is **not** a
per-rule field: it lives with the attribute (see `03-ml-and-data-strategy.md` §2), because the
question "can a 60-pixel head be assessed?" has one answer per attribute, not one per rule. Duplicating
it per rule is how inconsistent thresholds get shipped.

Rule authoring rules:

- **Every rule requires persistence.** Single-frame violations are noise. Typical 2–6 s for
  environmental conditions, 0.5–2 s for imminent-danger conditions. A P1 rule with a long window is
  a configuration error, except for `person_down`, whose signal is inherently slow.
- **One rule per condition.** Two rules over the same predicate at different thresholds produce a
  duplicate alert for one situation; urgency should escalate over time via the acknowledge SLA, not
  by adding rules. (This is why the MVP has a single edge-proximity rule rather than 1.5 m and 0.6 m
  tiers — the second was unsupportable against a ±0.35 m calibration anyway.)
- **Hysteresis** on both entry and exit, so a tracker ID flicker does not create a second alert, and a
  brief occlusion freezes the timer instead of forgiving the condition.
- **Cooldown per (rule, subject, zone)**: one alert per sustained condition, not per frame. A worker
  without a helmet for 20 minutes is *one* alert with a duration, not 240 alerts.
- **Suppression windows** for known conditions ("concrete pour on level 2, 06:00–14:00, vest rule
  suspended") — audited, time-boxed, with an approver recorded. This is how you survive real site
  operations without switching the system off.
- **Severity is a property of the rule and the zone**, not of the detector confidence.
- **Metric rules declare their calibration requirement** (`max_sigma_m`). If the camera cannot meet
  it, the rule reports `calibration_too_coarse` instead of firing unreliably or silently never firing.

### 5.4 Event lifecycle

```
candidate ──confirm──► alert ──deliver──► acknowledged ──► action_taken ──► closed
   │                     │                     │
   └─discard (low conf)  └─expire (dedupe)     └─escalated
                                               └─dismissed(reason_code)
```

Each transition is appended to an immutable audit log with actor, timestamp, and optional note.
`dismissed(reason_code)` requires choosing from a fixed taxonomy — `false_positive_occlusion`,
`false_positive_lighting`, `false_positive_zone_polygon`, `legitimate_exception`,
`already_corrected`, `duplicate`, `other` — because that taxonomy *is* the training signal
(§`03-ml-and-data-strategy.md` §7).

### 5.5 Latency budget

Target: **p95 detection-to-notification < 8 s**; imminent-danger class < 4 s.

| Stage | Budget |
|---|---|
| Capture → edge decode | 0.3–1.0 s (camera keyframe interval dominates) |
| Gate detection (next 5 fps tick) | ≤ 0.2 s |
| Escalation + attributes + pose | ≤ 0.3 s |
| Persistence window | 2–4 s (deliberate — this is the precision tax) |
| Rule eval → event → local fan-out | ≤ 0.3 s |
| Push/notification delivery | 0.5–2.0 s |

Note the honest tension: **persistence windows buy precision and cost latency.** For the
imminent-danger tier (person under a suspended load, person down) the window must be ≤0.5 s and
precision must be bought elsewhere — larger models, multi-frame voting, and accepting a higher
false-alarm rate on a channel people are trained to forgive (a siren they hear once a week, not a
push notification they read 40 times a day).

---

## 6. Alerting and escalation

### 6.1 Severity tiers and channels

| Tier | Meaning | Examples | Channels | Ack SLA |
|---|---|---|---|---|
| **P1** | Person in immediate danger | Worker under suspended load; person-down/no-motion; worker in excavator swing radius while machine is moving | Local siren/beacon, radio, push with sound, dashboard takeover | 60 s |
| **P2** | Active violation, correctable | No hard hat in mandatory zone; no harness at leading edge; ladder misuse | Push, dashboard, SMS | 5 min |
| **P3** | Condition / precursor | Blocked egress, missing barricade, housekeeping in walkway | Queue / daily digest, dashboard task list | End of shift |

Routing by rule + zone + shift roster. Escalation is a chain: zone supervisor → site safety officer
→ project manager, with each step's timeout recorded.

### 6.2 Alert content

Every alert carries: still frame with annotation overlay, 15 s clip (10 pre / 5 post), rule ID and
version, human-readable description that states *what was observed* not *what was concluded*,
confidence, observability score, camera, zone, site-plan mini-map with position, timestamp in local
time and UTC, and the model version.

**Claim language is a compliance feature.** The alert says *"Person observed at leading edge, level 3
north, no guardrail detected, 12 s"* — never *"OSHA violation: 1926.501(b)(1)"*. The system produces
observations; a competent person determines whether a standard was violated. This distinction
protects the customer in an inspection and protects the vendor in a liability dispute, and it must
be enforced in the UI copy, the API field names, and the exports.

### 6.3 Alert volume budget

Operational load is a design constraint with a number: **≤ 5 P1/P2 alerts per camera per shift**,
≤ 20 per site per shift, reviewed weekly. Exceeding it is treated as a defect, not a success metric.
A site generating 300 alerts a day has an unconfigured system, not a productive one.

### 6.4 Integrations

- **Outbound webhooks** (signed): event created, acknowledged, closed.
- **Chat**: Slack / Teams / WhatsApp Business; message = image + one-line description + deep link.
- **SMS / voice**: via on-site GSM modem or provider API, for P1 when data is down.
- **Safety management systems**: Procore, Autodesk Construction Cloud, SafetyCulture, Intelex —
  push as observation records with evidence attached, never as auto-created incidents.
- **Radio/PA bridge** (optional): TTS announcement on a specified channel; must be rate-limited and
  never used for identification.

---

## 7. Configuration, tenancy, and access

- **Hierarchy**: Organisation → Project → Site → Zone → Camera. Models and rules can be inherited
  and overridden at each level; overrides are diffed and audited.
- **Roles**: Viewer, Supervisor (ack/close in their zones), Safety Officer (all zones, config
  changes), Site Admin (cameras, zones, calibration), Org Admin (users, retention, integrations),
  Auditor (read-only + audit log), ML Engineer (feedback queue, no live video).
- **Separation of concerns**: the people who tune thresholds should not be the people whose
  performance is measured by alert volume. Both are usually the safety manager, which is a known
  conflict — mitigate with the audit log and periodic threshold review by a second party.
- Access to raw video is a distinct permission from access to events. Most users never see raw
  video; they see event clips. Default retention for raw continuous video: **none** (see
  `05-privacy-and-compliance.md` §5.4).

---

## 8. Dashboards and reporting

**Live operations board.** Camera wall with WebRTC (sub-second) feeds; alert stream ordered by
severity and age; site-plan heat overlay of active tracks (no identities); coverage-gap banner.

**Event history.** Filter by site/zone/rule/severity/status/date; every row links to evidence and
to the full audit trail; bulk export (CSV/PDF) with the observation-not-violation framing intact.

**Analytics — leading indicators, not just counts.** The reason to build this system is that
exposure is measurable *before* it becomes an injury; OSHA's own guidance distinguishes leading
from lagging indicators and recommends using leading indicators to drive change [R11]. So:

| Metric | Definition | Why it matters |
|---|---|---|
| PPE compliance rate | compliant / (compliant + non_compliant) per zone/shift, with `unknown` excluded and reported separately | Trends on exposure, not on incidents |
| High-risk exposure minutes | Track-minutes inside high-risk zones, normalised per 100 worker-hours | The closest available proxy for "how much risk was actually taken today" |
| Hazard dwell time | Median time a hazard condition persists before correction | Measures the *response system*, not just detection |
| Alerts per camera-shift, by rule | Operational load and rule hygiene | Catches unconfigured rules early |
| Time to acknowledge / time to close | Alert lifecycle | Supervisor adoption proxy |
| Coverage integrity | % camera-hours with valid calibration and no tamper flag | Prevents silent blindness |

**Compliance report.** Per period, per site: observations by rule, by zone, by shift, with closure
status and evidence links. Explicitly labelled *"observations for internal review — not a
determination of regulatory compliance."* Not an OSHA 300 log and must never be presented as one;
the 300/301 recordkeeping path is human, event-driven, and governed by 29 CFR 1904 [R10].

---

## 9. Non-functional requirements

| Requirement | Target | Measurement |
|---|---|---|
| Alert latency | p95 < 8 s; P1 < 4 s | Instrumented timestamps at every stage |
| Camera availability | ≥ 99% camera-hours with valid analysis | Heartbeat + frame-arrival monitor per camera |
| Coverage-gap detection | 100% of outages > 30 s surfaced in UI | Synthetic fault injection |
| Uplink outage tolerance | ≥ 72 h full operation, alerts local | Airgap test |
| Event durability | No loss of a delivered alert; at-least-once with idempotency keys | Chaos test on uplink |
| Edge failover | Node restart < 60 s; rules and state restored | Kill -9 test |
| Concurrent viewers | 20 WebRTC viewers per site without degrading inference | Load test |
| Scale | 200 cameras / 20 sites per central deployment (v1) | Capacity plan |
| Model rollback | < 15 min to previous signed model version | Registry test |
| Data retention | Configurable; raw none by default; clips 90 d default; audit log 7 y | Policy engine |

**Graceful degradation.** If GPU load exceeds capacity, the node sheds gracefully in a fixed
priority order: drop pose → reduce escalation fps → pause P3 rules → pause P2 rules in low-risk
zones → alert loudly. It must never silently drop P1. Load-shedding events are themselves events.

**Coverage gaps are alerts.** A camera that stops delivering frames is a safety event, because the
site now believes it is covered and is not. Gaps are shown as a persistent banner and counted in the
weekly safety report.

---

## 10. Deployment options

| Model | When | Trade-off |
|---|---|---|
| **Edge-only** | Single site, poor connectivity, strict data residency | No cross-site analytics; you own device management |
| **Edge + central control plane** (recommended default) | Most customers | Needs a working uplink for reporting only; alerts unaffected |
| **Central video, central inference** | Only where video never leaves a controlled network path and bandwidth is plentiful | Bandwidth, latency, and privacy exposure all worse; usually the wrong answer for construction |
| **Hybrid with burst** | Central re-scoring of edge-escalated uncertain events by a larger model | +complexity; useful later for hard cases |

Hardware guidance (verify prices at procurement time):

- Jetson Orin NX 16 GB class: ~8–12 cameras with gate/escalate split; 10–25 W typical. [R21]
- Jetson AGX Orin 32/64 GB class: ~16–24 cameras, or fewer cameras with pose + segmentation.
- x86 + consumer/prosumer GPU: best per-camera cost in a site cabin with mains power; needs
  thermal and dust enclosure and a UPS.
- Do **not** standardise on a managed vision appliance. AWS Panorama stopped accepting new
  customers in May 2025 and ceased functioning 31 May 2026; Google deprecated Vertex AI Vision in
  2026. Both left customers rewriting applications and replacing hardware [R37]. Build on portable
  runtimes: GStreamer/DeepStream, TensorRT/ONNX Runtime, Triton, containers, and your own signed
  model distribution.

Every edge node needs: UPS (site power is dirty), industrial enclosure rated for dust, a watchdog,
out-of-band access for support, and a documented physical security story (the box holds video).

---

## 11. Cost model (planning estimates — validate before quoting)

Assumptions: 12-camera pilot site, 2 edge nodes, 90-day clip retention, 20 sites at scale.

| Item | Pilot (1 site) | Scale (20 sites) |
|---|---|---|
| Cameras | Existing (assume 0 capex) | Existing |
| Edge nodes (hardware + enclosure + UPS) | $3k–6k | $60k–120k capex |
| Installation / commissioning labour | $4k–8k | $80k–160k |
| Central cloud (events, clips, compute for retraining) | $300–700 /mo | $3k–6k /mo |
| Annotation & evaluation (ongoing) | $2k–5k /month | $8k–15k /month |
| Support & field ops | 0.25 FTE | 2–3 FTE |
| Engineering team (build) | — | 6–8 FTE for 12 months |

Reference point for pricing sanity: the commercial market for construction safety CV is commonly
quoted around **$50–200 per worker per month**, or per-camera SaaS pricing in the low hundreds
[Rm]. A 12-camera, 150-worker site therefore sits in the $1k–5k/month band. Do not model a
10-camera site as a $50k/year purchase — the buyer will compare it to a safety coordinator's salary.

The dominant lifetime cost is **not** hardware. It is annotation, threshold tuning per site, and
support. Any business model that assumes a fixed model works unchanged across sites will be
unprofitable by month nine.

---

## 12. Phase 0 remaining work (6 weeks)

| # | Item | Owner | Output |
|---|---|---|---|
| 1 | Camera audit on candidate pilot site: count, model, resolution, fps, placement, fields of view, lighting, network path, power | Field ops + safety | Camera register with per-camera feasibility grade |
| 2 | Detection shortlist sign-off against `02-detection-catalogue.md` | Product + safety | Agreed MVP rule set (target: 6–8 rules) |
| 3 | Labelling pilot: 2,000 frames from pilot site, co-annotated by a safety professional and an annotator, to measure inter-annotator agreement per class | ML | Agreement table; classes with κ < 0.6 are deferred |
| 4 | Ground-truth capture: 40 camera-hours of stratified footage + independent human coding of all events | ML + safety | Recall baseline protocol |
| 5 | DPIA / POPIA assessment + worker consultation plan | Legal + HR | Signed-off DPIA, notice text, works-council/union engagement plan |
| 6 | Hardware benchmark on target node with the intended model stack | Engineering | Cameras/node, latency table, load-shed thresholds |
| 7 | Pilot agreement: who receives alerts, what they are required to do, what "success" means, what happens to findings | Commercial + customer | Signed pilot protocol |

Items 3 and 4 are the ones teams skip and regret. Without inter-annotator agreement data, you
cannot tell whether a model is wrong or the ground truth is.

---

## 13. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| False-positive flood destroys supervisor trust in week 1 | High | Fatal to program | 72 h shadow mode; precision gates per rule; alert-volume budget; dismissal taxonomy |
| Model performance collapses outdoors in dust/rain/glare | High | High | Observability scoring; per-camera envelopes; domain adaptation; honest "unknown" |
| Camera moves / scene changes silently | Certain over time | High | Scene-change detection; calibration residual monitoring; scheduled re-verification |
| System records hazards nobody fixes | Medium | Severe (legal + ethical) | Mandatory disposition + escalation; unacknowledged-alert reporting |
| Privacy/regulatory challenge (works council, union, DPA) | Medium | Severe | Anonymous-by-architecture; DPIA; consultation before go-live, not after |
| Injuries don't move in the pilot → program cancelled | High | High | Pre-agree leading indicators as the primary metric; explain statistical power up front |
| Vendor/platform lock-in on edge runtime | Medium | Medium | Portable runtimes; ONNX as the interchange format; no appliance dependence |
| Over-reliance / risk compensation by workers | Medium | Medium | Training; explicit "assists, does not replace" framing; keep human inspection |
| Footage becomes discoverable in litigation | Medium | High | Retention minimisation; no continuous recording by default; documented legal-hold procedure |
| Buyer expects worker-level accountability | High | Medium | Product positioning up front: zone-and-condition analytics, not people analytics |

---

## 14. Resolved open questions

The brief left six questions open. Recommended answers, with what would change them:

**1. Deployment model — edge, cloud, or hybrid?**
**Edge-first with a central control plane.** Inference and alerting on site; events and clips
forwarded when connectivity allows. Rationale: alert latency must not depend on a 4G link,
construction uplinks are unreliable, and keeping raw video local is the cheapest privacy control
available. *Changes if:* the customer mandates centralised video for corporate security policy, or
sites have gigabit fibre and a privacy posture that permits central video.

**2. Existing camera infrastructure and coverage quality?**
Unknown — this is the single largest open technical risk and must be closed in week 1–2 of Phase 0
by the camera audit. Expect a mixed estate: a few good 4 MP cameras at useful angles, several
wide-angle cameras mounted too high for PPE resolution, and PTZ cameras that are usually pointing
somewhere unhelpful. Plan for ~40–60% of an existing estate being usable for PPE-class detection,
with the rest usable for zone/condition rules only.

**3. Must-have vs nice-to-have for v1?**
Must-have (MVP): PPE absence in mandatory zones (helmet; vest as site policy), exclusion-zone
intrusion, leading-edge proximity, person-down/no-motion, blocked egress, coverage-gap detection.
Nice-to-have (Phase 2): harness/lanyard, under-suspended-load, metric equipment proximity, ladder
misuse, scaffold guardrail gaps. Research (Phase 3): housekeeping quality, behaviour sequences,
trajectory-based near-miss prediction. Full reasoning in `02-detection-catalogue.md`.

**4. Alert channels and escalation?**
P1: local siren + radio + push, 60 s ack SLA. P2: push/dashboard/SMS, 5 min. P3: queue/digest.
Escalation chain zone supervisor → safety officer → PM, with timeouts. Alert volume budget enforced.

**5. Data retention and privacy constraints?**
Default: **no continuous recording**; event clips retained 90 days (configurable 30–365); audit log
7 years; raw streams never persisted unless a customer explicitly opts in with a documented basis.
No biometric identification. Notice at site entrances and in the worker induction. DPIA before
go-live. Region-specific detail in `05-privacy-and-compliance.md`.

**6. Budget and timeline?**
Phase 0: 6 weeks. MVP: 16–20 weeks to first shadow deployment on one site with 6–8 rules.
Pilot: 12 weeks (4 shadow + 8 assisted). Phase 2: 6 months. Team 6–8 FTE. Order-of-magnitude
build cost is dominated by engineering and annotation, not hardware (§11).

---

## 15. Roadmap

| Phase | Duration | Exit criteria |
|---|---|---|
| **0 — Discovery & design** | 6 weeks | Camera audit complete; MVP rules signed off; DPIA approved; ≥2,500 labelled site frames; hardware benchmark passes; pilot protocol signed |
| **1 — MVP** | 16–20 weeks | 6–8 rules live on 1–2 sites; shadow-mode precision ≥ 0.85 per rule; p95 alert latency < 8 s; supervisor ack > 70%; coverage-gap detection working |
| **2 — Expansion** | 6 months | 4–6 additional rules; multi-site control plane; reporting suite; model retraining loop with measured turnaround < 2 weeks; per-site threshold tuning tooling |
| **3 — Advanced** | 12 months+ | Cross-camera zone fusion (anonymous); larger-model re-scoring of uncertain events; predictive risk scoring at zone level; EHS/insurance integrations; continuous learning with drift alarms |
