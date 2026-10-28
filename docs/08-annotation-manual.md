# 08 — Annotation Manual (v1 draft)

Status: Phase 0 draft, requires safety-professional review · Owner: ML
Applies to: detection datasets, event-level evaluation sets, and the feedback/triage queue.

> The label specification **is** the product definition. If two trained people cannot agree whether a
> frame contains a violation, no model can be right about it, and every alert built on it will be
> arguable. This document exists so that disagreement surfaces in week 2 rather than in a pilot review.

---

## 1. Non-negotiables

1. **Annotate what you can see, not what you infer.** If the head region is 12 px, the helmet is
   `unknown` — even if you are personally sure.
2. **`unknown` is a valid and expected label.** Annotators are not penalised for using it; they are
   penalised for guessing. A dataset with 0% `unknown` is a dataset of fabrications.
3. **Never record identity.** No names, no badges, no face crops, no "the tall guy in the blue
   jacket". Boxes and attributes only. If a task requires linking a person across time, use the
   tracker-assigned ID within one clip.
4. **When the spec does not cover the case, stop and log it.** The ambiguity register (§7) is a
   deliverable, not a distraction.
5. **Label the scene, not the story.** "Worker is about to step off the edge" is not a label;
   "person bounding box overlaps the edge polygon at a ground distance of 0.4 m ±0.35 m" is.

---

## 2. Entities

### 2.1 Person

- Box: the tightest axis-aligned rectangle around the visible body, including head.
- Box the **visible extent** only; do not extend the box into occlusion or off-frame.
- Minimum box height to label: **24 px**. Below that, skip the person entirely (do not label).
- Exclude: reflections, posters/photos of people, mannequins, and the site cat.
- Include: people in vehicles *if* their body is visible enough to be assessed for PPE; otherwise
  label the vehicle only.
- Crowds: label every visible person, even in a group. If two people overlap heavily, label both and
  mark each with `occlusion` (§4).

### 2.2 PPE attributes (on each person)

| Attribute | Positive (`present`) | Negative (`absent`) | `unknown` |
|---|---|---|---|
| `helmet` | Hard hat clearly on the head | Head clearly visible and bare | Head hidden, cut off, or < 16 px; headwear that might be a helmet but is not resolvable |
| `vest` | Hi-vis upper garment on the torso | Torso visible, no hi-vis garment | Torso occluded, garment colour washed out by sun/IR, or an ambiguous garment |
| `harness` | Straps/D-ring visible on the torso | Torso visible, no straps | Torso occluded, dark clothing, distance < 120 px |
| `glasses` | Safety eyewear on the face | Face visible, none | Face turned away, < 32 px face, shadowed |
| `gloves` | Gloves on both hands | Hands visible, bare | Hands occluded or < 24 px |
| `mask` | Respiratory/face mask on the face | Face visible, none | Face occluded or turned away |

**Rules for `present`:** label `present` if ≥ 50% of the item is visible *and* the item is
unambiguously that item. A vest worn under an open jacket with only the collar showing is **not**
`present` — it is `unknown`, with a note.

**Rules for `absent`:** `absent` requires that a **fully resolvable** region is visible and clearly
lacks the item. This is the label that produces alerts, so it carries the highest evidentiary bar.
Difficulty is asymmetrical on purpose: it is much worse to say `absent` when you cannot see than to
say `unknown`.

### 2.3 Objects

| Class | Notes |
|---|---|
| `excavator`, `loader`, `dozer`, `mobile_crane`, `tower_crane`, `telehandler`, `lorry`, `pickup` | Box the machine body; box the arm/boom as part of the machine if contiguous |
| `suspended_load` | Box the load *only* when it is off the ground and rigged; mark `resting` if it is on the deck |
| `ladder` | Box the full ladder including both rails where visible |
| `scaffold` | Box the visible scaffold bay; annotate `guardrail_present` / `guardrail_absent` / `unknown` per open side |
| `guardrail` | Separate box if part of a perimeter system rather than scaffold |
| `floor_opening` | Box the plan area of the opening; mark `covered` / `uncovered` / `unknown` |
| `barricade` | Box the barricade run |
| `material_stack`, `skip`, `pallet` | Box; used for egress and housekeeping hazards |

