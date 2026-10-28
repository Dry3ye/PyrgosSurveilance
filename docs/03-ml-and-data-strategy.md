# 03 — ML and Data Strategy

Status: Phase 0 draft · Owner: ML

The central claim of this document: **on a construction site, the model is the cheap part.** The
expensive, decisive parts are the label specification, the abstention logic, the evaluation
protocol, and the loop that turns supervisor dismissals into training data. A team that spends 80%
of its ML budget on architecture search will ship a system with 20% false alarms and lose the
customer in a month.

---

## 1. Model stack

| # | Role | Candidate | Why |
|---|---|---|---|
| M1 | Gate detector (person, equipment, coarse objects) | YOLO26n/s, RT-DETR, RF-DETR (small) | Runs on every frame of every camera; must be cheap and stable. YOLO26 (Jan 2026) adds optional NMS-free end-to-end inference and drops DFL, which materially simplifies TensorRT/ONNX export and reduces latency variance on edge hardware [R20] |
| M2 | Tracker | ByteTrack-class; BoT-SORT where appearance cues help | Track identity drives dedupe and dwell. Simple and predictable beats fancy and unstable |
| M3 | Person-part / pose | YOLO-pose or RTMPose-class on escalated crops | Supplies head/hand/foot regions for PPE crops and body orientation for person-down |
| M4 | PPE attribute classifier (person-centric, multi-label) | Small CNN/ViT on person/part crops | The workhorse. Multi-label over {helmet, vest, harness, glasses, gloves, mask} × {present, absent} + visibility mask. Per-crop multi-label PPE classification has been reported with AP ≈ 0.89–0.99 for helmet/vest/boots under calibrated thresholds [R27b] |
| M5 | Segmentation (zones, rails, scaffold, openings) | Lightweight segmentation / SAM-class with prompting offline | Guardrail presence, edge geometry, egress paths |
| M6 | Open-vocabulary detector (long tail, data mining) | Grounding-DINO / YOLO-World class | Not for production alerts — for *finding* hard examples and bootstrapping labels |
| M7 | VLM re-scorer (optional, Phase 2+) | Small VLM at the edge or central burst | Second opinion on ambiguous escalated events; only worth it if it measurably improves precision at fixed recall |
| M8 | Scene-health models | Perceptual hash, background divergence, calibration residual | Coverage-gap and tamper detection |

**Framework posture.** Do not couple to one zoo. Everything exports to ONNX; production runs
TensorRT (NVIDIA) or ONNX Runtime (CPU/other accelerators) behind a stable inference interface. The
2024–2026 record of discontinued managed vision products (AWS Panorama ceased functioning 31 May
2026; Google deprecated Vertex AI Vision in 2026) is the argument [R37]. Model swaps should be a
config change plus a package rollout, not a rewrite.

**Resolution policy.** The gate sees a downscaled frame; the classifier sees an upscaled crop of the
person or body part. Target person crop ≥ 96 px tall for PPE classification, head crop ≥ 24 px on
the short side. Below those, the answer is `unknown`, full stop (see §2).

---

## 2. Three-valued logic and calibrated abstention

This is the most important section in the document.

For every (track, requirement) pair the model stack must emit one of `compliant` / `non_compliant` /
`unknown`, plus a confidence and the reason for any abstention.

Implementation, in increasing order of sophistication:

**Level 1 — visibility gating (required for MVP).** A deterministic predicate over measurable
quantities: person height in px, head-region visibility from pose, estimated occlusion fraction,
local blur (variance of Laplacian), local exposure, and calibration validity. Fail any → `unknown`.
This is cheap, explainable, tunable by a safety manager, and removes most field false positives.

**Level 2 — threshold calibration.** Per-class, per-camera temperature scaling / isotonic
calibration on a held-out site split, so that "0.8" means 0.8. Raw softmax scores from a detector
fine-tuned on a small site dataset are systematically overconfident, and every downstream rule
threshold is meaningless until this is fixed.

