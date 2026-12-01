# Q1 mapping review

Status is **proposed for project-owner approval**. The audit used local MIMIC-CXR and MIMIC-CXR-JPG 2.1.0, MIMIC-Ext-CXR-QBA 1.0.1, and MS-CXR 1.1.0. Published validation and test patients and the Q2 reserve contributed identities and split metadata only. The mapping and final patient assignment remain approval gates.

## Identity and cohort

| Check | Result |
| --- | ---: |
| Official JPEG images at the path determined by their exact patient, study, and image IDs | 377,110 / 377,110 |
| Official JPEG studies and patients | 227,835 studies, 65,379 patients |
| QBA studies joined to the same MIMIC patient and study | 227,239 / 227,239 |
| QBA images joined to the same MIMIC patient, study, and exact DICOM ID | 376,175 / 376,175 |
| Published assignments among 65,317 shared patients | 64,524 train, 500 validation, 293 test, zero disagreements |
| MS-CXR reserve | 155 validation images / 128 patients and 155 test images / 128 patients. All 310 joined exactly and the patient sets are disjoint. |
| QBA and MIMIC published-train patients available for the mapping review after Q2 exclusion | 64,298 |
| Identity conflicts in the official split and compared QBA image and study metadata | 0 |

Normalize only an anchored source `p` or `s` prefix. Use `subject_id` for patient assignment and `(subject_id, study_id)` for the report. Require exact `(subject_id, study_id, dicom_id)` equality for each box. Quarantine any newly discovered conflicting owner, duplicated source key with different content, or join that multiplies rows. Use composite question and answer-part keys that include the study and the full answer path.

Exclude all 256 Q2 patients from every Q1 split and task. Of the published QBA/MIMIC holdouts, 498 validation and 265 test patients remain after Q2 exclusion. Preserve those assignments for patients who satisfy at least one task. Findings can also use eligible MIMIC-only patients. Allocate the remaining eligible patients by sorting a salted SHA-256 of `subject_id`, with a fixed seed of 42 and a deterministic ID tie-break. Compute target patient counts by the largest-remainder rule for 80/10/10, breaking remainder ties in train, validation, test order. Document and return to the owner if pinned counts make the target infeasible. These are proposed rules. The final denominator and counts follow the approved eligibility checks.

## Findings and views

The report archive contains 227,835 paths. The audit processed 219,479 development reports and sealed 8,356 report payloads. Every development report joined to the same patient and study.

| Development report status | Reports |
| --- | ---: |
| Exactly one nonempty `FINDINGS` heading | 144,420 |
| One nonempty recognized spelling variant | 16 |
| Missing an explicit heading | 74,588 |
| Empty | 100 |
| Repeated headings without a combined heading | 64 |
| Combined Findings/Impression heading | 291 |

Eleven of the 291 combined-heading reports also contain a repeated heading. Use the 144,420 exact, nonempty, single-heading sections for this proposal. Preserve the body as written apart from trimming outer whitespace. Record variants, combined, missing, empty, and repeated headings as explicit exclusions. Each usable report supplies one target for its study, regardless of the availability of QBA.

| View policy for exact-only Findings | Studies | Patients | Images |
| --- | ---: | ---: | ---: |
| One PA when present, then AP, tie by DICOM ID | 138,658 | 56,878 | 138,658 |
| All recorded current-study views, deterministic order | 144,420 | 58,028 | 257,076 |

Recommend all current-study views for Findings. Order PA first, AP second, lateral next, then other views by normalized view code and DICOM ID. Use the current study only. There are 93,833 eligible multi-image studies and 83,196 with both a frontal and a lateral image. A lateral-view wording heuristic finds 4,043 frontal-eligible reports that may mention a lateral view. Clinical support was not adjudicated. The alias-inclusive cohort has 104 studies with more than four views and a maximum of nine views. Include these cases in the GPU pilot. Any view exclusion driven by memory or token limits needs an explicit recorded decision.

## QBA answers and grounding

| Publisher candidate pool | Release question rows | Development question rows | Q2-excluded questions | Published holdout questions outside Q2 |
| --- | ---: | ---: | ---: | ---: |
| `A_frontal/metadata/Ap_q1M` | 1,000,000 | 966,095 | 15,753 | 18,152 |
| `A_frontal` | 7,532,281 | 7,275,479 | 124,017 | 132,785 |
| `B_frontal` | 31,230,906 | 30,078,773 | 560,582 | 591,551 |

Recommend the publisher's grade A+ and A++ `Ap_q1M` question list for the first Q1 run. Retrieve its full structured records from `A_frontal/qa.zip`. Its development questions have 1,073,368 exact frontal question-image pairs and 966,095 pairs on the deterministic preferred frontal image. The `A_frontal` alternative has 8,102,409 and 7,275,479 pairs respectively. These are metadata row counts before target parsing, token checks, and the Q1 split.

