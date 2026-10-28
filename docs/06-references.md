# 06 — References

Sources are numbered as cited in the other documents. All links were live at the time of writing
(October 2026). Regulatory citations are to the text as published; where a paywalled or secondary
source is used, that is noted.

---

## Regulation and standards — United States

**[R1] OSHA, Top 10 Most Frequently Cited Standards (preliminary FY2026).**
https://www.osha.gov/top10citedstandards · https://www.safetyandhealthmagazine.com/fall-protection-remains-atop-oshas-annual-top-10-list-of-most-frequently-cited-standards/
Fall protection — general requirements (1926.501) led for the 16th consecutive year with 4,041
violations; scaffolding (1926.451) 1,725; ladders (1926.1053) 1,659; fall protection training
(1926.503) 1,273; eye and face protection (1926.102) 1,120. Used in `README`, `02`.

**[R2] U.S. Bureau of Labor Statistics, National Census of Fatal Occupational Injuries, 2024**
(released 19 Feb 2026). https://www.bls.gov/news.release/cfoi.nr0.htm
5,070 total fatal work injuries; **1,034 in construction** (rate 9.2 per 100,000 FTE); 389 fatal
falls/slips/trips in construction; 357 fatal struck-by propelled/falling/suspended object injuries
(282 struck by a falling object). Used throughout.

**[R3] BLS, "National Safety Stand-Down highlights fall hazards in construction"** (May 2026).
https://www.bls.gov/opub/ted/2026/national-safety-stand-down-highlights-fall-hazards-in-construction.htm
95.9% of construction fall deaths were falls to a lower level; construction accounts for 48.8% of all
private-industry fatal falls. Used in `README`, `02`.

**[R4] OSHA Construction eTool — Struck-By.**
https://www.osha.gov/etools/construction/struck-by
Approximately 75% of struck-by fatalities involve heavy equipment. Used in `02`.

**[R5] 29 CFR 1926.1425 — Keeping clear of the load; 1926.1424 — Work area control.**
https://www.osha.gov/laws-regs/regulations/standardnumber/1926/1926.1425
Prohibits employees in the fall zone while a load is suspended, with narrow exceptions for hooking,
unhooking, guiding, and initial attachment. Drives the D03/D09 exception handling in `02`.

**[R6] 29 CFR 1926.501 — Duty to have fall protection.**
https://www.osha.gov/laws-regs/regulations/standardnumber/1926/1926.501
(b)(1) unprotected sides/edges at 6 ft; (b)(4)(i) holes more than 6 ft; (b)(4)(ii)–(iii) covers for
tripping and falling objects. Used in `02`.

**[R7] 29 CFR 1926.451 — Scaffolds, general requirements.**
https://www.osha.gov/laws-regs/regulations/standardnumber/1926/1926.451
(g)(1) fall protection above 10 ft; (g)(4)(ii) toprail 38–45 in for scaffolds placed in service after
1 Jan 2000. Used in `02`.

**[R8] OSHA standard interpretations on high-visibility apparel** (5 Aug 2009; 11 May 2004).
https://www.osha.gov/laws-regs/standardinterpretations/2009-08-05
High-visibility garments are required in two specific construction circumstances — flaggers under
1926.201(a) via MUTCD Part 6, and employees exposed to public vehicular traffic in excavation work
under 1926.651(d) — otherwise via the General Duty Clause or site policy. There is no general federal
high-vis requirement; **1926.98 remains "[Reserved]"**. This nuance shapes D02 in `02`.

**[R9] OSHA, 2026 Annual Adjustments to OSHA Civil Penalties** (memo, 21 May 2026).
https://www.osha.gov/memos/2026-05-21/2026-annual-adjustments-osha-civil-penalties
No inflation adjustment for 2026. Serious/other-than-serious max **$16,550**; willful/repeated max
**$165,514** (willful minimum $11,823); failure to abate **$16,550/day**. Used in `README`.

**[R10] 29 CFR 1904.39 — Reporting fatalities, in-patient hospitalisations, amputations, eye loss.**
https://www.osha.gov/laws-regs/regulations/standardnumber/1904/1904.39
8 hours for a fatality, 24 hours for hospitalisation/amputation/eye loss. Basis for keeping the
product out of the recordkeeping path (`05` §6).

**[R11] OSHA, *Using Leading Indicators to Improve Safety and Health Outcomes* (OSHA 3970, 2019).**
https://www.osha.gov/leading-indicators
Defines leading vs lagging indicators and recommends using leading indicators to drive change. Basis
for the analytics model in `01` §8 and the outcome metrics in `04` §6.

