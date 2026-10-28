# 09 — Camera Audit Workbook

Status: Phase 0, week 1 deliverable · Owner: solutions engineering + safety lead
Tooling: `tools/camera_audit.py` · Template: `config/cameras/survey-template.csv`

> **The one-paragraph version.** Whether existing cameras can carry this product is decided by
> arithmetic, not by opinion. A hard-hat verdict needs a person to be about **180 px tall** in the
> image, because the head is ~13% of body height and the head region needs 24 px. On a 1080p camera
> with a 60° lens, 180 px happens at about **16 m**. Most site cameras are installed to see a *yard*,
> not to see a *helmet*, so they resolve 40–75 px people at 40 m: enough to know somebody is there,
> not enough to say anything about their head. Run this audit before promising detection coverage,
> and let it price the cameras.

---

## 1. Why an audit rather than a site walk

Three claims that are easy to make and expensive to be wrong about:

1. *"We already have 40 cameras."* Camera count is not coverage. A camera pointed at the whole yard
   is a security camera; a camera that resolves a head is a safety sensor. The audit converts count
   into capability.
2. *"It's 4K, so it's fine."* Resolution helps linearly, and distance hurts linearly, so a 4K camera
   buys roughly double the standoff of 1080p — not the six-fold people expect from the pixel count.
   See §3.
3. *"We'll tune it later."* Nothing in the tuning loop recovers information that was never sampled.
   A camera that resolves an 8-pixel head produces abstentions forever; the abstention counter will
   be honest about it (see `docs/07` §5), but by then the pilot has a reputation problem.

The audit output is not a score. It is a per-camera statement of **what that camera is allowed to
claim**, which is the same question the reasoning layer asks at runtime (`docs/01` §3.4).

---

## 2. Run order

| Step | What | Who | Output |
|---|---|---|---|
| 1 | Export camera inventory from the VMS (vendor, model, resolution, lens, mount) | IT / security | inventory list |
| 2 | Walk the site; for each camera record mounting height, aim, and the ground distance to the **far edge** of the zone it must cover | solutions engineer | survey rows |
| 3 | Run `python3 tools/camera_audit.py survey.csv` | solutions engineer | grades A–D |
| 4 | Verify a sample against real stills: pick 3 frames per camera at the target distance and check measured person boxes against the predicted pixel height | ML engineer | arithmetic check |
| 5 | Walk the legal/privacy checks in §7 | safety lead / DPO | go / no-go per camera |
| 6 | Agree the remediation list and its cost with the customer | account lead | priced scope |

Step 4 is the one teams skip. It is also the one that catches a lens that has been changed, a camera
that has been re-aimed since the drawing, or a VMS that is silently downscaling a 4K stream to 720p
before it reaches the recorder.

---

## 3. The arithmetic (and why it surprises people)

A camera of width `W` pixels, horizontal field of view `θ`, at ground distance `d`, gives:

```
px_per_m     = W / (2 · d · tan(θ/2))
person_px    = 1.75 m × px_per_m          (a median standing worker)
head_px      = person_px / 7.5
torso_px     = person_px × 0.30
```

The requirement comes from the runtime envelope in `engine/compliance.py`, not from this document —
so the audit and the product cannot disagree:

| Attribute | Min person px | Min region px | Implied person px | Binding? |
|---|---|---|---|---|
| **helmet** | 60 | 24 (head) | **180** | **yes — this sets the standoff** |
| vest | 70 | 40 (torso) | 133 | no |
| harness | 120 | 60 (torso) | 200 | Phase 2 |
| glasses | 160 | 18 (face) | 160 | Phase 3 |
| gloves | 180 | 22 (hand) | 244 | Phase 3 |

Two consequences that matter to a customer conversation:

- **The helmet rule is the constraint, not the vest.** The torso is a bigger part of the body than
  the head, so a 133 px person supports a vest verdict while the helmet is still unassertable. Any
  deployment plan that budgets resolution for "a vest" and assumes a helmet comes free of charge is
  wrong by a factor of 1.4 in distance.
- **The person gate and the region gate can disagree.** A 720p dome at 26 m produces a 62 px person:
  it passes the 60 px person gate and still fails the 24 px head requirement. This is the case that
  produces a dashboard full of "helmet: unknown" and no alerts.

Standoff implied by the helmet requirement, for common optics:

| Resolution | 48° hFOV | 60° hFOV | 70° hFOV |
|---|---|---|---|
| 1280×720 | 14 m | 11 m | 9 m |
| 1920×1080 | 21 m | 16 m | 13 m |
| 2560×1440 | 28 m | 22 m | 18 m |
| 3840×2160 | 42 m | 32 m | 27 m |

`d = 1.75 · W / (360 · tan(θ/2))`, from the 180 px person requirement.

Read that table as: *a 1080p camera covers a 16 m cone at helmet accuracy.* If the gate is 30 m from
the nearest mount, that camera is a people-detector, and the site needs a 4K camera, a longer lens,
or a second camera at the gate. This is the single most useful number in the whole workbook.

