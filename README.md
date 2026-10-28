# Obsidian Surveillance

A real-time computer-vision system for construction site safety: detecting OSHA-relevant hazard
exposures and their precursor conditions, and getting a verifiable alert in front of a supervisor
fast enough to intervene.

This repository holds the **Phase 0 design package** — requirements, architecture, detection
specification, ML/data strategy, evaluation plan, privacy/regulatory dossier — plus a working,
dependency-free **reference implementation of the reasoning layer**: the part that decides when a
detection is a defensible event and when the only honest answer is *unknown*.

```bash
make test        # 260 behavioural tests, standard library only
make validate    # audit the rule and site configuration for dead or unsafe rules
make replay      # run a synthetic site through the engine
make calibrate   # solve a camera calibration and report its honest error
make store       # replay into SQLite, then verify the tamper-evident audit chain
make seed-demo   # seed a SYNTHETIC pilot week, for the report format only
make report      # write the weekly operating report (out/report.md)
make triage      # export dismissals to out/triage/ as a routed annotation queue
make ingest      # validate the observation-stream sample any detector can emit
make demo        # regenerate demo/index.html, then open it
```

Standard library only, no models, no footage, no network. The reasoning layer, the calibration
geometry and the audit store are real; the video ingest and the neural networks are the deliberately
absent parts (see the table in `docs/07`).

---

## Why this problem, in numbers

- **1,034** US construction workers died on the job in 2024 — the deadliest private industry, at
  **9.2 fatalities per 100,000 FTE** against an all-industry rate of 3.3. [R2]
- **389** of those were falls, slips and trips, and **95.9%** of those were falls to a lower level.
  Construction accounts for **48.8%** of all fatal falls in US private industry. [R2][R3]
- Fall protection (29 CFR 1926.501) has been OSHA's most-cited standard for **16 consecutive fiscal
  years** — 4,041 violations in preliminary FY2026 data, more than twice the second-ranked standard.
  Scaffolding (1,725) and ladders (1,659) are also in the top five. [R1]
- **357** fatal struck-by-propelled/falling/suspended-object injuries were recorded across all US
  industries in 2024, of which **282** were struck by a falling object. [R2]
- A serious violation now carries a maximum penalty of **$16,550**; willful or repeated up to
  **$165,514**; failure to abate **$16,550 per day**. [R9]

The "Focus Four" (falls, struck-by, electrocution, caught-in/between) account for roughly three-fifths
of construction deaths — and most of them are preceded by conditions a camera can observe: an
unprotected edge, a worker under a load, a missing guardrail, a ladder at the wrong angle.

That is the entire premise of the product. It is also why the design spends more effort on
*precision and evidence* than on model architecture.

---

## The five decisions this design makes

1. **It is an evidence-and-reasoning system, not a detector zoo.** Raw detections are weak evidence.
   Value comes from geometry, temporal persistence, and a rule layer that turns "person + no helmet +
   inside zone 3 for 4 seconds" into a defensible event.
2. **Precision first, then recall.** A system that cries wolf is worse than no system, because it
   converts a safety tool into noise people learn to ignore. MVP ships at an alert-level operating
   point of ≥85% precision, and every detection is gated on measured performance before it is
   switched on.
3. **Three-valued compliance logic.** Every judgement is `compliant` / `non-compliant` / `unknown`.
   Only `non-compliant` alerts. Most field false positives are `unknown` (occluded, too small, out of
   frame) being wrongly treated as violations.
4. **No worker identity by default.** Anonymous, short-lived track IDs. No face recognition, no
   cross-camera re-identification, no per-worker scoring. Both an ethical position and the main legal
   shield — see `docs/05-privacy-and-compliance.md`.
5. **Edge-first on portable runtimes.** Inference and alerting run on-site and survive uplink loss. No
   dependence on a managed vision appliance; that market segment has already been withdrawn twice in
   two years.

## What the research changed