**Level 3 — selective classification with a coverage guarantee.** Wrap the classifier in a
conformal-style abstention rule: choose the score threshold so that, on calibration data, the error
rate among *non-abstained* predictions is below a target (e.g. 5%) — the price is a measurable
abstention rate, which is reported as `unknown` and monitored. This converts "precision" from an
aspiration into a per-camera operating contract: *"this camera can assert non-compliance with ≤5%
error, on 70% of person-observations."* It also gives the customer an honest, actionable number:
if the abstention rate is 55% on camera 9, that camera needs to move.

**Trade-off to state plainly.** Abstention lowers recall. That is the correct trade for this
product, but it must be visible: every dashboard shows `unknown` alongside `compliant` and
`non_compliant`, and the weekly report says how much of the site's observation time was
unclassifiable. A coverage rate is a safety metric in its own right.

---

## 3. Label specification

The annotation manual is a product artefact. It needs:

- **Taxonomy per attribute**, with an explicit `unknown`/`not_visible` label that annotators must
  use. Forcing binary choices is how you poison a dataset.
- **Visibility rules**: minimum pixel size to label, occlusion handling, "partially visible PPE"
  policy (label `present` if ≥ ~50% of the item is visible? — pick a rule, write it down, and
  measure annotator agreement against it).
- **Ambiguity register**: a running list of cases the spec does not cover (helmet hanging on a
  fence, vest worn as a jacket, head wrap under a helmet) with the agreed resolution.
- **Temporal annotation for events**: for the event-level evaluation in `04`, annotate event start,
  end, subject track, and zone.

**Inter-annotator agreement is a gate, not a nicety.** Run 2,000 frames through dual annotation
before the first training run. Any class with Cohen's κ < 0.6 is not ready to be a product feature —
if two trained humans disagree a third of the time, the model's ceiling is that disagreement, and
the alerts will be unarguable. Expect κ to be comfortable for helmet presence and much worse for
harness, glasses, and gloves.

---

## 4. Data sources

### 4.1 Public pretraining corpora

| Dataset | Scale | Notes |
|---|---|---|
| **SH17** | 8,099 images / 75,994 instances / 17 classes | Industrial PPE + body parts; open; the best single starting point for PPE attribute pretraining [R18] |
| **CHV** | 1,330 images, 6 classes | Colour-coded helmet/vest; historically useful, small |
| **Pictor-v3** | ~1,470 images, crowd-sourced + web-mined | Construction PPE; noisy |
| **GDUT-HWD** | helmet/no-helmet | Good helmet-only pretraining |
| **SHEL5K** | ~5,000 images | Helmet/head in tunnel/industrial settings |

Expectation management: published cross-dataset results on these corpora sit around **mAP@50 ≈ 0.55–0.70** for general detectors [R18][R19]. That is a *pretraining* result, not a deployment
result. Fine-tuning on 2,000–5,000 site-specific frames typically moves per-class AP substantially,
and nothing substitutes for it.

### 4.2 Site data (the part that actually matters)

Per site, target:

- **2,000–5,000 frames** stratified across: each camera, hour of day, weather condition, and
  occupancy level. Sample from the *edge gate's* own output, not random frames — you want the frames
  the system will actually see.
- **1,000+ hard negatives.** On a construction site these are the highest-ROI images in existence:
  rebar bundles, scaffold mesh, hi-vis netting, orange tarps, workers crouching behind formwork,
  mannequins and jackets on fences, reflections in glazing, sun flare, dusk IR cutover, empty
  vests on hooks, workers carrying helmets, and the site cat. Every one of these has caused a
  production false positive somewhere.
- **Event-level clips**, not just frames, for the temporal rules (leading edge, person-down,
  intrusion).

