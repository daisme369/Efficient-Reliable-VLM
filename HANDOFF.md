# Fine-tune and evaluate MedGemma for Q1

Deliver one MedGemma adapter that generates chest X-ray findings, answers QBA questions, and localizes the relevant anatomy. Use MIMIC-CXR images and reports with MIMIC-Ext-CXR-QBA. Reserve MS-CXR pathology grounding for Q2.

For the Analyze workflow, the base model, and the relationship between Q1 and Q2, read the [Q1 experiment design](Q1_explain.md).

Start with the data inventory and the [approved mapping](mapping_decision.md). The executor reviews the split before training. Store aggregate results under `artifacts/q1/<run-id>/`. Keep source reports, images, patient assignments, manifests, predictions, and evaluator logs in access-controlled storage. The filenames below describe outputs for the new run.

Track the job in the [Q1 fine-tuning checklist](#q1-fine-tuning-checklist).
Use the [Q1 execution commands](docs/Q1_EXECUTION.md) to select a Vast instance, load the dataset endpoints from `.env`, and verify the shared [Q1 manifest lock](configs/q1-manifest.json) before training.

## 1. Verify the downloads

| Input | What to check on the training host |
| --- | --- |
| [MIMIC-Ext-CXR-QBA 1.0.1](https://physionet.org/content/mimic-ext-cxr-qba/1.0.1/) | Open the study QA records in `qa.zip`, scene graphs in `scene_data.zip`, and the metadata for studies, images, questions, and answers. Read `metadata/dataset_info.json`. Inventory any filtered export used, such as `exports/A_frontal`. |
| [MIMIC-CXR 2.1.0](https://physionet.org/content/mimic-cxr/2.1.0/) | Open study reports from `mimic-cxr-reports.zip` or the released text files. Extract the `FINDINGS` section from each final report. Count missing, empty, repeated, and ambiguous sections separately. |
| [MIMIC-CXR-JPG 2.1.0](https://physionet.org/content/mimic-cxr-jpg/2.1.0/) | Read the image metadata and `mimic-cxr-2.0.0-split.csv.gz`. Resolve JPEGs by `dicom_id`. Decode a sample from each candidate view and compare its dimensions with the box coordinate frame. |
| [MS-CXR 1.1.0](https://physionet.org/content/ms-cxr/1.1.0/) | Read the released split and resolve its validation and test image IDs to MIMIC patients. Q1 needs these IDs to protect the Q2 evaluation. |

Write `data_inventory.json` with versions, file sizes, checksums, record counts, and unreadable or missing inputs. Verify publisher checksums where supplied. Resume missing downloads through the host's authorized PhysioNet access. Check that every selected JPEG, report, and QBA record resolves before building the manifest.

## 2. Review the data and choose the mapping

Work from development records. Use only ID and split metadata from reserved patients. Trace representative cases with one view, several views, nested answers, multiple boxes, missing boxes, and missing findings.

- **Identity.** Map QBA `patient_id` to MIMIC `subject_id`. Join reports on patient and `study_id`. Resolve each QBA `localization[image_id]` to the exact MIMIC `dicom_id` within that study. Count missing keys, conflicting owners, duplicate IDs, and joins that multiply rows.
- **Targets.** Inspect `question_id`, `answer_id`, `sub_answers`, `obs_entities`, `positiveness`, and `certainty`. Check the per-image `bboxes`, `is_fallback`, and localization quality. Preserve answer parts and tags needed by RadStrucVQA. A missing box is an annotation state. A negative answer can still have an annotated anatomical region. [QBA file formats](https://physionet.org/content/mimic-ext-cxr-qba/1.0.1/)
- **Coverage.** Count distinct patients, studies, images, QA pairs, and localized answer parts. Show counts before and after each proposed filter. Report box coverage among eligible answer parts and findings coverage among eligible studies. Count studies shared by both tasks separately.

Present the owner with candidate policies and their counts. A starting proposal is one findings target per study with a usable section, QBA VQA wherever the answer and image are usable, and grounding wherever an answer part has a valid box on the selected image. For multi-view studies, compare a reproducible frontal-view rule with study-level multi-image input. State how each choice handles a report describing a different view. Compare the QBA grade, fallback-box policy, and missing-section policy. Keep these choices open until review.

Save `mapping_review.md` and `mapping_decision.md`. Record the selected cohort, keys, view rule, section parser, filters, task eligibility, answer format, and box coordinate convention. Include the decision owner, date, and approval. **Wait for the owner's approval before changing the mapper or manifest.**

## 3. Implement the approved manifest

The [Q1 builder](src/cxr_research/data/q1.py) writes the versioned common manifest used for fine-tuning. Run GitNexus upstream impact before changing the mapper. Reuse the existing snapshot or rebuild it on a new host and verify it against the [manifest lock](configs/q1-manifest.json).

| Q1 task | Model input | Supervised target |
| --- | --- | --- |
| Findings generation | Approved image or views and a findings instruction | The study's extracted `FINDINGS` text |
| VQA | Approved image or views and the QBA question | QBA answer parts with text and approved structured fields |
| Anatomy grounding | The annotated image and an instruction identifying the target question or region | Anatomical boxes for the designated answer part on that image |

Give each row a stable sample ID, task, patient, study, image ID or ordered view list, and source reference. For grounding, retain the answer-part ID, source dimensions, pixel XYXY boxes, and any transform into model coordinates. Keep source report text and target-derived answer fields out of the inference prompt. Join task rows to the patient assignment from step 4 before generating caches or shards.

Test the mapper on a synthetic multi-view study with a box on only one image. Test nested answers, empty findings, duplicate keys, and a QA without localization. Rebuild twice and compare hashes. Write `manifest_summary.json` with the approved decision ID, schema version, source and manifest hashes, task counts, and exclusions by reason.

## 4. Split patients 80% train, 10% validation, and 10% test

Use **distinct eligible patients** as the denominator. A patient can have several studies. Assign all studies, views, questions, report targets, and boxes for that patient to one split.

1. Build one table of unique `subject_id` values across all Q1 tasks. Resolve each study to one patient and each image to one study. Quarantine conflicting identities before assignment.
2. Reserve all MS-CXR validation and test patients outside the Q1 cohort. Identify any published MIMIC or QBA holdouts the approved protocol preserves. Pin retained test patients to test. If published assignments conflict, set those patients aside for review.
3. Compute target patient counts with a documented rounding rule. Subtract any pinned counts. Order the remaining patients by a seeded hash of `subject_id` and fill the remaining slots. Save the seed, algorithm, private patient assignment, and checksum. If pinned counts exceed a target, report the achievable ratio to the owner before changing the policy.
4. Verify pairwise zero overlap across all three splits for patient, study, and image IDs. Check that every task row inherits its patient's split. Verify zero intersections with the Q2 reserve. Report actual counts and percentages by patients, studies, images, and task rows. Task-row ratios can differ from 80/10/10.

Have the developer or executor review `split_audit.json` and record the result before training. Label the result a **Q1 project split**. Use validation for checkpoint selection and decoding choices. Open test predictions for scoring only after those choices are frozen.

## 5. Review the Q1 training path

Trace the CLI through the dataset, collator, model loader, trainer, and evaluator with GitNexus. Follow the repository's [graph review instructions](AGENTS.md) before editing a symbol. Run an upstream impact check and record affected callers, processes, and risk. Before committing code, run the graph change analysis.

- Run the [standalone Q1 manifest check](src/cxr_research/data/q1_manifest.py). Use [the Q1 trainer](src/cxr_research/training/q1.py) for optimization, validation, test inference, and adapter reload.
- Exercise [the Q1 collator](src/cxr_research/preprocessing/q1.py) on each task. Check ordered views, token lengths, assistant-only labels, and preservation of the complete serialized structured answer.
- Inspect [LoRA loading](src/cxr_research/models/medgemma.py). Record the base revision, processor revision, target modules, and trainable parameter count. Verify frozen base weights and nonzero gradients on the adapter. Record the task sampling weights and supervised token counts per task.

Save the commands, fixture results, and review findings in `code_review.md`. Fix any mismatch that changes a target, split, or scored output before the GPU throughput comparison.

## 6. Benchmark throughput and run BF16 LoRA

Start from pinned `google/medgemma-1.5-4b-it` base weights. Use unquantized BF16, language-only LoRA rank 16, alpha 32, dropout 0.05, and SDPA as the starting point. Measure batch size on the rented GPU with Q1 inputs. Long findings and nested QBA answers change memory use.

1. Use a fixed train-only sample with the approved task mix, representative image sizes, and both short and long targets. Verify native BF16 support, finite loss, an optimizer update, checkpoint save, and adapter reload.
2. Sweep microbatch size first. Adjust gradient accumulation to hold effective batch size constant across candidates. Then compare loader workers, prefetch, length grouping, and gradient checkpointing where memory limits the batch. Keep resolution, token budget, sampling, and input examples fixed.
3. Warm up each candidate. Time the same sequence of complete optimizer updates, including data loading. Record examples per second, supervised tokens per second, peak GPU memory, elapsed time, and failures in `throughput.csv`. Retest the fastest stable configuration on long batches. Select by steady-state supervised tokens per second and check the examples-per-second result.
4. Choose and record the checkpoint selection rule on validation. Start a fresh production run with the selected settings. Save the resolved config, command, code revision, environment, seed, manifest hashes, and training curves. Export the selected adapter under `adapter/` in the run directory. Copy the adapter and run records to durable storage and verify a reload before releasing the instance.

## 7. Score the frozen adapter and write the report

### Prepare the evaluator dependencies

Use the [Q1 scoring command](scripts/gpu/score_q1.py) with saved predictions and references. Verify the three external evaluators on the scoring host before locking test settings.

- **RadGraph.** Install `radgraph` from PyPI. Make the selected pretrained weights available to `F1RadGraph`. [RadGraph package](https://pypi.org/project/radgraph/)
- **CheXbert.** Install the official repository's dependencies and download its pretrained checkpoint. Use `label.py` or wrap the official labeler. Compute the project F1 in Q1 from the predicted and reference label vectors. [CheXbert installation and checkpoint](https://github.com/stanfordmlgroup/CheXbert)
- **RadStrucVQA.** Install `cxr_qba_utils` and `cxr_qba_train` from the authors' repository. Load the weights for the local Llama 3.1 8B entailment judge. The authors' implementation uses an AWQ INT4 checkpoint by default and requires a GPU for the LLM-based scorer. [QBA installation and scoring](https://github.com/philip-mueller/mimic-ext-cxr-qba/blob/main/cxr_qba_train/README.md#radstrucvqa-metric) · [Judge configuration](https://github.com/philip-mueller/mimic-ext-cxr-qba/blob/main/cxr_qba_train/src/cxr_qba_train/metrics/structural_metric.py)
- **Anatomy grounding.** Reuse `box_iou` and `grounding_metrics` after checking the coordinate convention and target grouping. These functions compute the scores directly from boxes. [M1 grounding evaluator](src/cxr_research/evaluation/m1.py)

Install the scoring dependencies in a separate Python environment if they conflict with the training environment. Use the published evaluator weights for inference. Pin the evaluator code versions and checkpoint revisions. Run each scorer on a small development fixture before scoring test predictions.

### Generate predictions and score them

Freeze the comparison settings in step 8 before the first Q1 test inference. Generate predictions with the saved adapter on validation and then on the locked test set. Save one private prediction file per task and split. Include stable row IDs and preserve failed predictions.

Keep the generated findings text, structured VQA answer parts and entity tags, and predicted boxes with their image IDs and coordinate metadata. Match predictions to references by stable row ID. If you change an evaluator or scoring rule, rerun scoring on the saved predictions when they contain the fields the scorer needs.

| Task | Required metric | Scoring procedure |
| --- | --- | --- |
| Findings generation | RadGraph F1 | Pair each generated findings section with the reference from the same study. Use `F1RadGraph` with a pinned model and reward level. Use partial F1 as the headline and name the level in the report. [RadGraph scorer](https://github.com/Stanford-AIMI/radgraph) |
| Findings generation | CheXbert F1 | Label generated and reference findings with the same frozen CheXbert weights. Use positive-class micro-F1 across the 14 label outputs as the project convention. Map blank, negative, and uncertain to nonpositive on both sides. Report label names, supports, and the treatment of zero denominators. [CheXbert labeler](https://github.com/stanfordmlgroup/CheXbert) |
| VQA | RadStrucVQA Logical F1 and Entity F1 | Convert generated and reference answers to the authors' answer-part format. Take predicted entity tags from the model output. Run `StructuralMetric` with `logical` and `entity` and the authors' Llama 3.1 8B entailment judge locally. Save both F1 values, the aggregation mode, the judge revision, and parse failures. [RadStrucVQA evaluator](https://github.com/philip-mueller/mimic-ext-cxr-qba/blob/main/cxr_qba_train/README.md#radstrucvqa-metric) |
| Anatomy grounding | mIoU and Acc@IoU 0.5 | Score each annotated answer-part and image pair once, in the same coordinate frame. For multiple boxes on that target, compute IoU between the union of predicted boxes and the union of reference boxes. Average these IoUs for mIoU. Divide the count with IoU **≥ 0.5** by the number of eligible targets for accuracy. |

Freeze these scoring conventions before test inference. Exclude grounding targets without a valid reference and report their count. Give an eligible target with an empty or malformed box prediction IoU zero. Report the denominator and invalid output count for each metric. For text scorer errors, retain the row, record the reason, and rerun or disclose incomplete coverage. Check the scoring code with identical, disjoint, and exactly-0.5-IoU boxes and a short structured QA fixture.

Write the Q1 validation and test scores to `artifacts/q1/<run-id>/metrics.json`. Start `report.md` in the same directory with the score, scale, and denominator for each task, metric, and split. Explain that grounding scores measure QBA anatomical localization. Include task coverage, major errors, throughput on the actual GPU, and limits of comparison with published splits. Save the evaluator versions and settings, resolved training config, and adapter checksum beside the report. Link the inventory, mapping decision, split audit, code review, and throughput table so the owner can trace each reported number.

## 8. Compare base MedGemma with the Q1 adapter

Before the first test run, record the test manifest hash and the settings shared by both models. Use the same test rows and references, images and view order, preprocessing, task prompts, output format, inference precision, decoding settings, and evaluator versions. Use the same parser and rules for invalid outputs.

1. After all six Q1 metrics are available, load the exact MedGemma base revision used for Q1 training without the LoRA adapter. Verify the model and processor revisions against the Q1 run record.
2. Run the base model on the locked Q1 test set for all three tasks. Save its predictions in private storage. Score them with the same evaluators and settings. Write the baseline results to `artifacts/q1/<run-id>/base_metrics.json` and keep the Q1 results in `metrics.json`.
3. Check that both models used the same eligible test row IDs for each metric. Report invalid output counts and scored denominators for both models. If a scorer fails on different rows, resolve the discrepancy under the frozen scoring rules or mark the delta unavailable and explain why.
4. Add a side-by-side table to `report.md` with one row per test metric. Include the base score, Q1 score, scored denominators, and `Q1 − base` on a common scale. If scores are percentages, express the delta in percentage points. Summarize gains and regressions by task. Keep validation scores identified separately.

## Q1 fine-tuning checklist

Check an item after you verify its output. Record the owner, blocker, and next action beside any item that is blocked.

### Verify data and approve the mapping

- [x] Confirm the QBA, MIMIC-CXR report, and MIMIC-CXR-JPG downloads on the local data volume. See [data_inventory.json](artifacts/q1/q1-preflight-20261129/data_inventory.json). Repeat file access checks on the training host.
- [x] Inspect `FINDINGS` extraction and count missing or ambiguous sections.
- [x] Resolve all 310 MS-CXR validation and test images to 256 reserve patients.
- [x] Review QBA answer parts and per-image boxes. See [mapping_review.md](mapping_review.md) and the [mapping counts](artifacts/q1/q1-preflight-20261129/mapping_counts.json).
- [x] Record the owner's mapping approval in [mapping_decision.md](mapping_decision.md).

### Build the manifest and verify the split

- [x] Implement the approved mappings and build rows for findings, VQA, and anatomy grounding. The current local build is `q1-20261129-v2` on the restricted data volume. It retains 9,422 questions whose source grades differ within the approved A+/A++ family.
- [x] Verify deterministic manifest output. Two full builds produced identical hashes. The [manifest summary](artifacts/q1/q1-20261129-v2/manifest_summary.json) records counts, exclusions, source digests, and split digests.
- [x] Assign patients to train, validation, and test with the 80/10/10 target. The builder assigned 51,507 train, 6,438 validation, and 6,438 test patients and excluded all 256 Q2 patients.
- [x] Check for zero overlap across splits and with the Q2 reserve by patient, study, and image. The executor independently reread the written manifests and recorded the [split audit](artifacts/q1/q1-20261129-v2/split_audit.json).
- [x] Review the Q1 training path, task prompts, collation, and assistant labels with synthetic fixtures and [10 actual train inputs](artifacts/q1/q1-20261129-v2/representative_train_inputs.json), including a nine-view study. Verify BF16 with the full MedGemma weights during the GPU pilot. [Preflight code review](artifacts/q1/q1-preflight-20261129/code_review.md)

### Benchmark and fine-tune

- [ ] Run the BF16 LoRA smoke test and verify an optimizer update, checkpoint save, and adapter reload. The previous Vast inventory was empty. Select a BF16-capable instance under the project GPU profile, verify S3 reads with the configured endpoints, and use private durable storage. See the [Vast account and local GPU check](artifacts/q1/q1-preflight-20261129/compute_access.json).
- [ ] Compare throughput candidates in `throughput.csv` and record the selected config.
- [ ] Complete the full Q1 run and select the checkpoint on validation.
- [ ] Export `adapter/` and training records. Verify reload from durable storage.

### Evaluate Q1 and compare with base MedGemma

- [ ] Install the evaluator dependencies and pass fixtures with the pinned checkpoints on the scoring host. The Q1 scorer interface passed local synthetic fixtures. See the [evaluator setup](docs/Q1_EXECUTION.md#validate-freeze-and-compare).
- [ ] Freeze the test manifest, shared inference settings, and scoring rules.
- [ ] Generate and score Q1 validation and test predictions.
- [ ] Verify RadGraph F1 and CheXbert F1 in `metrics.json`.
- [ ] Verify RadStrucVQA Logical F1 and Entity F1 in `metrics.json`.
- [ ] Verify mIoU and Acc@IoU 0.5 in `metrics.json`.
- [ ] Run base MedGemma on the same test rows and save `base_metrics.json`.
- [ ] Check row IDs and scored denominators. Record the side-by-side scores and deltas for all six metrics in `report.md`.