### 2.4 Zones

Zones are **not** annotated per frame. They come from the site plan (`config/site/*.yaml`) and are
projected through the camera calibration. Annotators verify projection on a sample of frames and flag
mismatches — this is the check that catches a camera that has moved.

---

## 3. Frame-level versus event-level annotation

Two different datasets, two different jobs.

**Frame-level (for model training).** Still frames, dense labels, no time component. Used for the
detector and the PPE classifier. Target 2,000–5,000 frames per site, stratified by camera, hour,
lighting and occupancy (`docs/03` §4.2).

**Event-level (for evaluation).** Continuous clips, annotated as intervals:

```json
{
  "event_class": "ppe_missing.helmet",
  "camera_id": "cam-01",
  "zone_id": "z-l3-north-edge",
  "subject_track": "w2",
  "start_s": 200.0,
  "end_s": 420.0,
  "confidence": "certain",
  "annotator_note": "helmet on the ground beside him from 260s; still absent",
  "ambiguity": null
}
```

Rules for intervals:

- Granularity: 0.2 s (one tick at 5 fps). Do not split an interval that is continuous.
- **Gap tolerance:** if the condition is true, briefly unobservable, then true again within **2 s**,
  annotate one interval and note the gap. Longer breaks → two intervals.
- An interval starts when the condition becomes true *for a human observer*, not when the system
  could have known. Evaluation measures the system against reality, not against its own latency.
- `confidence`: `certain` / `probable` / `ambiguous`. Only `certain` counts toward precision and
  recall denominators. `probable` is reported separately; `ambiguous` goes to the register.

---

## 4. Observability fields (annotate these — they are training signal)

For every person box, record:

| Field | Values | Why |
|---|---|---|
| `occlusion` | `none` / `partial` (<50%) / `heavy` (>50%) | Teaches the abstention model, and slices evaluation |
| `truncation` | `none` / `edge` | Distinguishes "not there" from "not in frame" |
| `lighting` | `day` / `overcast` / `low_sun` / `dusk` / `night_ir` / `artificial` | Slice evaluation; drive per-camera envelopes |
| `blur` | `sharp` / `slight` / `heavy` | Motion and dirt |
| `distance_band` | `<5 m` / `5–15 m` / `15–30 m` / `>30 m` | The single most predictive covariate for PPE accuracy |

These fields cost seconds per frame and make the difference between a dataset that supports
abstention and one that only supports a leaderboard number.

---

## 5. Worked examples

**E1 — helmet on the ground beside the worker.** Head bare and clearly visible. Label
`helmet: absent`. Do **not** label the helmet on the ground as worn. This is the most common
false-positive generator in the field, and the label set must contain it.

**E2 — white helmet against white formwork.** Head visible, hard hat present but low contrast. Label
`helmet: present` with `confidence: probable` at frame level; if genuinely indiscernible, `unknown`
and add to the ambiguity register. Do not label `absent` because the detector will struggle — labels
describe the world, not the model.

**E3 — worker behind a rebar bundle, head and shoulders visible.** `helmet` is resolvable →
label it. `vest` torso occluded → `vest: unknown`. One person box, two attribute states. This is the
most valuable frame type in the dataset.

**E4 — hi-vis netting around a scaffold.** Netting is an object (`netting`), not a garment. A worker
standing behind it: `occlusion: heavy`, `vest: unknown`.

**E5 — worker kneeling to tie rebar, motionless for 40 s.** Not a person-down event. Annotate
`posture: kneeling`, `event_class: none`. This is the canonical negative for `person.down.no_motion`
and must be over-represented in the evaluation set.

