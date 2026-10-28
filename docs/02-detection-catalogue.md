# 02 — Detection Catalogue

Status: Phase 0 draft for safety review · Owner: product + safety engineering

This is the scoping document that decides what the product claims to do. It is deliberately
conservative: it separates what is *observable* from what is *actionable* from what is *citable*,
and those are three different things.

---

## 1. How to read this

**Feasibility grade** (engineering confidence that the detection can reach a usable operating
point on real construction footage):

| Grade | Meaning | Expected event precision | Expected event recall |
|---|---|---|---|
| **A** | Reliable today with good camera placement | 0.88–0.96 | 0.80–0.95 |
| **B** | Workable with careful commissioning and tuning | 0.75–0.88 | 0.60–0.85 |
| **C** | Research-grade; expect pilot-only, expect disappointment | < 0.75 | variable |

**Tier**: `MVP` (Phase 1) · `P2` (Phase 2) · `P3` (research/Phase 3) · `X` (excluded, with reason).

**Observability requirement** is the minimum condition for the detection to be attempted at all.
If violated, the output is `unknown` — an honest "I cannot see well enough" — and never an alert.

---

## 2. Foundation capabilities

Everything below depends on these. They are not features; they are the substrate, and they should
be built and evaluated first.

| ID | Capability | Why it is foundational |
|---|---|---|
| **F1** | Person detection + tracking with stable IDs and track age | Nearly every rule is a predicate over a *person*. Track ID stability determines dedupe behaviour and whether one event becomes nine |
| **F2** | Per-track observability scoring (pixel height, occlusion, blur, truncation, local illumination) | The input to three-valued logic. Without it, every rule degrades into "assume absent = violation" |
| **F3** | Per-camera calibration + homography with residual error, mapped to a site plan | Required for any metric or spatial rule (edges, exclusion zones, proximity) |
| **F4** | Zone model: polygons on the site plan, typed (PPE-mandatory, exclusion, leading edge, egress, no-go), with schedules | Converts a general detector into a site-specific rule |
| **F5** | Scene health: frame-arrival monitoring, tamper detection, calibration drift, scene-change detection | A blind camera that reports "all clear" is the worst failure mode in the system |
| **F6** | Evidence capture: ring buffer, annotated clip, immutable event record | Explainability and the audit trail |

A useful sanity check for any proposed detection: *which of F1–F6 does it depend on, and are
those actually done?* Most pilot failures trace back to F1 or F3, not to the detector.

---

## 3. Summary table

| ID | Detection | Basis | Grade | Tier | Key dependency |
|---|---|---|---|---|---|
| D01 | Head protection absent in mandatory zone | 29 CFR 1926.100(a) | A | MVP | F1, F2 |
| D02 | Hi-vis garment absent in mandatory zone | Site policy / MUTCD where applicable | A | MVP | F1, F2 |
| D03 | Exclusion-zone intrusion (person in equipment/hazard zone) | 1926.1424 (work area control); site policy | A | MVP | F3, F4 |
| D04 | Leading-edge proximity without guardrail | 1926.501(b)(1) | B | MVP | F3, F4, rail detection |
| D05 | Person down / no-motion | General duty; emergency response | B | MVP | F1, pose |
| D06 | Blocked egress / exit obstruction | 1926.34 / 1926.37 (means of egress) | A | MVP | F4, static objects |
| D07 | Camera coverage gap / tamper | System integrity | A | MVP | F5 |
| D08 | Fall-arrest harness or lanyard not worn at height | 1926.501(b)(1), 1926.502(d) | C | P2 | F1, F2, pose |
| D09 | Worker under suspended load | 1926.1425(b) | C | P2 | Load detection |
| D10 | Metric worker–equipment proximity | 1926.1424, 1926.601 | B | P2 | F3 + error model |
| D11 | Scaffold guardrail gap / incomplete platform | 1926.451(g)(1), (g)(4) | B | P2 | Segmentation |
| D12 | Ladder misuse (angle, over-extension, top-rung standing, improvised use) | 1926.1053(b)(1),(5) | C | P2 | Pose |
| D13 | Unprotected floor opening / hole | 1926.501(b)(4) | B | P2 | Segmentation |
| D14 | Worker struck-by-vehicle exposure (in vehicle path) | 1926.601, 1926.651(d) | C | P2 | F3, vehicle tracking |
| D15 | Eye/face protection absent | 1926.102(a)(1) | C | P3 | F2 (resolution-limited) |
| D16 | Hand protection absent | 1926.95(a) | X | X | Not observable |
| D17 | Housekeeping / debris in walkway | Site policy; 1926.25 | C | P3 | Open-vocab |
| D18 | Climbing outside ladder / scaffold | Site policy | C | P3 | Pose |
| D19 | Excavation edge / spoil too close | 1926.651, 1926.652 | C | P3 | F3, segmentation |
| D20 | Overcrowding in zone | Site policy | B | P3 | F1 |
| D21 | Plant/vehicle speed on site | Site policy | C | P3 | F3 |
| D22 | Not using handrail on stairs | Site policy | C | P3 | Pose |
| D23 | Suspended load swung over occupied area | 1926.1425 | C | P3 | Load + crane geometry |
| D24 | Fall event itself (fall-in-progress detection) | Emergency response | C | P3 | Sub-second dynamics |
| D25 | Respiratory protection / LOTO / trench classification / scaffold design adequacy | Various | X | X | Not observable |

