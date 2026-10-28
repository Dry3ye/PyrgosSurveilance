# 05 — Privacy, AI Regulation and Compliance

Status: Phase 0 draft · Owner: product + legal counsel · **Not legal advice**

> This document is an engineering-informed regulatory map, written to produce design requirements.
> It is not a legal opinion. Every regime below must be reviewed by qualified counsel in each
> jurisdiction of deployment before go-live. Dates and thresholds in AI regulation have moved
> repeatedly in 2025–2026 and will move again.

---

## 1. The uncomfortable premise

A camera system that watches workers and reports on their behaviour is, legally and ethically, a
**workplace monitoring system**. That is true even when its purpose is protective, and the purpose
does not exempt it from data-protection law, worker consultation obligations, or AI regulation —
it only changes the balance in the proportionality assessment.

Three consequences drive the entire architecture:

1. **The system must be able to explain why it is proportionate**, in writing, before deployment.
2. **The system must collect as little as possible**, because every additional capability increases
   the regulatory surface. Capabilities are liabilities here.
3. **The worker must be told**, clearly, before they are on camera — and their representatives must
   be consulted where law or industrial relations require it.

The design answer is architectural, not procedural: `no identity, no continuous recording, no
profiling, no automated decisions about people.` Everything else in this document is detail on that
posture.

---

## 2. Regime map

| Regime | Applies when | What it demands of this system | Priority |
|---|---|---|---|
| **GDPR** (EU/EEA) | Any worker or data subject in the EU | Lawful basis, DPIA, minimisation, retention limits, transparency, security, processor contracts | P0 |
| **EU AI Act** (Reg. 2024/1689, as amended by **Reg. (EU) 2026/1744**) | Placing on market / putting into service in the EU | Prohibitions since 2 Feb 2025; Art. 50 transparency since 2 Aug 2026; Annex III high-risk duties from **2 Dec 2027** | P0 |
| **UK GDPR + ICO employment practices code** | UK deployments | Similar to GDPR; ICO expects a DPIA and explicit worker consultation | P1 |
| **POPIA** (South Africa, Act 4 of 2013) | SA deployments (likely first market) | 8 processing conditions, Information Officer, PAIA manual, retention, security, breach reporting | P0 |
| **RICA** (SA) | Only if audio is captured | Interception rules; **do not capture audio** | — |
| **Illinois BIPA** | Illinois workers; applies to "biometric identifiers" incl. face geometry | Written notice + consent, retention schedule, no facial recognition here | P1 |
| **Texas CUBI / Washington** | Texas / Washington workers | Same category of risk if biometrics are used | P1 |
| **CCPA/CPRA** | California workers | Notice at collection, access/deletion rights, purpose limitation, contracts with service providers | P1 |
| **Illinois HB 3773** (in force 1 Jan 2026) | Illinois employment decisions | Notice to employees that AI is used; no discriminatory effect. Implementing rules were withdrawn in June 2026, so the statutory duty stands alone [R42] | P2 |
| **Colorado SB 26-189** (Automated Decision-Making Technology Act, effective 1 Jan 2027; replaced the never-operative SB 24-205) | Colorado "consequential decisions" | Transparency duties — scope narrows sharply if the system makes no decisions about individuals [R42] | P2 |
| **US NLRA §7** | Unionised or protected concerted activity | Surveillance that chills concerted activity is an unfair labour practice; a strongly worded risk if the system is perceived as anti-union | P2 |
| **National OSH law** (e.g. OSH Act, SA OHS Act 85 of 1993, EU Framework Directive 89/391) | Always | The legitimate purpose; also the source of the duty to consult workers | P0 |

---

## 3. EU AI Act analysis

This is the regime most likely to change the product's requirements, so it is analysed in detail.

### 3.1 Is it a prohibited practice? (Art. 5)

**Emotion recognition in the workplace is prohibited** (Art. 5(1)(f)) except for medical or safety
reasons, and the exception is read narrowly: the Commission's July 2025 guidelines accept a specific
danger (for example operating dangerous machinery) as a possible safety reason, but not general
stress or fatigue monitoring, and the data may not be reused for performance assessment [R15].

**Design consequence — absolute:** no emotion inference, no "attention" or "engagement" scoring, no
fatigue inference from facial expression. If a future customer asks for drowsiness detection, that is
a separate, narrowly scoped, legally reviewed product — not a feature flag.

