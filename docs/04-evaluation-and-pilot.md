# 04 — Evaluation and Pilot Design

Status: Phase 0 draft · Owner: safety + ML · Audience: pilot sponsors, safety leadership

This document exists to prevent the two most common ways this kind of project dies:

1. **The metric was mAP.** The model looked excellent offline, the site hated it by Thursday.
2. **The metric was injuries.** The pilot was statistically incapable of detecting an injury
   reduction, so a genuinely working system was cancelled for "no evidence of impact."

Both are avoidable with the protocol below.

---

## 1. Why standard CV metrics are the wrong instrument

| Metric | What it tells you | Why it is insufficient |
|---|---|---|
| mAP@50 | Detector quality on a fixed dataset | Aggregates over classes, sizes, lighting. A model can gain mAP while getting worse at the 80 px worker that matters |
| Frame-level precision/recall | Per-frame correctness | 25 fps × 20 min violation = 30,000 frames. Frame metrics are dominated by duration, not by events |
| Accuracy | Nothing here | The dataset is heavily imbalanced toward compliant states; 95% accuracy is achievable by always saying "compliant" |

The unit of value is the **event**: a hazard condition that a supervisor can act on. Measure there.

---

## 2. Metric definitions

### 2.1 Event matching

An alert matches a ground-truth event when **all** hold:

- same rule class and subject (e.g. `helmet` absence),
- same zone (or overlapping zones),
- same tracked subject — for single-subject rules — allowing for tracking fragmentation,
- temporal overlap ≥ 50% of the shorter interval, or a gap ≤ 10 s between them.

Two people without helmets at the same time in the same zone are two events.

### 2.2 The four numbers that matter

| Metric | Definition | Source |
|---|---|---|
| **Event precision** | TP / (TP + FP), from supervisor dispositions reconciled against ground truth | Disposition log + sampled audit |
| **Event recall** | TP / (TP + FN), where the denominator comes from independent human coding of sampled camera-hours | Sampled audit (§2.3) |
| **Alert load** | Alerts per camera-shift, and per 100 worker-hours | System telemetry |
| **Coverage** | Fraction of person-observations that were classifiable (`compliant` or `non_compliant`, not `unknown`) | System telemetry |

Plus two operational metrics that predict adoption better than either precision or recall:

- **Acknowledge rate** — % of P1/P2 alerts acknowledged within SLA.
- **Time to acknowledge** and **time to close** (median, p90).

### 2.3 Measuring recall honestly

Recall cannot be computed from the alert log — you cannot count what you never surfaced. It requires
ground truth over a sample of *all* footage.

**Protocol.** Each week, draw a stratified random sample of camera-hours: stratified by camera,
shift, and day-of-week, ~40 camera-hours/week during the pilot. A trained safety observer codes
every qualifying event in that footage, blind to system alerts, at 4–8× real-time playback
(a 1-hour segment costs 8–15 minutes of review). Compare against the system's alerts for the same
windows.

This is the most expensive part of evaluation and the only part that produces a defensible recall
number. Budget for it: **≈ 8–10 observer-hours per week per pilot site.**

---

## 3. Statistical honesty

Small samples produce confident nonsense. Use Wilson score intervals for proportions, and size the
evaluation before running it.

| Events observed | Precision estimate | 95% CI half-width |
|---|---|---|
| 50 | 0.85 | ± 0.10 |
| 100 | 0.85 | ± 0.07 |
| 200 | 0.85 | ± 0.05 |
| 400 | 0.85 | ± 0.035 |
| 1,000 | 0.85 | ± 0.022 |

Consequences for the pilot design:

- A **200-event** sample supports a claim like "precision is between 80% and 90%." That is enough to
  make a go/no-go decision.
- Distinguishing two rules that differ by 5 points at 90% precision needs roughly **1,000 events
  each**. Do not run that comparison at week 3.
- Any vendor claim of "95% accuracy" without a stated protocol, sample size, dataset composition and
  class breakdown should be treated as marketing. It is endemic in this category [R31].

### 3.1 Why injuries cannot be the pilot metric

Take a 150-worker site at a TRIR of 3.0 (roughly industry-typical for construction):