**E6 — worker standing at the edge, no guardrail, 0.4 m from the line.** Event
`fall.edge.proximity`, interval as observed, and note the guardrail state (`guardrail: absent`).
Do not annotate a guessed metric distance — the field note records what was visible.

**E7 — two workers, one without a helmet.** Two person boxes; one `absent`, one `present`. At event
level: **one** event per subject, so two events if both were non-compliant. Never aggregate events
across subjects — that breaks the precision calculation.

---

## 6. Inter-annotator agreement (the week-2 gate)

**Protocol.** Dual-annotate **2,000 frames** drawn from the pilot site before the first training run.
Two annotators, independent, no discussion until both are complete. Then compute per-class Cohen's κ
and a confusion matrix.

| κ | Interpretation | Action |
|---|---|---|
| ≥ 0.80 | Strong agreement | Safe to build a product feature on |
| 0.60–0.79 | Moderate | Ship with explicit expectations; investigate the confusion pairs |
| < 0.60 | The spec is ambiguous, not the annotators | **Do not build the feature yet** — fix the specification, or drop it |

Expected pattern, to be verified rather than assumed: helmet presence will agree well (κ ≈ 0.8+);
harness, glasses and gloves will not (κ often < 0.6) even with generous resolution. A class that
humans cannot agree on cannot support an alert that says a person is in violation.

Also report **prevalence**: κ is unstable when a class is rare, and PPE-absent is rare in a compliant
workforce. A high κ on 20 positives is not evidence of anything.

---

## 7. Ambiguity register (started)

Every unresolved case gets an entry; entries are closed by the safety reviewer, not the ML team.

| # | Case | Current ruling |
|---|---|---|
| A1 | Helmet worn but chin strap unfastened | Out of scope — not observable at distance. Do not label. |
| A2 | Bump cap worn instead of a hard hat | `helmet: absent` where the zone requires impact protection; note `bump_cap` |
| A3 | Hi-vis T-shirt vs. vest | `vest: present` if it meets the site's stated class; the site policy defines it, not the annotator |
| A4 | Worker carrying a helmet toward the gate, outside the zone | `absent` inside a zone, irrelevant outside it — zone state comes from config |
| A5 | Reflective strips on ordinary clothing | `vest: unknown` — not a garment class, and it is a frequent detector false positive |
| A6 | Worker in a vehicle cab | `helmet: applicable` only if the site requires it in-cab; default `unknown` |
| A7 | Person partly behind a moving machine | `occlusion: heavy`; `unknown` for all torso attributes |
| A8 | Two landmarks: ladder and a step ladder leaned against a wall | Annotate both as `ladder`; ladder-angle events are only evaluated where the full ladder is visible |
| A9 | IR/night footage | Colour attributes (`vest`) are `unknown` in IR. Log it; do not annotate colour in monochrome |
| A10 | Site visitor without PPE accompanied by a supervisor | Still `absent` — the product reports observations, not exemptions. Exemptions belong in suppression windows |

---

## 8. Quality control

- **Gold set:** 200 frames annotated by the safety reviewer, re-scored by every annotator monthly.
  Drift > 5% on any attribute → retraining on the spec.
- **Random re-review:** 5% of every batch is re-annotated blind. Disagreements are discussed in a
  weekly calibration session, and the outcome is written into this document.
- **Negative sampling:** every batch of 500 frames must contain ≥ 100 hard negatives (rebar, netting,
  tarps, reflections, empty vests, kneeling workers, low sun). Random sampling does not produce them.
- **No silent edits.** Changing a label after review requires a note. The dataset is versioned and
  hashed; a label change is a new version, and models trained on the old version are traceable.
- **Privacy:** frames selected for export are reviewed by a human. Blur faces where identity is not
  needed for the task; never export audio; keep the per-site export retention limit
  (`docs/05` §6).