**Collection governance.** Site imagery contains people. Exporting frames to a central training
store is a processing operation that needs a documented basis, notice, minimisation, and a retention
limit (see `05-privacy-and-compliance.md` §6). Practical mitigations: human-approved frame selection
(a reviewer marks frames for export rather than bulk-streaming), face/person-identifying region
blurring before export where identity is not needed, and per-site dataset retention with deletion on
contract end. Do not quietly accumulate an ungoverned corpus of workers' images; it is the single
easiest way to fail a DPIA.

### 4.3 Synthetic data

Verdict: **useful as a minority supplement for rare geometry, not as a substitute for site data.**

- A fixed-budget study on construction PPE found strongly non-linear, architecture-dependent
  responses to real/synthetic mixing, and that the apparent benefit of a 10% synthetic admixture was
  **not stable across reruns**; pure synthetic training performed poorly [R27].
- Reported cost differentials are large (order $6 per hand-annotated image vs ~$0.06 per rendered
  image in one study) [R28], which makes synthetic attractive for *coverage* (viewpoints, occlusion
  patterns, night/dust/fog renderings) rather than for realism.
- Best use: generate rare *poses and configurations* (worker on a ladder at a bad angle, load
  swinging over a footprint) and mix 10–25% into a real-data-majority set. Validate any gain with
  repeated seeds, because single-run gains of this size are usually noise.

Domain randomisation must include the things that break real models: lighting direction and colour
temperature, dust/haze, rain streaks, motion blur, compression artefacts, lens flare, and camera
height/angle jitter.

### 4.4 Labelling economics

Published evidence supports three levers:

1. **Auto-labelling with foundation models** (Grounding DINO/SAM2-class) then human correction:
   reported annotation-time reductions from ~33% to ~94% depending on domain, and auto-labelled
   training sets achieving within ~4–7% mAP of human labels at a tiny fraction of the cost [R29].
   Rule: auto-label at high confidence, queue the middle band for humans, discard the low band.
2. **Active learning**: 30–70% fewer labels to reach the same accuracy, materially better when
   combined with embedding-diversity sampling rather than pure uncertainty [R29].
3. **Pre-labelling by the current production model** on the customer's own footage — the model is
   already tuned to that site, so its predictions are a better starting point than a generic
   foundation model.

Budget planning figure: **~30–60 seconds of human time per usable frame** with pre-labelling, and
**10–20 minutes per camera-hour** for event-level temporal annotation. Annotation, not inference, is
the recurring cost that makes per-site pricing hard.

---

## 5. Training and evaluation protocol

**Splitting is where most teams cheat accidentally.**

- Split by **camera**, not by frame. Frames from one camera are near-duplicates; a random frame
  split produces validation numbers that are 10–20 points optimistic.
- Hold out **by time** as well (train on weeks 1–4, test on week 6), because season, sun angle, and
  site state drift.
- Keep a **cross-site** test set from a site never seen in training. This is the only honest measure
  of out-of-box performance and the number to quote in sales conversations.
- Never tune thresholds on the test set; use a separate calibration split.

**Report performance stratified**, not aggregated: by person pixel height, lighting band, occlusion
band, camera, and class. Aggregate mAP hides the fact that the model is excellent at 200 px and
useless at 60 px, which is the entire operational question.

**Safety-oriented metrics.** Prefer *average recall* at a fixed low false-alarm rate (AR@FAR), and
event-level precision/recall per `04-evaluation-and-pilot.md`, over mAP. mAP is a research
convenience; supervisors experience events.

---

## 6. Drift, monitoring, and the scene-change problem

A construction site is the most adversarial deployment environment in computer vision: the scene is
literally being demolished and rebuilt around the camera.

**Monitor continuously, per camera:**