- 150 workers × 2,000 h = **300,000 exposure hours per year** → ~4.5 recordable injuries/year.
- A 12-week pilot is ~69,000 hours → **~1 recordable injury expected**.

Even a genuine 50% reduction would move the expected count from 1.0 to 0.5. There is no
statistical test with any power on that. Anyone claiming a statistically demonstrated injury
reduction from a single-site 3-month deployment is either not doing statistics or is measuring
something else (usually self-reported "at-risk events", which is a leading indicator and fine — as
long as it is labelled as such).

Vendor marketing in this market routinely cites large percentage "risk reductions" with no stated
methodology [R31]. Decline to compete on that axis; compete on measurement transparency.

---

## 4. Acceptance gates

A rule may leave shadow mode only when **all** gates pass on the pilot site.

| Gate | Threshold | Notes |
|---|---|---|
| Event precision | ≥ 0.85 (Tier-A rules), ≥ 0.75 (Tier-B) | 200-event sample minimum |
| Event recall | ≥ 0.80 (Tier-A), ≥ 0.60 (Tier-B) | From sampled audit |
| Alert load | ≤ 5 P1/P2 per camera per shift | Sustained over 2 weeks |
| Coverage | ≥ 0.60 of person-observations classifiable | Below this, the camera is not adequate — fix the camera, not the model |
| Latency | p95 < 8 s; P1 < 4 s | Instrumented |
| Disposition completeness | 100% of alerts have a recorded outcome | Process gate, not technical |
| False-positive causes documented | Top 3 causes per rule identified with a fix plan | Prevents "it's just noisy" as an answer |

**System-level gates** (apply to the whole deployment): coverage-gap alerts working; ≥ 72 h operation
through a simulated uplink outage; rollback tested; audit log complete and immutable; DPIA signed;
worker notice delivered and acknowledged.

---

## 5. Pilot structure

Four phases over ~12 weeks, on one site, with a pre-agreed decision at each boundary.

| Phase | Weeks | System state | What is measured | Decision |
|---|---|---|---|---|
| **0. Baseline** | 1–2 | Installed, no analysis | Current practice: incident/near-miss reports, observation audit rate, PPE compliance by manual walkthrough (3× / week) | Establish the comparator |
| **1. Shadow** | 3–6 | Full analysis, **no alerts to anyone** | Precision/recall per rule, latency, coverage, volume | Promote rules that pass gates; retire or fix those that do not |
| **2. Assisted** | 7–10 | Alerts to supervisors, explicitly non-punitive | Ack rate, time-to-ack, time-to-close, dismissal reasons, supervisor interviews | Tune thresholds and routing; confirm load is tolerable |
| **3. Live** | 11–12 | Alerts as part of the safety process | Same, plus leading indicators vs. baseline | Go/no-go for expansion |

**Why shadow mode is not optional.** Going live on day one with un-tuned thresholds guarantees a
first-week false-positive rate in the 15–25% range on real footage — which is precisely how you
teach a supervisor that the system is noise. Four weeks of shadow mode is cheap; a ruined first
impression is not recoverable.

**Pre-register.** Write down, before the pilot starts: the rules, the gates, the primary metric, the
sample sizes, and what result would cause you to stop. Publish it to the customer. This is unusual in
this industry and it is a large part of the value of choosing a system that will tell you when it is
wrong.

**Blinding and bias.** The safety observer coding the audit footage must not see system alerts.
Supervisors in assisted mode know the system is watching, which changes behaviour (Hawthorne
effect) — accept it, note it, and do not interpret a compliance improvement in weeks 7–10 as
evidence of prevention.

---

## 6. Outcome metrics for the pilot

Measure what a 12-week deployment can actually move:

**Primary (pre-registered):**

1. **High-risk exposure minutes per 100 worker-hours** in monitored zones — the closest available
   proxy for "how much risk was actually taken." Should fall.
2. **PPE compliance rate** in monitored zones, measured by the system *and* by independent manual
   walkthrough audit (two instruments, so the system cannot grade its own homework).
3. **Hazard dwell time** — median time a detected hazard condition persists before correction.
   Should fall; it measures the response system, which is what the customer is actually buying.

**Secondary:**

4. Near-miss / close-call reports per 100 workers per month (a leading indicator in OSHA's own
   framing [R11]). A *rise* here can be good — it may mean reporting culture improved.