For VQA, select one exact released PA/AP image associated with the QA. Prefer PA, then AP, then DICOM ID. Require a nonempty question, at least one usable answer part, and a readable selected JPEG. Preserve the ordered answer hierarchy, text, finding entities and associated tags, `positiveness`, `certainty`, `answer_type`, and `answer_level`. Carry source IDs in provenance. Require an explicit parse for the author scorer. Keep eligible VQA even where its box is missing. Source reports, answers, and entity tags belong in supervision and references. The model receives images and the user question for evaluation.

For anatomy, keep exact AP/PA localizations on all associated frontal images. This protects a valid box on a secondary frontal view when the preferred VQA view differs. Accept nonfallback, complete localization quality codes 3 and 4, a finite nonempty in-frame XYXY box set, and an exact available image. Exclude a part-image reference with missing localization, conflicting image identity, malformed coordinates, or any invalid box in its target set. Preserve negative and uncertain answer parts when their anatomical localization passes the same rule. Keep source XYXY pixels and source dimensions, with a recorded conversion to a 0–1000 model grid. Score unions after mapping into a common frame. Require a recorded convention for rounding and clipping before test.

Generate grounding once per question and image. Ask the model for the ordered answer-part paths and box sets using the question and exact JPEG. Pair outputs to reference answer-part paths under the locked scoring rule and give a missing or invalid prediction zero for an eligible part-image target. This preserves the per-part-image denominator and keeps reference answer text and tags out of the prompt. Review the ordinal alignment policy on development fixtures before test. The Analyze workflow separately checks the link from a generated finding to its generated box and image.

The full `Ap_q1M` development answer-image metadata has 1,492,084 exact frontal pairs flagged with boxes. Of these 435 carry localization quality code 0, leaving 1,491,649 pairs flagged as code 3 or 4 before checking raw coordinates and fallback. Full `A_frontal` has 14,794,968 corresponding pairs, including 510,218 with a missing-localization flag and 14,274,941 quality-code 3 or 4 pairs. Those aggregate flags may overlap. They are candidate counts.

The raw development audit sampled 80 single-view and 80 multi-view studies in each of the full, A, and B archives. A study can appear in more than one archive. The audit read 16 scene graphs per archive and compared linked scene metadata dimensions. The tested scene `size` field generally stores height before width. Use named width and height fields for geometry. All 81 sampled JPEGs across 15 view labels decoded and matched the named QBA frame dimensions. QBA documents pixel XYXY boxes. [QBA release and coordinate format](https://physionet.org/content/mimic-ext-cxr-qba/1.0.1/)

| Observed in the sampled records | Full | A frontal | B frontal |
| --- | ---: | ---: | ---: |
| Questions | 28,981 | 5,580 | 22,584 |
| Questions with usable answer text | 25,482 | 5,580 | 21,264 |
| Questions with nested answers | 5,953 | 1,057 | 4,531 |
| Answer parts | 71,929 | 11,687 | 51,844 |
| Exact answer-image localization entries | 111,154 | 13,487 | 60,008 |
| Entries without any box | 1,935 | 5 | 1,170 |
| Fallback-marked entries | 8,123 | 91 | 2,336 |
| Pixel boxes checked against their exact source frame | 168,221 | 18,543 | 87,309 |
| Invalid coordinates observed | 0 | 0 | 0 |
| Pairs with multiple valid boxes | 44,961 | 4,522 | 22,479 |
| Valid pairs on negative answer parts | 63,753 | 7,707 | 30,100 |
| Valid, nonfallback frontal pairs before complete-localization filter | 72,041 | 12,868 | 54,275 |
| Such pairs on the preferred frontal image | 65,655 | 11,646 | 49,076 |

The A export and the alias-inclusive Findings audit share 138,218 development studies. Study overlap measures availability before question-level and image-level filters. A sampled zero invalid box count is limited to the audited sample. The approved mapper must count invalid boxes, malformed answers, actual eligible patients and rows, and every exclusion over the entire selected cohort before training.

## Approval requested

Approve the following together or record changes in [mapping_decision.md](mapping_decision.md). Use all ordered current-study views for strict Findings, one preferred frontal view for grade A+/A++ VQA from `Ap_q1M`, all exact frontal frames with complete nonfallback anatomy boxes, ordinal part alignment for grounding, and the patient split and reserve policy above.

Aggregate data, sample results, and hashes are filed under [Q1 preflight artifacts](artifacts/q1/q1-preflight-20261129/). The report and DICOM identifiers remain on the restricted volume. [MIMIC-CXR](https://physionet.org/content/mimic-cxr/2.1.0/) · [MIMIC-CXR-JPG](https://physionet.org/content/mimic-cxr-jpg/2.1.0/) · [MS-CXR](https://physionet.org/content/ms-cxr/1.1.0/)

## Execution record

No Jira issue or compute budget was supplied. Scope follows Q1_explain.md and HANDOFF.md through one fresh adapter and a paired six-metric comparison. This stage used local CPU reads. Three inherited-model subagents reviewed reports and the reserve, training runtime, and official scorer APIs. The main agent reviewed QBA, owns repository writes, and integrates aggregate evidence. The project owner approves the mapping. The executor reviews the split before training. No remote run or data transfer is part of the mapping audit.