---

## 4. Tier A / MVP — detailed specification

### D01 — Head protection absent in a mandatory zone

**Observation.** A tracked person, inside a zone whose rules require head protection, whose head
region is visible, resolvable, and unoccluded, with no helmet detected on the head for ≥ 4 s.

**Basis.** 29 CFR 1926.100(a) requires head protection where there is a potential for head injury
from falling objects. Zone-scoped because the requirement is hazard-dependent, not site-wide —
alerting on helmets in a lay-down yard with nothing overhead is how you generate complaints.
Note also the December 2024 final rule adding an explicit "PPE must fit properly" requirement to
1926.95(c) [R40] — a camera cannot assess fit, and the product must say so rather than imply
compliance.

**Method.** Person track → head-region crop from pose or a person-part detector → binary/multi-class
helmet classifier. Two independent signals preferred (helmet-on-head detector + head/hair
appearance classifier) with disagreement → `unknown`.

**Failure modes.** Helmets in a worker's hand or hanging on a fence; helmets matching background
colour (white helmet on white formwork); brim-only view from behind; hard hats replaced by caps in
hot weather (a real and culturally loaded behaviour); high-vis hoods mistaken for helmets;
reflections and IR cutover at dusk.

**Observability requirement.** Head region ≥ 24 px on the short side after crop upscale; person
≥ 60 px tall; occlusion ≤ 0.35; local scene not in IR mode.

**Why grade A.** Highest-volume citation category in construction, visually distinctive object,
thousands of labelled examples exist in public datasets, and the per-crop formulation performs well
[see `03-ml-and-data-strategy.md` §3].

---

### D02 — Hi-vis garment absent in a mandatory zone

**Observation.** As D01, for a high-visibility upper garment, scoped to zones where the *site's own
rules* require it.

**Basis — this one needs care.** There is **no general federal OSHA requirement** that all
construction workers wear high-visibility apparel; 29 CFR 1926.98 remains reserved. OSHA requires
it in two specific circumstances: flaggers (1926.201(a), incorporating MUTCD Part 6) and workers
exposed to public vehicular traffic in excavation work (1926.651(d)); elsewhere it can be reached via
the General Duty Clause or customer/ANSI policy [R8]. In South Africa and the EU, the obligation
typically arrives through the employer's risk assessment and national transposition of framework
directives rather than a named garment rule.

**Design consequence.** The product must present D02 as a **site-policy compliance** detection, not
an OSHA detection, and the zone configuration UI must force the customer to state the policy that
makes the zone mandatory. This is not pedantry — an alert that says "OSHA violation" when the
standard does not apply is a credibility loss with the safety officer and a liability exposure for
the vendor.

**Failure modes.** Dirty or faded vests (colour drift is severe in dust); hi-vis worn under a
jacket; vests visible in the frame with no person inside them (the classic false positive — solved
by person-centric classification); orange safety mesh/scaffold netting; sunset backlighting
destroying colour.