Nine findings from the literature, the standards, the arithmetic, and the (thin) published field
evidence materially shaped this design. Each is a place where the obvious design is the wrong one.

1. **The reasoning layer, not the detector, produces the precision.** A hybrid detector + reasoning
   pipeline cut false alarms on real construction footage from **18.6% to 4.1%** while keeping an
   **89.2%** detection rate [R25]. Budget accordingly: the rule engine, temporal logic, and
   commissioning workflow are the product.
2. **Most "no PPE" false positives are really "I can't see".** A 40-pixel worker behind rebar is not a
   violation. Forcing binary compliance labels is the root cause of alert fatigue — hence three-valued
   logic with an explicit `unknown`, and an abstention rate reported as a safety metric.
3. **Pixel distance is not metric distance.** Monocular ground-plane estimates carry ~0.3–0.9 m of
   error that grows roughly quadratically with range [R24][R26]. Proximity rules therefore threshold
   on probability bands, and cameras without valid calibration are demoted to screening-grade only.
4. **Public PPE datasets are a starting line, not a solution.** Cross-dataset results sit around
   mAP@50 ≈ 0.55–0.70 [R18][R19]. Nothing substitutes for 2,000–5,000 frames from the actual site,
   and the highest-value images on any site are the *hard negatives* — rebar, netting, tarps,
   reflections, empty vests on fences.
5. **Synthetic data is a minority supplement.** A fixed-budget study found the apparent benefit of a
   10% synthetic admixture in construction PPE was not stable across reruns, and pure synthetic
   training performed poorly [R27]. Use it for rare geometry; validate with repeated seeds.
6. **High-visibility vests are usually not a federal OSHA requirement.** 29 CFR 1926.98 remains
   reserved; federal rules bite for flaggers and for excavation workers exposed to traffic, otherwise
   via the General Duty Clause or site policy [R8]. A product that labels every vest alert "OSHA
   violation" is wrong in a way a competent safety officer will notice.
7. **This market's outcome claims are mostly unauditable.** Widely repeated figures like "64%
   reduction in risk" carry no stated methodology, baseline, or sample [R31]. The counter-position is
   measurement transparency: pre-registered metrics, confidence intervals, published failures.
8. **The EU AI Act high-risk deadline moved to 2 December 2027** (Reg. (EU) 2026/1744), while the
   prohibitions — including workplace emotion recognition — have applied since February 2025
   [R41][R15]. That is a runway to build to the standard, not a licence to ignore it.
9. **The hard hat, not the vest, sets the camera requirement.** A head region needs 24 px and is
   ~13% of body height, so a helmet verdict needs a ~180 px person — about 16 m of standoff for a
   1080p camera at 60°. Most existing site cameras resolve 40–75 px people at yard range: enough to
   see a person, not enough to say anything about their head. Cameras that cannot meet the gate are
   reported as coverage gaps rather than silently producing abstentions. The arithmetic is executable
   (`tools/camera_audit.py`), so a customer conversation about "we already have 40 cameras" becomes a
   per-camera capability table instead of an argument.

## Document map