| Signal | Alarm condition | Action |
|---|---|---|
| Frame arrival | Gap > 30 s | Coverage alert |
| Brightness / blur / contrast distribution | Shift > 2σ from commissioning baseline | Flag camera; consider `unknown` mode |
| Person pixel-height distribution | Median drops > 25% | Camera moved or zoom changed → force recalibration |
| Calibration residual vs known site features | > tolerance | Suspend metric rules on that camera |
| Alert rate per rule | > 3× 4-week baseline, or < 0.2× | Investigate (rule broken / scene changed / model drift) |
| Abstention rate per rule | > 1.5× baseline | Camera no longer adequate; report to customer |
| Dismissal rate + reason mix | Precision proxy < 0.8 over 7 days | Auto-demote rule to shadow mode |
| Feedback label distribution | Shift in `false_positive_*` reasons | Retraining trigger |

The auto-demote rule deserves emphasis: **a rule that is performing badly should turn itself down,
not keep firing.** That is a direct application of P1 and it will save the product on a bad week.

---

## 7. The retraining loop

```
supervisor disposition (confirm / dismiss + reason code)
        │
        ▼
triage queue  ──►  label (was the model right? what did it miss?)
        │                 │
        │                 ├──► hard-negative library (highest value)
        │                 └──► taxonomy amendment (if spec was wrong)
        ▼
dataset version (immutable, hash-addressed)
        ▼
training run → evaluation on: site holdout, cross-site, regression suite
        ▼
gate: no per-class regression > 2 pts; global precision ≥ current; abstention ≤ current
        ▼
canary: 1 camera, 72 h shadow, compare against incumbent on the same footage
        ▼
promote (signed release bundle) or reject with reason
```

Target turnaround from "systematic failure identified" to "improved model running in canary":
**≤ 2 weeks.** This is the operational metric that determines whether the product gets better or
rots, and it is worth engineering for explicitly (dataset versioning, one-command training, automated
eval, signed artefacts, canary tooling).

**Regression suite.** Maintain a fixed set of ~1,000 "must not break" cases: known hard negatives,
historical production false positives, and one exemplar per rule per site. Every candidate model runs
it. Without this, each fix breaks two previous fixes, which is the standard failure mode of
field-tuned vision systems.

---

## 8. Release packaging and versioning

A deployment is not "a model". It is a **release bundle**:

```
bundle-2026.11.3
├── models/            (gate, pose, ppe, segmenter) — with hashes
├── thresholds.yaml    (per class, per camera class)
├── rules/             (rule definitions + versions)
├── calibration/       (per-camera homography, colour calibration, observability envelope)
└── eval-report.json   (metrics on regression suite + site holdout)
```

Rules:

- Bundles are immutable and content-addressed; every event records the bundle hash that produced it.
- Per-camera pinning is allowed (a site can run bundle A on camera 1–6 and B on 7–12 during canary).
- Rollback is one command and must complete in < 15 minutes, including on an offline node.
- Model artefacts are signed; the edge node refuses unsigned bundles. (An edge box running
  unverified model weights is a supply-chain attack surface in a customer's safety system.)

---

## 9. Known hard cases (maintain this list)

A living list, because it is the honest answer to "will this work on my site":

1. Workers carrying helmets or vests rather than wearing them.
2. Helmets in non-standard colours matching background (white on white formwork, orange on rust).
3. Sun glare and lens flare at low sun angles — the dominant daytime false-positive source.
4. Dusk IR cutover, where colour disappears and every colour-based rule falsifies.
5. Dust and rain on the lens; wiper streaks; water droplets that look like persons at low res.
6. Heavy occlusion by rebar bundles, scaffold mesh, and stored materials — the classic
   `unknown`-should-have-been case.
7. Camera movement (wind, impact, repositioning) invalidating homography silently.
8. Very wide-angle or fisheye lenses distorting metric geometry away from the image centre.
9. Workers at 40–80 m, where person height is 30–60 px — outside the PPE envelope entirely.
10. Night operation with IR illuminators: helmets absorb IR unpredictably; vests lose colour.
11. High-visibility *netting and tarps* being classified as garments.
12. A worker standing still in a "person down" posture (kneeling to tie rebar) for 30+ seconds.

Each of these should have an entry in the regression suite and, where possible, a configuration
answer (e.g. per-camera "IR mode → disable colour rules").