---

## 8a. Where the frames actually come from: the triage queue

Two sources feed this manual, and they are not equivalent.

**Sampled frames** (§8, `docs/03` §4.2) give an unbiased view of the site and are the only way to
measure recall. They are expensive and slow.

**Dismissed alerts** (`make triage`) are free, already labelled, and biased by definition — a frame
the system alerted on is not a random sample of the site. They are worth far more per frame than
random samples, but only for the question *"is this rule right on this camera"*, never for
*"how much of the site is compliant"*. Mixing the two into one number is how a dataset ends up
reporting 90% compliance on a site where the only places anyone looked were the places something
was flagged.

The export (`out/triage/`) produces three files:

| File | For |
|---|---|
| `triage.jsonl` | the annotation tool; one item per line, with observability fields and bbox |
| `triage.csv` | the safety lead's spreadsheet, because they will ask |
| `manifest.json` | counts, owners, dataset hash, privacy note |

Each item carries a `route` naming an owner, because "2,400 dismissals" is a filing cabinet, not
work:

| Route | Owner | What it means |
|---|---|---|
| `model` | ML | a confident call a supervisor judged wrong, in good conditions |
| `envelope` | ML | the reading was at the edge of assessability — the threshold or the geometry is wrong |
| `camera` | solutions eng. | the image itself is degraded; no model change helps |
| `configuration` | solutions eng. | the zone polygon disagrees with the site plan |
| `rule_logic` | safety lead + product | a real observation that is legitimately not actionable |
| `dedupe` | product | the same condition reported twice |
| `manual` | safety lead | dismissed with no usable reason code |

**Three checks run before anything is exportable**, because a contradicted label trains the model to
reproduce a supervisor's mis-click:

1. dismissed as `false_positive_occlusion` while the engine recorded occlusion < 0.25;
2. dismissed as `false_positive_lighting` while local illumination was above the operating minimum;
3. dismissed as `false_positive_model` on a subject *below* the resolvability envelope — in which
   case the defect is in the observability gate, not the classifier, and sending it to the ML team
   wastes a month.

Flagged items carry a `conflicts` list and a raised priority. **They must not enter a training set
until a human resolves them.** The manifest counts them separately so this is visible rather than
honourable.

Selection is deterministic: near-identical frames collapse into buckets of (rule, camera, reason,
resolution band, occlusion band), and the survivors are chosen by a stable hash. Re-running the
export reproduces the same dataset from the same store, and the manifest's `dataset_hash` identifies
which frames a model was trained on. That is the difference between a dataset and a folder.

---

## 9. Tooling requirements (before hiring annotators)

1. Frame-level: bounding box + per-attribute tri-state + observability fields, keyboard-driven,
   with a per-frame time budget visible (target ≤ 30 s/frame with pre-labelling).
2. Event-level: clip scrubber at 5 fps, interval start/stop, subject selection by track ID.
3. Forced `unknown` path: the UI must make `unknown` as fast to enter as `present`.
4. Built-in hard-negative tag, so the negative library is queryable.
5. Export to a versioned, immutable dataset format with a manifest (counts, class balance, hashes).
6. No cloud round-trip for a single keystroke; annotators on poor connections are the norm.

---

## 10. Definition of done for the annotation programme

- [ ] Spec reviewed and signed by a safety professional
- [ ] 2,000-frame dual annotation complete; κ table produced
- [ ] Classes with κ < 0.6 either fixed or dropped from the MVP rule set
- [ ] Ambiguity register triaged, with rulings recorded
- [ ] Gold set established; QC cadence agreed
- [ ] Dataset v1 exported, hashed, and registered with counts and class balance
- [ ] Triage export wired up (`make triage`); every route has a named owner and a weekly slot
- [ ] Conflicting reason codes resolved or excluded before the first training run
- [ ] Negative library ≥ 500 hard negatives, tagged and queryable