> Arithmetic is a survey estimate: it ignores perspective foreshortening, mounting height and lens
> distortion, and it assumes a person standing roughly square to the camera. Step 4 exists to keep it
> honest. Where measured pixels disagree with predicted pixels by more than ~15%, believe the stills
> and fix the survey.

---

## 4. Survey fields

One CSV row per camera. `camera_id` is the key used in `config/site/*.yaml`, so it must match exactly.

| Field | Meaning | Notes |
|---|---|---|
| `camera_id` | stable ID, e.g. `cam-01` | never reuse an ID for a different mount point |
| `name` | human location | |
| `resolution` | `WxH` as **delivered to the analytics**, not the sensor spec | check for VMS downscaling |
| `fps` | delivered frame rate | below 12 fps makes proximity and fall logic unreliable |
| `mounting_height_m` | lens height above the walking surface | affects homography quality and perspective bias |
| `hfov_deg` | horizontal field of view | from the lens datasheet or measured |
| `distance_to_zone_m` | ground distance to the far edge of the required coverage | worst case, not average |
| `sigma_m` | measured homography error in metres, blank if not calibrated | see §5 |
| `homography` | `yes` / `no` | whether a ground-plane mapping has been solved |
| `notes` | condition, access, contamination, obstructions | |

Additional observations to record in `notes`, because they change the grade even when the arithmetic
is fine: intermittent lens contamination (dust, overspray), direct low sun at shift change, thermal
plume from a plant room, a light tower that blows out half the frame at night, a fence that vibrates
in wind, and any known blind spot behind a material stack.

---

## 5. Calibration is a separate capability from resolution

Metric rules — edge proximity, exclusion distance, crane swing radius — need a ground-plane
homography **and a measured error**. Without the error the rule must not exist, because a distance
with unknown error is a number, not a measurement (`docs/02` D04).

How to measure `sigma_m` — the tool does steps 3–4 for you:

```bash
python3 tools/calibrate.py --template > survey.csv     # label,image_x,image_y,ground_x,ground_y
python3 tools/calibrate.py survey.csv                  # per-point errors, held-out RMS, verdict
python3 tools/calibrate.py survey.csv --yaml           # paste the result into config/site/
```