5. Corrective actions opened and closed; time to closure.
6. Supervisor-reported usefulness and trust (structured interviews, not a smile sheet).
7. Alert load, acknowledge rate, dismissal mix.

**Explicitly not a pilot metric:** injury rate, TRIR, DART. Report them for context with the
power caveat in §3.1 stated in the same sentence. If the customer's board requires an injury claim,
the honest framing is: *"a multi-site, multi-year study is required; here is the design."*

---

## 7. Human factors

The alerting system is a socio-technical system; its failure mode is human, not statistical.

- **Alert fatigue threshold.** Published operational experience and the general alerting literature
  converge on the same practical guidance: a handful of actionable alerts per person per shift. The
  design budget (§6.3 of the system design) is ≤ 5 P1/P2 per camera-shift. Track it as a defect
  metric.
- **Trust is asymmetric.** It takes weeks to build and one bad afternoon to lose. Hence precision
  gates, shadow mode, auto-demotion of underperforming rules, and never shipping a rule that is
  "interesting" but noisy.
- **Non-punitive framing must be contractual, not aspirational.** Get a written commitment from site
  management that alerts will not be used as the sole basis for discipline. Without it, workers will
  defeat the system (hoods up, cameras blocked, vests hidden) and you will get worse safety data than
  before. Research on workplace surveillance resistance is unambiguous about this dynamic [R38];
  worker-acceptance studies in construction consistently find privacy risk and perceived control to
  be decisive [R33].
- **Consultation before installation.** In unionised or works-council environments this is a legal
  requirement in several jurisdictions (see `05` §4). It is also simply more effective: co-designed
  camera placement and rules produce fewer objections and better coverage.

---

## 8. Bias, equity, and composition effects

Three real risks worth naming:

1. **Small subcontractors.** Cameras cover the general contractor's workforce unevenly; small subs
   and short-duration trades are often the highest-risk population and the least likely to be
   captured or consulted. Coverage is not the same as risk coverage — audit which trades the system
   actually sees.
2. **Shift and lighting bias.** Night and winter shifts get systematically worse detection, which
   becomes systematically worse protection for the people working them. Report performance by shift,
   and treat a night-shift coverage drop as an equity issue, not a tuning issue.
3. **Appearance-linked false positives.** PPE and person detection can degrade for particular
   clothing, headwear, skin tone contrast under low light, and body size — especially with
   under-representative training data. Stratify evaluation where labels permit, and do not ship a
   rule whose error rate is materially different across visible subgroups without disclosure and a
   remediation plan.

---

## 9. Red-teaming protocol

Before go-live, run a structured adversarial review with the safety team:

- **Deliberate false positives**: workers carrying helmets, jackets on fences, hi-vis netting, a
  mannequin, a worker kneeling for 60 s.
- **Deliberate false negatives**: helmet under a hood, PPE removed on the blind side of a machine,
  a worker stepping behind a stack.
- **Operational defeat**: camera lens covered with tape, camera rotated 10°, network cable pulled,
  clock skewed by 40 minutes. Confirm each is detected as a coverage/integrity event within 60 s.
- **Process defeat**: alerts routed to a supervisor who is on leave; alert dismissed without action;
  suppression window left open for three weeks. Confirm escalation and audit catch each.

Document the results. A system that survives its own safety team's attempts to break it is a system
you can describe honestly to a customer's insurer.

---

## 10. Pilot report template

Deliver at week 12, in this order:

1. **What we deployed** — cameras, rules, versions, thresholds, and what we deliberately did not
   deploy.
2. **Performance per rule** — precision, recall, sample sizes, confidence intervals, stratified by
   shift and camera. Including the rules that failed.
3. **Coverage** — where the system was blind, why, and what it would cost to fix.
4. **Operational load** — alerts per shift, ack rates, dismissal taxonomy, top false-positive causes.
5. **Leading indicators** — vs. baseline, with the Hawthorne caveat stated.
6. **Incidents and near-misses** during the pilot, and whether the system saw them (this section is
   the most valuable and the most uncomfortable).
7. **What changed in the safety process** — because if nothing changed in the process, the tool
   changed nothing.
8. **Recommendation and cost to expand**, including the honest per-site tuning burden.