**[R39] 29 CFR 1926.1053 — Ladders.**
https://www.osha.gov/laws-regs/regulations/standardnumber/1926/1926.1053
(b)(1) side rails extend ≥3 ft above the upper landing unless secured at the top; (b)(5)(i)
non-self-supporting ladders at approximately a 4:1 angle. Used for D12.

**[R40] OSHA, *Personal Protective Equipment in Construction*, final rule, 89 FR 100321**
(12 Dec 2024, effective 13 Jan 2025). https://www.osha.gov/laws-regs/federalregister/2024-12-12
Adds an explicit requirement at 1926.95(c) that PPE must **fit properly**. Relevant because a camera
cannot assess fit — a limitation the product must state rather than imply compliance. Used in `02` D01.

---

## European Union — data protection and AI

**[R13] EDPB, *Guidelines 3/2019 on processing of personal data through video devices*.**
https://www.edpb.europa.eu/sites/default/files/files/file1/edpb_guidelines_201903_video_devices_en_0.pdf
Legitimate interest as the workable basis; consent unreliable in employment (§47); proportionality and
retention (§120); DPIA and DPO expectations. The core GDPR source for `05`.

**[R14] EU AI Act (Reg. (EU) 2024/1689) — Article 5 (prohibited practices) and Annex III.**
https://ai-act-service-desk.ec.europa.eu/en/ai-act/article-5 · https://ai-act-service-desk.ec.europa.eu/en/ai-act/annex-3
Art. 5(1)(f) prohibits AI inferring emotions in the workplace except for medical or safety reasons.
Annex III point 4(b) covers AI to monitor and evaluate the performance and behaviour of workers.
Basis for the classification analysis in `05` §3.

**[R15] European Commission, *Guidelines on prohibited AI practices* (C(2025) 5052, 29 July 2025).**
https://ai-act-service-desk.ec.europa.eu
The safety exception in Art. 5(1)(f) is read narrowly — a specific danger (e.g. dangerous machinery)
may qualify, general stress or fatigue monitoring does not. Drives the absolute exclusion of emotion
and fatigue inference in `02` §7 and `05` §3.1.

**[R41] Regulation (EU) 2026/1744 — the "Digital Omnibus on AI"**, in force 27 July 2026.
https://digital-strategy.ec.europa.eu/en/news/ai-omnibus-enters-force
Defers Annex III high-risk obligations from 2 Aug 2026 to **2 Dec 2027**; Annex I to 2 Aug 2028.
Art. 50 transparency obligations took effect 2 Aug 2026. Source for the timeline table in `05` §3.3.

**[R30] EDPB retention guidance as summarised by practitioners.**
https://datenrecht.ch/en/edpb-definitive-guidelines-on-video-surveillance/
EDPB suggests roughly 1–2 days for security systems as a starting point, with longer retention
requiring justification. Used to set the retention defaults in `05` §4.3 (primary source: R13 §120).

---

## South Africa

**[R17] POPIA (Act 4 of 2013) in practice; Information Regulator draft Code of Conduct on gated
accesses** (Government Gazette 54594, 30 April 2026).
https://www.recordinglaw.com/south-africa/data-protection/cctv-and-neighbour-cameras/ ·
https://www.polity.org.za/article/cctv-footage-what-the-information-regulators-draft-code-means-for-surveillance-governance-2026-03-31
Eight processing conditions; 30-day data-subject response; s.14 retention; s.19 safeguards; s.22
breach reporting; administrative fines up to R10 million. RICA governs interception, hence audio
disabled. Primary text: https://www.gov.za/documents/protection-personal-information-act

---

## United States — biometric and employment AI

**[R16] Illinois Biometric Information Privacy Act (740 ILCS 14), as amended by SB 2979
(Public Act 103-0769), effective 2 Aug 2024.**
https://www.ilga.gov/Legislation/publicacts/view/103-0769
$1,000 (negligent) / $5,000 (intentional or reckless) per violation, now limited to one recovery per
person per collection method; private right of action. Face geometry is a biometric identifier —
hence the no-face-embedding invariant in `05` §6.

**[R42] US state AI-in-employment laws, 2026 status.**
https://www.seyfarth.com/news-insights/illinois-department-of-human-rights-temporarily-withdraws-proposed-rules-on-use-of-artificial-intelligence-in-employment.html ·
https://www.bytebacklaw.com/2026/07/colorado-and-connecticut-pass-ai-governance-obligations-for-employers-while-illinois-taps-the-brakes-on-proposed-rulemaking/
Illinois HB 3773 (Public Act 103-0804) amended the Illinois Human Rights Act effective 1 January 2026,
creating a notice duty and a discriminatory-effect prohibition for AI used in employment decisions; the
IDHR's proposed implementing rules were published 15 May 2026 and withdrawn/postponed on 2 June 2026,
leaving the statute in force without detailed guidance. Colorado repealed its never-operative AI Act
(SB 24-205) and replaced it with SB 26-189, the Automated Decision-Making Technology Act, effective
1 January 2027 and materially narrower (transparency rather than impact assessments). Used in `05` §2
and §6.