Real-time remote biometric identification in publicly accessible spaces for law enforcement is also
prohibited; irrelevant here only because we do not do biometric identification at all.

### 3.2 Is it high-risk? (Art. 6, Annex III)

Annex III point 4(b) covers AI intended "to monitor and evaluate the performance and behaviour of
workers." A safety-monitoring system observes worker behaviour; read literally, it is in scope.

The Art. 6(3) derogation can take an Annex III system out of high-risk **only if it poses no
significant risk of harm and does not materially influence decision-making**, and it falls into one
of the listed categories (narrow procedural task; improving a completed human activity; detecting
deviations from decision patterns without replacing human assessment; preparatory task). Critically,
**a system that performs profiling of natural persons is always high-risk.**

That last sentence is the design lever:

| Capability | Effect on classification |
|---|---|
| Anonymous tracks, no identity, no cross-camera linkage | Supports "does not materially influence decisions about a person" |
| No per-worker history or scoring | Supports "no profiling" |
| Alerts are observations routed to a human who decides | Supports "human assessment retained" |
| Automatic discipline, worker scoring, or ID-linked dashboards | **Materially influences decisions → high-risk, possibly prohibited-adjacent** |
| Emotion/fatigue inference | Prohibited outright |

**Recommendation: build to high-risk standards regardless**, and design out profiling so that the
customer has a defensible position. The cost of the controls below is modest; the cost of a
reclassification after go-live is not.

### 3.3 Timeline (as amended by the Digital Omnibus)

| Obligation | Date | Status |
|---|---|---|
| Art. 5 prohibitions (incl. workplace emotion recognition) | 2 Feb 2025 | In force |
| GPAI obligations | 2 Aug 2025 | In force |
| Art. 50 transparency (deployer must inform people they are interacting with/being exposed to AI) | 2 Aug 2026 | In force |
| Two additional Art. 5 prohibitions (NCII, CSAM generation) | 2 Dec 2026 | Pending |
| **Annex III high-risk obligations** (Arts. 9–15, 26 deployer duties, 27 FRIA) | **2 Dec 2027** | Deferred by Reg. (EU) 2026/1744 (was 2 Aug 2026) |
| Annex I embedded high-risk | 2 Aug 2028 | Deferred |

### 3.4 What high-risk compliance would require (build this anyway)

| Requirement | Product artefact |
|---|---|
| Art. 9 risk management system | Living risk register tied to rule catalogue |
| Art. 10 data governance | Dataset datasheets, label spec, bias/stratification analysis, provenance |
| Art. 11 + Annex IV technical documentation | Architecture doc, model cards, eval reports (this document set is the start) |
| Art. 12 record-keeping / logging | Immutable event + audit log, model/bundle hash per event |
| Art. 13 instructions for use, accuracy and limitations | Customer-facing limitations document; in-product "what this cannot see" |
| Art. 14 human oversight | Human-in-the-loop by design; no automated action on individuals |
| Art. 15 accuracy, robustness, cybersecurity | Evaluation protocol, drift monitoring, signed artefacts, pen test |
| Art. 17 quality management system | Release process, change control, incident process |
| Art. 26 deployer duties | Customer obligation set: use per instructions, assign oversight, monitor, retain logs, inform workers and their representatives |
| Art. 27 fundamental rights impact assessment (where applicable) | Template provided to customers in the public-sector / public-service case |
| Art. 43 conformity assessment + CE marking + registration | Only if classified high-risk; budget 6+ months |

Practical note: if the product is classified high-risk, **the customer becomes a deployer with its
own duties** (Art. 26), including informing workers and their representatives *before* putting the
system into service. Build that into onboarding as a hard gate, not a suggestion — a customer that
skips it creates liability for both parties.

---

## 4. GDPR (EU/EEA) and UK GDPR

### 4.1 Lawful basis

Video of identifiable workers is personal data. The workable basis is **legitimate interests**
(Art. 6(1)(f)), documented with a three-part test: the interest (preventing injury and death), the
necessity (no less intrusive means achieves the same coverage), and the balancing (worker
expectations, power asymmetry, safeguards).

**Do not rely on consent.** The EDPB is explicit that in the employment context consent is rarely
freely given because of the power imbalance [R13]. Consent-based deployments are fragile and give a
false sense of security.