**Grade A** for the detection, with the caveat that colour-based verification should be measured
per camera at commissioning (a "vest colour calibration" step).

---

### D03 — Exclusion-zone intrusion

**Observation.** A tracked person entering, or dwelling in, a configured exclusion zone while the
zone is active (schedule or equipment-state gated).

**Basis.** 29 CFR 1926.1424 requires work area control — barricades or caution lines to keep
employees out of hazard areas created by crane swing radius — and §1926.601 addresses motor vehicle
safety in construction [R5]. Most zones, however, are the customer's own traffic-management or
lifting plan, so the alert should cite "zone X per site lifting plan" rather than a CFR section.

**Method.** Zone membership from ground-plane position (preferred) or image-space polygon
(fallback, and explicitly labelled as screening-grade). Dwell time and direction of travel
distinguish a passing incursion from a worker parking in the zone.

**Failure modes.** Zone polygon drawn on the site plan does not match the real barricade line;
camera moved; perspective compression making a distant worker appear inside the zone (this is why
image-space zone rules are unreliable at range — grade drops to B for cameras without valid
homography); workers legitimately in the zone performing hooking/unhooking, which 1926.1425(b)
expressly permits [R5] — this must be a configurable exception with a "permitted task" pattern,
not a nuisance the supervisor learns to ignore.

**Grade A** with homography; **B** image-space only.

---

### D04 — Leading-edge proximity without guardrail

**Observation.** A tracked person whose ground-plane position is within *X* metres of a mapped
leading edge / unprotected opening, where no guardrail or cover is detected, sustained ≥ 3 s.

**Basis.** 1926.501(b)(1): employees on a walking/working surface with an unprotected side or edge
6 ft (1.8 m) or more above a lower level must be protected by guardrail, safety net, or personal
fall arrest [R6]. This is the single most-cited standard in US construction for the 16th consecutive
year [R1], and falls are ~38% of construction deaths [R2][R3].

**Method.** Edge geometry from the site plan + homography, plus a rail-presence detector
(segmentation/detection of guardrail, midrail, toe board) on the escalated region. Distance to the
edge is a *probability*: `P(d < 2m) > 0.8`, because a hard threshold on a noisy 0.3–0.9 m estimate
produces alarm storms [R24][R26].

**Failure modes.** Guardrails that are present but visually thin/rusty; temporary railings removed
during a pour; a worker standing *behind* a parapet that is below the camera's sightline; the
camera's own perspective making an edge look unguarded; and the hard one — the edge is real and
unguarded but the worker is 3 ft back and about to step forward, which is exactly the precursor you
want.

**Grade B.** This is the highest-value detection in the product and the hardest of the MVP set.

**Implementation note (Phase 0).** The first draft specified two rules — a P2 at 1.5 m and a P1 at
0.6 m. Building it exposed that at a realistic ±0.35 m calibration error the 0.6 m threshold sits
*inside* the noise: the rule can never assert, and worse, it fails silently. The shipped MVP therefore
has one rule at 1.5 m that declares `max_sigma_m: 0.5` and reports `calibration_too_coarse` on cameras
that cannot support it. Urgency increases through the acknowledge SLA, not through a second threshold.
This is the kind of thing that only shows up when you build the abstention logic, and it is the
argument for building it early.

---

### D05 — Person down / no-motion

**Observation.** A person track whose pose collapses to a ground-level configuration and then
remains static beyond a threshold (e.g. 30 s), inside an active work zone.

**Basis.** Not a standard — an emergency response trigger. Justified by the fact that time-to-rescue
dominates outcomes for falls and crush injuries.

**Method.** Pose keypoints → torso orientation and height-above-ground; combined with track
continuity and the absence of periodic motion. Deliberately not a "fall detection" classifier: fall
*events* are sub-second and would force 25 fps inference everywhere (§4.2 of the system design).

**Failure modes.** Workers kneeling, tying rebar, or working in a trench — the majority of
false positives. Mitigations: restrict to zones and hours; require ≥ 30 s immobility; require
the torso to be near-horizontal; calibrate per site on the actual postures; and make this a P1 with
an explicit "confirm/dispatch" action rather than an assumption. Honest note: a worker who is
already motionless for 30 s may be beyond help; the value is in the cases where they are not.