---

## Technical and research sources

**[R18] Ahmad & Rahimi, *SH17: A Dataset for Human Safety and Personal Protective Equipment Detection
in Manufacturing Industry* (2024).** https://arxiv.org/html/2407.04590v1 ·
https://github.com/ahmadmughees/SH17dataset
8,099 images / 75,994 instances / 17 classes; YOLOv8–v10 baselines with mAP@50 in the ~0.58–0.69
band. Primary PPE pretraining corpus used in `03` §4.1.

**[R19] *Fast Personal Protective Equipment Detection for Real Construction Sites Using Deep Learning
Approaches*, Sensors 21(10):3478 (2021).** https://www.mdpi.com/1424-8220/21/10/3478
Cross-dataset helmet/vest benchmarks (Pictor-v3, GDUT-HWD), mAP ~0.72–0.82 with fine-tuning.
Used to calibrate cross-domain expectations in `03`.

**[R20] Ultralytics, YOLO26 model documentation** (released Jan 2026).
https://docs.ultralytics.com/models/yolo26
Optional NMS-free end-to-end inference (nms=False), DFL removal, lighter head, simplified
TensorRT/ONNX export, reported up to 43% faster CPU inference than YOLO11n. Basis for the M1 choice
and the export-portability argument in `03` §1.

**[R21] NVIDIA Jetson Orin module specifications and power modes.**
https://www.nvidia.com/en-us/autonomous-machines/embedded-systems/jetson-orin/ ·
https://docs.nvidia.com/jetson/archives/r39.2/DeveloperGuide/SD/PlatformPowerAndPerformance/
Orin NX 16GB: 102 GB/s, 10–25 W modes (40 W super mode); AGX Orin 64GB: 204 GB/s, 15–60 W; hardware
decode capacity for 1080p streams. Used for the sizing guidance in `01` §10 (verify against current
generation at procurement).

**[R23] MediaMTX — SRT/WebRTC/RTSP/RTMP/LL-HLS media server.**
https://mediamtx.org/ · https://mediamtx.net/
Zero-transcode protocol conversion; WebRTC latency typically below 500 ms; ONVIF Profile S/T cameras
expose RTSP. Basis for the ingest/viewing layer in `01` §4.1.

**[R24] Kim, Liu, Lee & Kamat, *Remote proximity monitoring between mobile construction resources
using camera-mounted UAVs*, Automation in Construction 99 (2019) 168–182.**
https://par.nsf.gov/servlets/purl/10110136
Homography-based ground-plane distance estimation; mean absolute distance error < 0.9 m, MAPE ~4%.
The basis for treating distance as a probability band in `01` §2 (P3) and `02` D04/D10.

**[R25] *Reducing false alarms in absence-detection for construction safety* (Frontiers in Built
Environment, 2026).** https://www.frontiersin.org/journals/built-environment/articles/10.3389/fbuil.2026.1976288/full
A hybrid detector + reasoning pipeline cut the false alarm rate from **18.6% (standalone YOLO) to
4.1%** while retaining a **89.2%** detection rate on real construction footage. The single most
important empirical justification for the precision-first architecture in `01` §2.

**[R26] *Computer Vision-Based Collision Prevention in Construction: Bridging Academic Advances and
Industrial Requirements*, Applied Sciences 16(21):10507 (2026).**
https://www.mdpi.com/2076-3417/16/21/10507
Reviews distance-estimation methods; notes reliance on flat-ground-plane assumptions and explicit
calibration, and that distance error is **asymmetric** — underestimation produces nuisance alarms,
overestimation delays warnings. Also confirms that error grows with range. Used in `01` §2 and `02`.

**[R27] *A Fixed-Budget Study of Real–Synthetic Data Mixing for PPE Detection in Construction*,
Buildings 16(10):2034 (2026).** https://www.mdpi.com/2075-5309/16/10/2034
Fixed-budget comparison across YOLOv11s, Faster R-CNN, RT-DETR-L; strongly non-linear,
architecture-dependent response to synthetic fraction; the apparent single-run benefit of a 10%
synthetic admixture was **not stable across reruns**; pure synthetic performed poorly. Basis for the
synthetic-data verdict in `03` §4.3.

**[R27b] *Multi-Label PPE Classification from Construction-Site Person Crops: Calibration,
Reproducibility, and Operational Robustness*, Buildings 16(17):3536 (2026).**
https://www.mdpi.com/2075-5309/16/17/3536
Person-crop multi-label PPE classification with per-attribute decision thresholds; AP 0.89 (helmet)
to 0.99 (vest, boots); shows why per-crop attribute classification beats whole-frame object classes.
Basis for the person-centric architecture in `01` §4.3.

