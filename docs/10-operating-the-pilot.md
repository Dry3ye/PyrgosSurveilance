# 10 — Operating the Pilot: the weekly loop

Status: Phase 0 → Pilot · Owner: safety lead + solutions engineer
Tooling: `tools/report.py`, `tools/seed_pilot.py` (synthetic), `engine/metrics.py`

> A pilot is not a demo that runs for twelve weeks. It is a measurement programme with a fixed
> weekly rhythm: read the numbers, make one decision per finding, and change exactly one thing at a
> time so the next week's numbers mean something.

---

## 1. The weekly hour

One hour, same time each week, four people: the site safety lead, the supervisor who receives the
alerts, the solutions engineer, and (fortnightly) the sponsor.

| Minute | Item | Output |
|---|---|---|
| 0–10 | Read the report top to bottom, including §5 (what the system declined) | shared understanding of the week |
| 10–25 | Walk §6, the decisions list, in priority order | one owner and a date per decision |
| 25–40 | Pull 5 dismissed alerts at random and look at the evidence frames together | a shared judgement of the reason codes |
| 40–55 | Agree the **single** configuration change for next week | a config diff, reviewed |
| 55–60 | Note anything that went into the ambiguity register | updated `docs/08` §7 |

The rule that makes this work: **one change per week**. Two changes in one week and you cannot tell
which one moved the precision, which means you have learned nothing and spent a week doing it.

---

## 2. Reading the report

Generate it with `make report` (or `python3 tools/report.py <store>`). Six sections, in the order
they should be argued about.

### §1 Headline

Every figure carries its denominator. The one to read first is not precision, it is
**"judged by a supervisor"**. If that is a small fraction of alerts raised, nothing below it means
anything yet — the pilot is producing video, not data.

### §2 Response

Time from an alert to the first thing a human did about it — acknowledged, actioned, closed or
dismissed. All four count. A supervisor who walks over and fixes the scaffold without pressing
*acknowledge* has responded, and a metric that scores that as neglect is measuring button
discipline.

The number that matters is **"no human response"**. Above roughly a quarter, either the route is
wrong (nobody watches that channel) or the volume is already past what the shift can absorb. Both
are fixable. Neither is fixed by adding detections.

### §3 By rule

Precision per rule with a 95% Wilson interval. The decision rules are driven by the interval, not
the point estimate, because with a handful of alerts the point estimate is noise in both directions:

| Interval | Point | Decision |
|---|---|---|
| Upper bound **below** 85% | any | **Demonstrated failure.** Fix the rule or switch it off. |
| Point below 85%, interval not settled | low | **Watch.** One more batch like this and it fails. |
| Point above 85%, lower bound below | high | **Keep, but do not quote it.** Not yet demonstrated. |
| Lower bound above 85% | any | **Demonstrated.** Safe to describe to a customer. |

That last row is the only one that entitles anyone to say "our precision is X". Everything above it
is a hypothesis with a sample size attached.

### §4 By camera

Coverage — the fraction of person-assessments that could be decided at all — **per camera, never
averaged**. Below 60% the camera is not adequate for the rules bound to it, and the fix is physical:
re-aim, longer lens, or a second camera (`docs/09`). A camera that mostly abstains is not a
conservative camera; it is an unmonitored area with a green tick on it.

### §5 Why the system declined to alert

The abstention breakdown. This is the section that makes the other five honest, and it is the one
that gets cut when someone turns the report into a slide. Two readings matter:

- **A rising `occluded` share** on one camera usually means something changed in the yard —
  a material stack grew, a container moved. That is a camera-placement problem, and it is invisible
  without this table.
- **A rising `absent_low_confidence` share** on one rule usually means the model is drifting on that
  attribute (new helmet colour, new lighting). That is a retraining trigger.

### §6 Decisions

The generator writes these from the thresholds above. They are proposals, not instructions: the
safety lead can override any of them, and the override is recorded. A decision list that nobody
ever disagrees with is a decision list nobody reads.

---

## 3. The thresholds, and where they come from