1. Pick 6–10 ground points spread across the intended coverage, at both near and far range.
2. For each, read the pixel coordinate and the true site coordinate (tape or surveyor's mark).
3. The tool solves the homography on all points and computes **leave-one-out** error — it refits
   without each point in turn, so every reported error is a genuine prediction.
4. The number to put in the site file is the held-out RMS, not the fit residual. Expect the gap to
   be large: an eight-point survey with ~2 px of measurement noise gives a 0.04 m fit residual and a
   0.21 m held-out error.
5. Repeat after any re-aim, lens change or firmware update that touches the image pipeline.

Two things the tool will tell you that a spreadsheet will not:

- **Which corner is worst.** Above, the RMS reads 0.21 m while one corner is out by 0.56 m. The rule
  fires everywhere except where the geometry is worst, so the worst point is the one to fix.
- **Whether a point is wrong.** Least squares spreads one bad measurement across the whole fit, so the
  bad point is usually *not* the one with the largest residual. The tool tests whether dropping a point
  collapses the fit at all the others, and only names a suspect when that evidence is unambiguous.

Practical guidance:

- Under **0.5 m** RMS: edge proximity at 1.5 m is defensible. This is the `max_sigma_m` in the MVP rule.
- **0.5–1.0 m**: observation-only. The rule reports `calibration_too_coarse` and does not fire.
- Over **1.0 m**: treat as uncalibrated. Adding control points usually beats re-aiming; a camera at
  8 m mounting height looking down steeply calibrates far better than one looking across the site at
  a shallow angle.
- Wide-angle and fisheye lenses need undistortion **before** the homography, or the error varies
  across the frame and a single `sigma_m` is a fiction.

The audit prints `UNAVAILABLE (calibration error ±0.6 m exceeds ±0.5 m)` for the middle case rather
than silently degrading, because a site that believes it has edge coverage and does not is worse off
than a site that knows.

---

## 6. Grades and what each one authorises

| Grade | Meaning | Authorised claims | Remediation |
|---|---|---|---|
| **A** | MVP PPE attributes resolvable at the required distance **and** calibration good enough for metric rules | PPE absence, edge proximity, exclusion zones | none |
| **B** | PPE resolvable; no usable calibration | PPE absence only | 4-point survey, or accept observation-only |
| **C** | Only some attributes resolvable (usually vest, not helmet) | **only** the attributes that pass; the rest are `unknown` | re-aim, longer lens, or add a near-field camera |
| **D** | No MVP attribute resolvable at the required distance | nothing beyond person presence | relocate or replace; do not tune |

A C-grade camera is not a failure — it is a camera with a **narrower job**. Put it on the rules its
geometry supports and let the coverage report show the gap. What must never happen is a C-grade
camera being configured with the full rule set, because the result is a camera that looks deployed and
produces abstentions.

Worked example, from the shipped template (`config/cameras/survey-template.csv`):

| Camera | Resolution | Target distance | Person px | helmet | vest | Metric rules | Grade |
|---|---|---|---|---|---|---|---|
| cam-01 | 1920x1080 | 20 m | 146 | no (region too small) | yes | no | **C** |
| cam-02 | 2560x1440 | 12 m | 419 | yes | yes | yes | **A** |
| cam-03 | 1280x720 | 26 m | 62 | no (region too small) | no (person too small) | no | **D** |
| cam-04 | 3840x2160 | 40 m | 161 | no (region too small) | yes | no | **C** |

Grades — A:1 B:0 C:2 D:1. One camera should be dropped from the detection scope rather than tuned.
Note cam-04: a 4K camera covering the whole yard at 40 m gives a 161 px person and a 22 px head. It
will detect every worker and be unable to say anything about their head protection — which is exactly
the camera that gets ordered because "4K is plenty".

---

## 7. Legal, privacy and access checks (per camera)

Run these before the camera is added to the analytics scope. They are not optional footnotes; they
are the reason several cameras on any site will never be used, whatever their picture quality.

| Check | Requirement | Consequence if failed |
|---|---|---|
| **No private areas** | no view into toilets, changing rooms, rest areas, first-aid or prayer rooms | exclude the camera, or apply permanent masking |
| **Masking verified** | the mask is applied at capture, and the analytics scope is the masked stream | a mask applied at display only is not a mask |
| **Neighbouring property** | no view into a residential window or garden | legal exposure under GDPR/POPIA; re-aim |
| **Audio** | audio disabled at source | audio interception is a separate, serious legal regime (RICA in South Africa; consent rules elsewhere) |
| **Notice** | signage at the site entrance and in the induction | required for the legitimate-interest basis |
| **DPIA row** | camera listed in the DPIA with purpose and retention | no DPIA → no deployment |
| **Network** | analytics host can reach the stream without opening the camera to the internet | security review |
| **Access** | the stream is available to the pilot runtime, not only to the VMS console | common blocker: recorder-level lockout |
| **Retention** | evidence clips expire per policy (default 30 days) | see `docs/05` §6 |
| **Change control** | re-aims and lens changes invalidate calibration and must trigger a re-audit | silent calibration drift |

Two specifics worth stating plainly, because they come up in every pilot:

- **Do not put analytics on a camera that sees a neighbouring building's windows.** No amount of
  masking discipline survives an inquisitive neighbour; pick another mount.
- **Site records are personal information even when nobody is named.** A timestamped video of a
  worker is personal information under POPIA and GDPR. "We don't identify anyone" is a design
  property, not a legal exemption.

---

## 8. Site-level decision rules

After grading, the site falls into one of four postures. Agree which one before scoping the pilot.

| Posture | Condition | What to sell |
|---|---|---|
| **Reuse** | ≥ 60% of required zones covered by A/B cameras | pilot on existing hardware; add 2–4 cameras for the gaps |
| **Hybrid** | 30–60% covered, rest compromised by distance or lens | reuse for PPE, add cameras for metric rules and edges |
| **Greenfield detection** | < 30% covered | new camera plan; the audit's standoff table sizes it |
| **Observation-only** | cameras adequate but calibration impossible (vandal-prone mounts, frequent re-aims) | PPE and exclusion-zone observation, no distance claims |

The threshold is 60% because below it the abstention rate dominates the dashboard and supervisors stop
reading it — which is a worse outcome than no deployment (`docs/05` §3).

---

## 9. Cost model for remediation

Use the audit to price three options per failing zone, and put all three in front of the customer:

1. **Re-aim** (often free): moving a camera 5 m along a wall can halve the standoff. Cheapest by far;
   always evaluate first.
2. **Lens change** (~10–15% of a new camera): the same body with a narrower lens doubles the standoff
   for the covered zone, at the cost of a narrower view. Good for gates and laydown edges.
3. **New camera** (full cost plus cabling, mount, power, and a licence seat): usually the honest answer
   for yard-scale coverage, and the audit tells you the minimum resolution and lens to buy.

Do not buy PTZ cameras to solve a resolution problem on the assumption that the operator will zoom.
In practice the operator zooms when there is already an incident, which is exactly when a fixed,
audited camera would have helped.

---

## 10. Checklist (Phase 0 exit)

- [ ] Camera inventory exported and reconciled with the plan drawings
- [ ] Survey CSV complete for every camera proposed for the analytics scope
- [ ] `tools/camera_audit.py` run; grades recorded and attached to the discovery report
- [ ] Arithmetic verified against 3 real stills per camera at target distance
- [ ] Calibration error measured for every camera where a metric rule is proposed
- [ ] Privacy/legal checks completed per camera; excluded cameras documented with reasons
- [ ] Site posture agreed (reuse / hybrid / greenfield / observation-only)
- [ ] Remediation options costed; scope and price adjusted accordingly
- [ ] Baseline manual-observation rate measured for the same zones (the number the pilot must beat)
- [ ] Audit signed by the safety lead and the customer's sponsor
