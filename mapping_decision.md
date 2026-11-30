# Q1 mapping decision

Status is **approved**. The project owner approved [mapping_review.md](mapping_review.md) as written.

| Record | Value |
| --- | --- |
| Decision ID | `q1-mapping-20261129-v1` |
| Project owner | Requester in this Q1 execution chat |
| Approval date and evidence | 2026-11-29. Response to the mapping approval prompt was “Approve the mapping as written (Recommended)”. |
| Approved review SHA-256 | `7ab03b6192dd0664ca89b96e9ed78f3c8ef32f5a514fa775db5b1d2777cf3b50` |
| Cohort and task eligibility | Strict, nonempty, single-heading FINDINGS with all ordered current-study images. Publisher `Ap_q1M` grade A+/A++ with one preferred PA/AP image for VQA. Complete nonfallback anatomy boxes on every eligible exact frontal image. |
| Structured answer and box conventions | Preserve the ordered hierarchy, answer text, entity tags, polarity and certainty. Preserve native pixel XYXY and source dimensions, with a model grid of 0–1000. Ground once per question and image, with ordinal paths for per-part references. |
| Patient assignment and Q2 reserve | Seed 42 subject SHA-256 ordering and largest-remainder 80/10/10. Preserve eligible published validation and test assignments. Exclude all 256 MS-CXR validation and test patients. |

Bind the digests of this decision and the approved review to the manifest summary. The approval covers the mapping in the review. Checkpoint selection and the comparison lock are recorded at their respective stages.