**[R28] *Synthetic data generation with Omniverse Replicator* (Frontiers in Computer Science, 2024).**
https://www.frontiersin.org/journals/computer-science/articles/10.3389/fcomp.2024.1423129/full
Cites manual annotation at ~$6/image vs ~$0.06/image for a generated synthetic image; domain
randomisation improved generalisation. Used in `03` §4.3 for the cost differential only.

**[R29] Auto-labelling and active-learning economics.**
https://voxel51.com/blog/zero-shot-auto-labeling-rivals-human-performance ·
https://arxiv.org/abs/2506.02359
Auto-labelled training sets reaching within ~4–7% mAP of human labels at a tiny fraction of
annotation cost; active learning reducing labels needed by 30–70% when combined with
embedding-diversity sampling. Used in `03` §4.4.

**[R31] Market landscape and claims audit.**
https://www.protex.ai/the-safety-computer-vision-market-report-2026 ·
https://aigreentools.com/ai_tool/protex-ai/
Verdantix 2026 evaluation of 10 safety video-analytics vendors; contemporaneous critique noting that
widely repeated outcome figures (e.g. "64% reduction in risk") carry no stated methodology, sample,
or baseline. Basis for the scepticism expressed in `README` and `04` §3.

**[R33] Worker acceptance research.**
https://www.frontiersin.org/journals/built-environment/articles/10.3389/fbuil.2023.1336280/full ·
https://www.newcivilengineer.com/latest/rising-privacy-and-security-concerns-hindering-ai-adoption-in-construction-industry-18-08-2026/
Location-tracking study (PLM-SEM): perceived privacy risk was the single most significant predictor of
acceptance at the end of monitoring; 24.7% initial refusal. RICS 2026: construction professionals'
privacy and security concerns about AI rose from 22% to 30% year over year. Used in `04` §7.

**[R35] *A survey on proximity monitoring and warning in construction* (arXiv 2508.00862, 2025).**
https://arxiv.org/pdf/2508.00862
Reviews vision-based proximity methods and reports distance errors around 0.9–0.95 m for monocular
approaches. Used in `02` D10.

**[R36] *The Detection System for a Danger State of a Collision between Construction Equipment and
Workers Using Fixed CCTV on Construction Sites*, Sensors 23(20):8371 (2023).**
https://doi.org/10.3390/s23208371
Average location error with fixed CCTV and good calibration: 0.076 m (workers), 0.19 m (trucks),
0.42 m (excavators). The optimistic end of the range — used to show what careful calibration buys.

**[R37] AWS Panorama end of support (31 May 2026); Google Vertex AI Vision deprecation (2026).**
https://docs.aws.amazon.com/panorama/latest/dev/panorama-end-of-support.html ·
https://safetytechreview.com/insights/aws-panorama-shutdown-lessons-for-safety-buyers
No new customers from 20 May 2025; appliances ceased functioning 31 May 2026. Argues for portable
runtimes and against appliance dependence in `01` §10 and `03` §1.

**[R38] *"It's Always a Losing Game": How Workers Understand and Resist Surveillance Technologies on
the Job* (arXiv 2412.06945, 2024).** https://arxiv.org/html/2412.06945v1
Documents distrust, anxiety, and active resistance (obfuscation, soldiering) under workplace
surveillance technology. Basis for the non-punitive-framing requirement in `04` §7.

**[Rm] Market pricing commentary for construction safety CV.**
https://www.tommasomariaricci.com/blog/ai-for-construction-guide-2026
Indicative range of ~$50–200 per worker per month for safety/computer-vision platforms in a mid-size
GC stack. **Treat as directional only** — vendor pricing is negotiated and highly variable; used in
`01` §11 solely as a sanity check on cost modelling.

---

## Additional reading (not cited above)

- **CPWR Data Bulletin (June 2026)** — construction fatality breakdowns by subsector, including the
  finding that struck-by injuries dominate Focus Four deaths in heavy and civil engineering.
  https://www.cpwr.com/wp-content/uploads/DataBulletin-June2026.pdf
- **BLS, *Fatal Occupational Injuries Involving Cranes, 2011–17*** — 91 of 154 struck-by crane
  deaths involved a falling object. https://www.bls.gov/iif/factsheets/fatal-occupational-injuries-cranes-2011-17.htm
- **NVIDIA DeepStream documentation** — the reference GStreamer-based streaming analytics stack for
  Jetson. https://docs.nvidia.com/metropolis/deepstream/dev-guide/
- **NIST AI Risk Management Framework** — useful structure for the risk register required by EU AI Act
  Art. 9. https://www.nist.gov/itl/ai-risk-management-framework