Note that in several member states, works-council agreement (Betriebsrat in Germany, comité social
et économique in France) is *required* for monitoring technology, independent of GDPR. Plan for it
in the sales cycle; it can add 8–12 weeks.

### 4.2 DPIA — mandatory

Systematic monitoring of a workplace triggers a DPIA under Art. 35(3)(c) in most member states, and
the EDPB recommends a DPO where monitoring is systematic [R13]. The DPIA is a design gate, not a
document produced afterwards. Outline in §7.

### 4.3 Data minimisation and retention

EDPB Guidelines 3/2019 are the operative guidance: retention must be as short as necessary, the
guidelines suggest roughly 1–2 days as a starting point for security footage, with longer periods
requiring documented justification [R13][R30]. For this product:

- **No continuous recording by default.** Analyse in memory; persist only event clips.
- Event clips: **30 days** default for routine observations, extendable to 90 for a site with a
  documented basis; incident-linked clips retained under legal hold.
- Audit log of *actions* (who acknowledged what): 7 years, because it is not video and is needed for
  the safety record.
- Raw frames for training: separate, minimised, time-boxed, human-approved (see
  `03-ml-and-data-strategy.md` §4.2).

### 4.4 Purpose limitation

The single greatest compliance risk in this product category is **function creep**: footage captured
for safety, reused for productivity, discipline, or performance review. The EDPB and national
regulators treat this as a purpose-limitation breach. Enforce it technically:

- Separate roles for safety and HR; HR has no access by default.
- The audit log records every export and every view, so a repurposing attempt is visible.
- Contractual term: repurposing for performance management voids the deployment.
- No per-worker productivity metrics exist in the schema, so they cannot be produced on request.

### 4.5 Automated decision-making (Art. 22)

The system must not produce decisions with legal or similarly significant effects about a person.
Alerts are observations routed to a human. Keep it that way: no automatic sanctions, no automatic
escalation to HR, no "compliance score" per individual.

Note that a *per-zone* aggregate score is fine (it describes a place, a process, a plan), whereas a
*per-worker* score is not (it describes a person). That distinction should be enforced in the data
model: there is no `worker_id` table. There is `track_id`, which expires.

---

## 5. South Africa — POPIA (and RICA)

South Africa is a plausible first market for this project, so this section is deliberately practical.

**POPIA** (Act 4 of 2013, fully in force since 1 July 2021) applies to any processing of a
data subject's personal information by a responsible party domiciled in SA. CCTV of workers is
personal information.

**Eight conditions** (Chapter 3) and what they mean here:

| Condition | Requirement in practice |
|---|---|
| Accountability | Designate and register an **Information Officer** with the Regulator; document the processing |
| Processing limitation | Lawful basis: s.11(1)(f) legitimate interest (safety) is the workable one; consent is unreliable in employment because of the power imbalance. Collect the minimum |
| Purpose specification | Define the specific purpose up front — "prevent injury by detecting hazard exposures" — and tell workers before collection begins |
| Further processing limitation | No reuse for performance, productivity, or discipline without a new basis; purpose creep is a breach |
| Information quality | Keep records accurate; an incident record must be correctable |
| Openness | Notify workers (s.18): what, why, who accesses, how long, how to object. Signage at entrances, clause in contracts, content in induction |
| Security safeguards | s.19: encryption in transit and at rest, access control, audit logs, locked comms room |
| Data subject participation | s.23/24/25: access, correction, deletion/objection. **SA access requests must be answered within 30 days** |

Also relevant:

- **s.14 retention** — keep only as long as necessary; industry practice for CCTV is 30–90 days with
  incident footage retained until resolved.