**Grade B.**

---

### D06 — Blocked egress / obstruction of exits and access routes

**Observation.** A static or semi-static object (pallet, material stack, waste skip, parked plant)
occupying a configured egress path or exit approach for > 10 min during working hours.

**Basis.** Means-of-egress requirements (29 CFR 1926.34, 1926.37) and, in practice, the site's own
fire plan. Also a strong precursor indicator: obstructed egress converts a small fire into a
fatality.

**Method.** Egress polygons + object detection + long dwell. Easy, high precision, low drama.

**Grade A.** Low false-positive risk because the objects are large and the dwell is long. Good
first rule to deploy when you want the customer to experience a working system.

---

### D07 — Camera coverage gap / tamper

**Observation.** No frames for > 30 s; frozen feed (identical frames); scene radically changed
(major occlusion, lens covered, camera rotated beyond the calibrated pose); calibration residual
out of tolerance.

**Basis.** System integrity, and a direct answer to the brief's reliability requirement. A site that
believes it is covered and is not has *less* safety than a site that knows it is blind.

**Method.** Frame-arrival heartbeat, perceptual hash delta, background-model divergence,
re-projection residual check against known site features.

**Grade A.** Deploy in MVP; it is cheap and it is what makes the rest trustworthy.

---

## 5. Tier B / Phase 2

### D08 — Fall-arrest harness / lanyard

Detectable in principle (harness straps, D-ring, lanyard to anchor), but in practice: harnesses are
often worn over a shirt and under a jacket; webbing is thin, dark, and low-contrast at distance;
and the *meaningful* condition is not "harness worn" but "harness worn **and** attached to an
anchor", which requires seeing the lanyard's far end. Expect grade C until a site-specific model is
trained with generous resolution. Do not promise this in MVP despite it being the most requested
detection in the market.

### D09 — Worker under suspended load

Genuinely high value (1926.1425(b) prohibits employees in the fall zone except for hooking,
unhooking, guiding, and initial attachment [R5]). Requires detecting the load as a tracked object
(tagline/rigging-aware), projecting its ground footprint, and checking person intersection — plus a
"is it suspended?" state, which is the hard part (a load resting on the deck is not a hazard).
Sequence-aware rules help: load rises → footprint becomes hazardous → worker enters footprint.

### D10 — Metric worker–equipment proximity

Useful, and the literature is mature enough to be honest about error: monocular ground-plane
distance errors of ~0.3–0.9 m have been reported on real sites [R24][R35], and one fixed-CCTV study
reported average location errors of 0.08 m (workers) to 0.42 m (excavators) with good calibration
[R36]. Errors grow roughly quadratically with range [R26]. Therefore: treat distance as a band,
alert on the near-bound of the band crossing the threshold, and never display a distance without a
± value. Equipment articulation (excavator arm swing) means the "occupied space" is not the vehicle
footprint — model it per equipment class.

### D11 — Scaffold guardrail gaps