| Threshold | Value | Source | What it means |
|---|---|---|---|
| Alert precision floor | **85%** | `docs/01` §2 | Below this, a supervisor starts ignoring the queue |
| Coverage gate | **60%** | `docs/09` §8 | Below this the camera's abstentions dominate its alerts |
| Response SLA | **300 s** | `docs/01` §5.4 | P1 escalates if nobody picks it up |
| Alert volume | **~6 / hour** | judgement, `docs/01` §11 | Above this, triage becomes intuition |
| Minimum sample to quote | interval lower bound > floor | this document | Statistics, not policy |

These are deliberately few. A pilot with fifteen KPIs has no KPIs.

---

## 4. What the report cannot tell you

Say this out loud in the meeting, every week, because someone will otherwise forget:

- **Recall is not measured here.** A hazard nobody noticed leaves no trace in the store. Estimating
  recall requires the separate protocol in `docs/04` §3 — sampled manual observation of the same
  zones, compared against what the system raised.
- **Precision is a proxy from operator behaviour**, biased by which reason code is quickest to
  click. The direction of the bias is stated in the report header.
- **Absence of alerts is not absence of hazards.** A quiet week after a configuration change is as
  likely to be a broken rule as a safe site. `make validate` catches the config half; the
  five-random-dismissals review catches the rest.
- **Nothing here is a legal finding.** The output is an observation with evidence, for a competent
  person to judge (`docs/02` §8).

---

## 5. Closing the loop into the model

Dispositions are the only labelled data the system generates for free, and they are only useful if
they leave the database:

1. **Weekly**, run `make triage`. It writes `out/triage/` — `triage.jsonl` for the annotation tool,
   `triage.csv` for the safety lead, `manifest.json` with the counts and the dataset hash.
2. **The export routes the work itself**, so the hour is spent on decisions rather than sorting:
   `false_positive_model` → ML; `false_positive_occlusion` / `false_positive_lighting` → envelope or
   camera; `false_positive_zone_polygon` → configuration; `legitimate_exception` → rule logic (an
   exception dismissed every week is a missing rule, not a nuisance); `duplicate` → dedupe;
   no reason code → the supervisor, with the frame attached.
3. **Resolve the conflicts before the data goes anywhere near a model.** The export flags reason
   codes that contradict the recorded measurements — occluded at occlusion 0.08, a lighting problem
   in bright sun, a "model error" on a subject too small to have been asserted at all. On the
   synthetic pilot these are 3 of 9 dismissals, which is roughly the rate to expect in week one.
   A contradicted label is worse than no label: it teaches the model to reproduce the mis-click.
4. **Monthly**, the accumulated frames become a challenger training set, versioned and hashed
   (`docs/08` §8). A model that beats the incumbent on the *held-out site* data is a candidate.
5. **Never** tune a threshold on the same week you evaluate it. The report is a measurement; the
   next week is the test.

---

## 6. Escalation when the pilot is going badly

| Symptom | Likely cause | First move |
|---|---|---|
| Precision falling on one rule only | the rule, not the camera | check its dismissals for one dominant reason code |
| Precision falling across all rules on one camera | scene change or lens contamination | pull 10 frames, look, then re-audit (`docs/09`) |
| Coverage falling with no alert change | something is now occluding the view | walk the yard, compare against the survey photos |
| Alerts rising, responses flat | volume past staffing | raise persistence windows before anything else |
| Nobody dispositions anything | route or incentive problem | fix process before touching the product |
| Every P1 escalates | nobody is watching in real time | stop calling it real-time; it is a review tool until staffing changes |

That last row is the one to be honest about in a steering meeting. If the site cannot staff a
real-time response, the honest product is a shift review with evidence clips — not a system that
promises four seconds and delivers a queue nobody opens.

---

## 7. Phase-gate criteria for leaving the pilot

Agree these before week 1, or the pilot has no end condition:

- [ ] ≥ 85% precision on at least three rules, with the interval lower bound above the floor
- [ ] every camera above the 60% coverage gate, or removed from the rule set with a written reason
- [ ] ≥ 80% of alerts picked up within the SLA, over four consecutive weeks
- [ ] zero unresolved P1s older than one shift
- [ ] the ambiguity register has been triaged and closed out
- [ ] the customer can state, unprompted, what the system does *not* detect
- [ ] a signed decision on expansion, with the price attached to the coverage gaps found in `docs/09`

The last two are the ones that predict whether the deployment survives contact with a real health
and safety audit. They are also the ones a vendor cannot fake.