| Doc | Contents | Read if you are… |
|---|---|---|
| [`docs/01-system-design.md`](docs/01-system-design.md) | Architecture, processing pipeline, rule engine, alert lifecycle, configuration, deployment, sizing, cost, roadmap, resolved open questions | Engineering, product, architecture review |
| [`docs/02-detection-catalogue.md`](docs/02-detection-catalogue.md) | Every candidate detection: what is measured, legal basis, method, failure modes, feasibility grade, MVP status | Engineering, safety, sales scoping |
| [`docs/03-ml-and-data-strategy.md`](docs/03-ml-and-data-strategy.md) | Model stack, three-valued logic and calibrated abstention, datasets, labelling economics, synthetic data, drift, versioning | ML team |
| [`docs/04-evaluation-and-pilot.md`](docs/04-evaluation-and-pilot.md) | Metric definitions, measurement protocol, acceptance gates, shadow-mode pilot design, statistical caveats | Safety leads, pilot sponsors, investors doing diligence |
| [`docs/05-privacy-and-compliance.md`](docs/05-privacy-and-compliance.md) | GDPR / EU AI Act, POPIA (South Africa), US biometric law, worker notice, DPIA outline, engineering controls | Legal, DPO, HSE leadership |
| [`docs/06-references.md`](docs/06-references.md) | Annotated source list with links | Anyone checking a claim |
| [`docs/07-implementation.md`](docs/07-implementation.md) | The reference implementation: what it covers, the design changes writing it forced, how to extend it | Engineering, reviewers |
| [`docs/08-annotation-manual.md`](docs/08-annotation-manual.md) | Label specification, worked examples, ambiguity register, inter-annotator agreement gate | Annotators, ML, safety review |
| [`docs/09-camera-audit-workbook.md`](docs/09-camera-audit-workbook.md) | Camera capability arithmetic, grading A–D, calibration error, privacy checks, remediation costing | Solutions engineering, customer sponsors |
| [`docs/10-operating-the-pilot.md`](docs/10-operating-the-pilot.md) | The weekly review: how to read the report, the decision rules, what it cannot tell you, phase-gate criteria | Safety leads, pilot sponsors |
| [`docs/11-perception-contract.md`](docs/11-perception-contract.md) | The wire format between any detector and the engine: units, seven integration checks, clock and calibration handoff | ML, integrators, commissioning engineers |

## What this package deliberately does *not* claim

- That vision alone can detect every OSHA violation. Many — respiratory protection fit,
  lockout/tagout, trench protective-system adequacy — are not reliably observable from a fixed camera,
  and pretending otherwise creates false assurance, which is itself a safety harm.
- That a three-month pilot can demonstrate a reduction in injury rates. It cannot; the sample is far
  too small (the arithmetic is in `docs/04-evaluation-and-pilot.md` §3.1). Measure leading indicators
  instead.
- Any vendor-style outcome number ("64% reduction in risk", "95% accuracy") without a stated
  methodology. Those claims are endemic in this market and mostly unauditable [R31].

## Status

Design complete; reasoning layer, calibration geometry, audit store, the measurement/reporting loop
and the triage export implemented and tested (`engine/`, 260 tests). Not implemented: video ingest, any neural network, authentication, central
aggregation, alert delivery — see the honest table in `docs/07-implementation.md` §1.

Two numbers from building it, because they change what a customer should be told:

- **A calibration is worth 0.21 m, not 0.04 m.** On a realistic eight-point survey the fit residual is
  0.04 m and the held-out error is 0.21 m, with one corner at 0.56 m — which is why the edge rule
  abstains near its threshold instead of asserting a distance it cannot defend.
- **Least squares hides a bad survey point rather than exposing it.** The point with the largest
  residual was not the wrong one. The store and the calibration tool both report what they cannot
  prove, and nothing else.
- **Three of nine dismissals in the synthetic pilot contradict the camera's own measurements** —
  a supervisor dismissing for occlusion at occlusion 0.08, a lighting problem in bright sun. Those
  are flagged and kept out of the training set, because a contradicted label teaches the model to
  reproduce the mis-click.

The demo is worth two minutes: `demo/index.html` shows an alert queue where **dismissal requires a
reason code**, a panel listing what the system *declined* to alert on and why (4,503 abstentions in
the demo scenario), per-camera coverage against a 60% gate, and a scenario where the correct output is
silence.

Next: the Phase 0 discovery items in `docs/01-system-design.md` §12 — camera audit, detection
shortlist sign-off, labelling pilot with inter-annotator agreement, ground-truth capture, DPIA,
hardware benchmark, pilot agreement — and, in parallel, a real detector behind the `Track` interface.

## Licence

MIT (see `LICENSE`). The regulatory analysis in `docs/05-privacy-and-compliance.md` is engineering
guidance, not legal advice.