Feasible with segmentation on a well-placed camera: scaffold geometry is rectilinear, guardrails and
midrails are high-contrast, and the rule ("every open side above 10 ft must have a guardrail with a
toprail 38–45 in above the platform" — 1926.451(g)(1), (g)(4)(ii) [R7]) is spatially checkable.
Hard part: scaffold is *supposed* to be incomplete during erection, and 1926.451(g)(2) has separate
requirements for erectors. Needs a "scaffold under erection" state driven by schedule or manual
tag. Also: a missing midrail at 90 px is not detectable; measure and set expectations.

### D12 — Ladder misuse

Pose-based detection of (a) ladder angle far from the 4:1 ratio required by 1926.1053(b)(5)(i),
(b) side rails not extending 3 ft above the landing unless secured (1926.1053(b)(1)) [R39], (c)
standing on the top cap/rung, (d) ladder used as a work platform, (e) two people on one ladder.
Angle is the most tractable; "standing on the top rung" needs a good side-on view and calibration.
Grade C in general, B on a well-positioned camera.

### D13 — Unprotected floor opening

Holes are often visible as dark voids or missing deck panels; covers and guardrails around them are
detectable. Rule: person's ground position within 1 m of an uncovered opening. Requires accurate
site-plan geometry and a "hole registered" workflow, because most openings are legitimately open
during a task. Grade B with a registered-openings list; C without.

### D14 — Vehicle-strike exposure

Person in a vehicle travel path while a vehicle is moving, or a worker with their back to moving
plant. High value (struck-by is a leading cause; ~75% of struck-by fatalities involve heavy
equipment [R4]); hard because vehicles and people occlude each other and paths are not fixed.

---

## 6. Tier C / research

- **D15 eye/face protection**: safety glasses are ~10–20 px at useful range. Not solvable by
  detection; only by very close camera placement. Keep out of the catalogue.
- **D17 housekeeping**: tractable with open-vocabulary detection plus human confirmation as a
  *condition report*, not an alert. Treat as an inspection aid.
- **D18 climbing outside ladder, D22 handrail use, D20 overcrowding, D21 speed**: all plausible,
  all thin-margin, all prone to becoming noise. Evaluate before promising.
- **D23 load over occupied area, D24 fall-in-progress**: require sub-second inference everywhere
  and are better served by dedicated camera positions (a camera aimed at the lifting zone at 25 fps)
  than by general coverage. Consider as a targeted "high-rate zone" configuration.
- **D19 excavation edges**: valuable and legally significant (Subpart P), but camera coverage of
  excavations is usually poor and depth is not observable monocularly.

---

## 7. Excluded, with reasons

| Detection | Why excluded |
|---|---|
| **D16 hand protection** | Gloves are small, dark, often dirty to the point of invisibility, and colour-varied. Any model will be wrong often enough to be worse than nothing. Do not ship. |
| **Fall-protection *training* compliance (1926.503)** | Not observable. Requires records. |
| **Respiratory protection, LOTO, trench protective-system adequacy, scaffold design/loading, rigging inspection, electrical approach distances** | Not reliably observable from a fixed camera. Attempting them creates false assurance, which is a safety harm in itself. |
| **Face recognition / worker identification** | Excluded by design principle P5 and by the regulatory analysis in `05-privacy-and-compliance.md`. |
| **Emotion, fatigue, or "attention" inference** | Prohibited in workplaces under EU AI Act Art 5(1)(f) except for narrow medical/safety grounds; also pseudoscientific at the accuracy levels achievable from a site camera [R14][R15]. Not a product we will build. |
| **Productivity / time-on-task analytics** | Same cameras, different product, different legal basis, and it destroys the trust the safety system depends on. If a customer wants it, it is a separate system with separate consultation. |
| **Automatic disciplinary action** | The system produces observations for a competent person. Automation of discipline is excluded (and would materially change its AI Act risk classification — see `05` §3). |

---

## 8. Legal mapping and claim language

Every rule carries a `basis` field that is one of: `standard` (with CFR/national reference),
`site_policy` (customer-stated), or `system` (integrity/monitoring). The UI and exports must render
the basis. Suggested phrasing:

| Rule basis | Alert wording (correct) | Wording to avoid |
|---|---|---|
| 1926.100(a) | "Head protection not observed in a zone requiring it — review" | "OSHA violation: no hard hat" |
| 1926.501(b)(1) | "Person within 1.5 m of an unprotected leading edge, 8 s" | "Fall protection violation" |
| 1926.1425(b) | "Person in the load fall zone while load suspended" | "Employee violated 1926.1425" |
| Site policy vest | "Hi-vis garment not observed (site policy Z-04)" | "PPE non-compliance — OSHA" |
| System | "Camera 7 has not delivered frames for 4 min" | — |

Two reasons this is enforced at the data-model level rather than left to copywriting: (1) a
customer will paste these strings into an incident report, and (2) the vendor should never be the
entity that asserts a legal conclusion about a worker.

---

## 9. Feasibility summary — what to promise

| Promise level | Rules |
|---|---|
| Commit contractually (with defined measurement protocol) | D01, D02, D03, D06, D07 |
| Deploy with tuned expectation, report performance honestly | D04, D05, D10, D11, D13 |
| Pilot / evaluate, do not promise | D08, D09, D12, D14, D17, D18, D20 |
| Refuse | D15, D16, D19, D21–D24 as shipped features |