- **s.22 breach notification** — notify the Regulator and affected data subjects as soon as reasonably
  possible after discovery (the Regulator's practice is 72 hours for qualifying breaches).
- **s.57 prior authorisation** — may be relevant if processing special personal information or unique
  identifiers for profiling. Our no-profiling design keeps this out of scope; verify with counsel.
- **Penalties** — administrative fines up to **R10 million**, plus criminal sanctions (up to 10 years
  imprisonment) for offences such as unlawful processing.
- **RICA** (Regulation of Interception of Communications Act) applies to interception of
  communications. Practical consequence: **disable audio**. There is no safety requirement that
  needs an audio channel, and adding one drags in a heavier regime.

The Information Regulator has been signalling firmer enforcement, including a draft Code of Conduct
on processing at gated accesses (Gazette 54594, 30 April 2026) that explicitly addresses CCTV and
biometric systems, purpose limitation, retention, and data-subject rights [R17]. Read it as
direction of travel even though it targets a different sector.

Also applicable: the **OHS Act 85 of 1993** creates the legitimate safety purpose and its own duties,
including consultation with health and safety representatives — which is the natural forum for
introducing the system.

---

## 6. US-specific exposures

**Biometrics.** Illinois BIPA is the highest-risk statute in the US for vision systems: "face
geometry" is a biometric identifier, requiring written notice, written release, a public retention
schedule, and consent, with a private right of action. Post-amendment damages are $1,000 (negligent)
or $5,000 (intentional/reckless) per person, limited to one recovery per person per collection method
[R16]. Texas CUBI (AG enforcement, up to $25,000 per violation) and Washington's law are similar in
kind. **The cheapest defence is to never compute a face template.** Our architecture does not, and
that should be a documented invariant with a test that fails the build if a face-embedding model
enters the bundle.

**Worker notice laws.** Illinois HB 3773 has been in force since 1 January 2026 [R42] and requires notice
to employees when AI is used in employment decisions, with a prohibition on discriminatory effect.
The implementing regulations were withdrawn in June 2026, so the statutory duty is enforced without
detailed guidance — favour a conservative, explicit notice. Colorado replaced its AI Act with
SB 26-189 (effective 1 January 2027), a narrower transparency regime focused on "consequential
decisions"; a system that makes no decisions about individuals is largely outside it, which is
another argument for P5.

**NLRA.** Employer surveillance that interferes with protected concerted activity is an unfair labour
practice. A camera system that captures union organising, or that is *perceived* as a tool against
workers, is a risk regardless of intent. Mitigations: publish the rules, exclude break and gathering
areas, commit in writing to non-use for discipline, and involve worker representatives.

**Recordkeeping interplay.** Do not let the platform become an OSHA 300 log. 29 CFR 1904 defines
what is recordable and who certifies it; the 8-hour fatality / 24-hour hospitalisation reporting
duties are human obligations [R10]. A safety observation is not a recordable case, and the product
must never blur the two in an export.

---

## 7. DPIA outline (use this as the template)

1. **Description of processing** — cameras, fields of view, resolution, retention, data flows, who
   sees what, where data is stored, sub-processors.
2. **Necessity and proportionality** — the hazard being addressed; why cameras are the least
   intrusive effective option; alternatives considered (more supervision, physical guarding,
   administrative controls); what has been deliberately *not* collected.
3. **Consultation** — workers, health and safety representatives, unions/works council; dates and
   outcomes; objections and how they were addressed.
4. **Risk assessment** — for each risk (function creep, chilling effect, misidentification,
   disciplinary use, data breach, discriminatory error, surveillance normalisation), likelihood,
   severity, mitigation, residual risk.
5. **Rights** — how access, objection, erasure and correction requests are handled; SLA; how a person
   is found in footage without facial recognition (answer: camera + time window + human review with
   redaction of others).
6. **Retention and deletion** — schedule per data type, automated enforcement, verification.
7. **Security** — encryption, access control, logging, key management, vendor access, incident
   response, penetration test results.
8. **Sign-off** — controller's DPO/Information Officer, and a review date.
9. **Prior consultation** — if residual risk remains high after mitigation, consult the supervisory
   authority (GDPR Art. 36).

A DPIA that cannot be written is a design that should not be built. If §2 or §5 is hard to fill in,
the problem is the product, not the paperwork.

---

## 8. Engineering controls (traceable to obligations)

| Obligation | Control | Where enforced |
|---|---|---|
| No biometric processing | Face-detection/embedding models blocked at bundle validation; test in CI | Model registry |
| Minimisation | No continuous recording; event clips only | Edge pipeline |
| Purpose limitation | No `worker_id`, no productivity metrics in schema; HR role cannot see video | Data model + RBAC |
| Retention | Per-datatype TTL, automated deletion, deletion verification job | Central plane |
| Transparency | Signage pack, induction module, in-app "what is monitored" page, per-camera purpose record | Onboarding |
| Worker rights | Request workflow: camera + date/time window → human review → redacted clip | Admin console |
| Accountability | Immutable audit log of views, exports, config changes, rule suppressions | Audit service |
| Security | TLS + mTLS, encryption at rest, signed model bundles, per-site keys, RBAC, pen test | Platform |
| Consultation | Works-council/union pack; deployment blocked until consultation recorded | Onboarding gate |
| AI Act Art. 12 logging | Event carries bundle hash, model versions, thresholds, rule version | Event schema |
| AI Act Art. 13 limitations | "What this system cannot see" document shipped with every deployment | Docs |
| NLRA / IR risk | Explicit non-disciplinary-use commitment; exclusion of break areas from coverage | Contract + zone config |

---

## 9. Worker notice — what it must say

Short, specific, and available in the languages actually spoken on site. Required content:

1. **That cameras are in use** and which areas they cover (with a map).
2. **What the system does** — detects hazard conditions (missing head protection, people in
   exclusion zones, blocked exits); it does not identify individuals.
3. **What it explicitly does not do** — no facial recognition, no audio recording, no productivity
   monitoring, no automatic discipline.
4. **Who sees the footage** (roles, not names) and **how long it is kept**.
5. **The legal basis** and the responsible party's identity and contact details.
6. **How to object, access, or complain**, and to whom (Information Officer / DPO / regulator).
7. **Where the full policy is.**

Distribution: site entrance signage, induction briefing with acknowledgment, employment contract
addendum for new starters, and a standing item in the health and safety committee.

Sample first line, deliberately plain:

> *"This site uses cameras to help prevent accidents. The cameras look for things like missing hard
> hats, people standing too close to moving plant, and blocked fire exits. They do not recognise
> faces, do not record sound, and are not used to check on how hard anyone is working."*

If that sentence cannot be written truthfully for a deployment, the deployment is wrong.

---

## 10. Liability posture

- **Decision support, not a safety guarantee.** Contract language must state that the system detects
  *some* conditions *some* of the time, that it is not a substitute for competent supervision, and
  that the customer remains responsible for its safety management system. Do not accept contract
  terms that make the system the primary control for a hazard.
- **No legal conclusions.** The product reports observations with evidence; it does not determine
  compliance, fault, or discipline.
- **Documented response.** The system records whether alerts were actioned. That is good for the
  customer (it demonstrates a functioning response process) and dangerous if ignored (it demonstrates
  knowledge of a hazard with no action). Reflect this in onboarding and in the weekly report.
- **Evidence and preservation.** Where an incident occurs, footage becomes potential evidence. Have a
  documented legal-hold procedure; understand spoliation duties in the relevant jurisdiction; note
  that automatic deletion of incident footage is a serious risk and should be blocked by hold.
- **Insurance.** Expect underwriters to ask for: camera coverage map, alert-to-action process, false
  positive handling, retention policy, and evidence of worker consultation. Being able to produce all
  five is a commercial advantage.

---

## 11. Pre-deployment compliance checklist

**Before any camera is installed**
- [ ] DPIA / POPIA assessment drafted and reviewed
- [ ] Legal basis documented (legitimate interest test, not consent)
- [ ] Information Officer / DPO identified and registered where required
- [ ] Worker consultation completed and minuted (works council / union / H&S reps)
- [ ] Notice text, signage, and induction material approved and translated
- [ ] Contract includes: non-disciplinary-use commitment, retention schedule, role separation,
      data-processing terms, sub-processor list, incident notification
- [ ] Processor agreements signed; cross-border transfer mechanism in place
- [ ] Camera placement reviewed: no toilets, change rooms, medical rooms, private property
- [ ] Audio capture disabled and verified disabled

**Before go-live**
- [ ] Purpose and coverage recorded per camera
- [ ] Retention configured and deletion job verified with a test
- [ ] Access roles tested: HR cannot view video; auditor is read-only
- [ ] Data-subject request workflow rehearsed end to end (one real request, redacted)
- [ ] Audit log verified immutable and exportable
- [ ] AI Act determination recorded: high-risk or not, and why (memo)
- [ ] Limitations document delivered to the customer
- [ ] Incident/breach response runbook agreed with the customer

**Ongoing**
- [ ] Quarterly access-log review
- [ ] Annual DPIA refresh, and on any material change (new rule, new model, new integration)
- [ ] AI Act monitoring: re-check classification as scope or law changes
- [ ] Retention compliance spot-check
