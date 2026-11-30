# Run Q1 MedGemma

Use the locked Q1 snapshot for every new LoRA run. The [manifest lock](../configs/q1-manifest.json) pins the approved mapping and train, validation, and test files. Choose an existing Vast instance or search by GPU, memory, storage and price. Use the pinned Linux container and a private volume that meets the PhysioNet DUA. One RTX PRO 6000 Blackwell supports both repository GPU roles. H100 and H200 support training. For an inference-only host, use an RTX 4090, RTX 5090 or RTX PRO 6000 Blackwell. Record the immutable image ID and pass the GPU preflight for each role. [GPU policy](agents/GPU-DOCKER.md) · [Vast setup and SSH](VAST_GROUNDING_TRAINING.md)

## Data on the host

Clone the reviewed checkout on the selected instance. The Q1 preset runs AWS CLI on the instance and downloads the JPEG tree and the selected archives and metadata to these paths under `DATA`.

| Source | Required paths under `DATA` |
| --- | --- |
| MIMIC-CXR-JPG 2.1.0 | `mimic-cxr-jpg/2.1.0/files/`, `mimic-cxr-2.0.0-split.csv.gz` and `mimic-cxr-2.0.0-metadata.csv.gz` in the release directory |
| MIMIC-CXR 2.1.0 | `mimic-cxr/2.1.0/mimic-cxr-reports.zip` |
| MIMIC-Ext-CXR-QBA 1.0.1 | `mimic-ext-cxr-qba/1.0.1/exports/A_frontal/qa.zip`, `metadata/image_metadata.parquet` and `metadata/patient_metadata.parquet` relative to the release directory, and `question_metadata.parquet` and `question_image_metadata.parquet` under `exports/A_frontal/metadata/Ap_q1M/` |
| MS-CXR 1.1.0 | `ms-cxr/MS_CXR_Local_Alignment_v1.1.0.json` |

From the machine with the project's `.env`, use the selected instance's
verified SSH config name. If `missing_endpoints` lists a variable, ask the
user to add it to `.env` and rerun after confirmation. Continue to the mapper
after all datasets are ready. [Endpoint and credential options](VAST_GROUNDING_TRAINING.md#2-tải-dataset-từ-endpoint-trong-env)

```powershell
python scripts/gpu/vast_datasets.py fetch --run Q1 --env-file .env --ssh vast-research --data-root /private/project/data
```

```bash
set -euo pipefail
umask 077
export PYTHONPATH="$PWD/src"
export CXR_CONTAINER_IMAGE_ID="${CXR_CONTAINER_IMAGE_ID:?provide the deployed immutable image ID}"
DATA=/private/project/data
RUN="${DATA}/q1/${RUN_ID:?set a unique run ID}"
AGG="$PWD/artifacts/q1/$RUN_ID"
CACHE=/private/project/hf/hub
MANIFEST="$DATA/manifests/q1-20261129-v2"
SPLIT_AUDIT="$DATA/manifests/q1-20261129-v2-split-audit.json"
mkdir -p "$RUN" "$AGG" "$CACHE"
python -m pip install -r requirements/q1-mapping.txt
python scripts/ci/check_gpu_environment.py --role train
REV=91850547d9f0b2fdd21aa7c5f4f3d1a8a52c243b
hf download google/medgemma-1.5-4b-it --revision "$REV" --cache-dir "$CACHE"
if [[ ! -d "$MANIFEST" ]]; then
  python -m cxr_research.data.q1 --data-root "$DATA" \
    --private-output "$MANIFEST" --aggregate-output "$AGG/manifest-build"
fi
if [[ ! -f "$SPLIT_AUDIT" ]]; then
  REBUILD="$DATA/manifests/q1-20261129-v2-rebuild"
  if [[ ! -d "$REBUILD" ]]; then
    python -m cxr_research.data.q1 --data-root "$DATA" \
      --private-output "$REBUILD" --aggregate-output "$AGG/manifest-rebuild"
  fi
  python -m cxr_research.data.q1_audit --data-root "$DATA" --manifest-dir "$MANIFEST" \
    --rebuilt-manifest-dir "$REBUILD" --output "$SPLIT_AUDIT"
fi
python -m cxr_research.training.q1 check-manifest --manifest-dir "$MANIFEST" --split-audit "$SPLIT_AUDIT"
cp "$MANIFEST/manifest_summary.json" "$AGG/manifest_summary.json"
cp "$SPLIT_AUDIT" "$AGG/split_audit.json"
```

Compare the mapper’s source digests with the [local data inventory](../HANDOFF.md#verify-data-and-approve-the-mapping) and publisher receipts. Verify the training volume permissions, review split isolation, and retain the split audit. Keep raw manifests and assignments on the private volume.

## Pilot and train

```bash
Q1=(python -m cxr_research.training.q1)
"${Q1[@]}" defaults > "$AGG/starting_config.json"
DATA_ARGS=(--manifest-dir "$MANIFEST" --data-root "$DATA" --cache-dir "$CACHE")
TRAIN_ARGS=("${DATA_ARGS[@]}" --split-audit "$SPLIT_AUDIT")
"${Q1[@]}" audit-tokens --config "$AGG/starting_config.json" --manifest-dir "$MANIFEST" \
  --cache-dir "$CACHE" --output "$AGG/development_tokens.json"
"${Q1[@]}" sample --config "$AGG/starting_config.json" --manifest-dir "$MANIFEST" \
  --count 64 --output "$RUN/probe_sample.json"
"${Q1[@]}" sample --config "$AGG/starting_config.json" --manifest-dir "$MANIFEST" \
  --count 64 --long --output "$RUN/long_probe_sample.json"
"${Q1[@]}" probe "${TRAIN_ARGS[@]}" --config "$AGG/starting_config.json" \
  --sample "$RUN/probe_sample.json" --export --output "$RUN/probe-1x8"
python scripts/ci/check_gpu_environment.py --role inference
"${Q1[@]}" verify "${DATA_ARGS[@]}" --config "$AGG/starting_config.json" \
  --adapter "$RUN/probe-1x8/adapter" --output "$AGG/pilot_reload.json"
```

For throughput, copy the starting JSON into one config per microbatch/accumulation pair `1×8`, `2×4`, `4×2`, `8×1`. Repeat the probe with the same sample and new output directories. Compare loader settings on the fastest stable batch and retest with the long sample. Preserve the candidate CSV rows and failure statuses. GPU results determine `selected_config.json`. Keep all current views and fail on overlength supervision until an approved solution preserves those views.

```bash
"${Q1[@]}" train "${TRAIN_ARGS[@]}" --config "$AGG/selected_config.json" --output "$RUN/train"
# Copy the selected adapter to the approved durable private mount before verification.
mkdir -p "${DURABLE_RUN:?set a new access-controlled durable run directory}"
cp -a "$RUN/train/adapter" "$DURABLE_RUN/"
"${Q1[@]}" verify "${DATA_ARGS[@]}" --config "$AGG/selected_config.json" \
  --adapter "$DURABLE_RUN/adapter" --output "$AGG/adapter_reload.json"
cp "$RUN/train/training_curves.json" "$RUN/train/training_summary.json" "$AGG/"
"${Q1[@]}" settings --config "$AGG/selected_config.json" > "$AGG/inference_settings.json"
```

Keep `run_inputs.json`, checkpoint states, the adapter, and predictions on the private volume. Copy the configuration, environment provenance, adapter checksum, and throughput aggregates to the artifact directory after review.

## Validate, freeze and compare

Prepare separate Python environments for RadGraph 0.1.18, the official CheXbert checkout at `6d22a96d73f18d0a7cf5b0dbebdac50cf8e4c1aa`, and the RadStrucVQA packages from QBA at `bb026e9bbe207e0872bd71c8008bf7e988fb8fc9`. Follow each pinned repository’s dependency requirements. Run the official backends with development fixtures in those actual environments. Use only local immutable Hugging Face snapshots for scoring.

| Model input | Repository and revision |
| --- | --- |
| `radgraph-xl.tar.gz` and `chexbert.pth` | `StanfordAIMI/RRG_scorers@6646433b3ad83a10f6e141db76d0ece44312b236` |
| RadGraph encoder | `microsoft/BiomedVLP-CXR-BERT-general@6172dbfa7c061d635a4b86761b80e324e1995496` |
| CheXbert encoder | `google-bert/bert-base-uncased@86b5e0934494bd15c9632b12f734a8a67f723594` |
| RadStrucVQA AWQ judge | `hugging-quants/Meta-Llama-3.1-8B-Instruct-AWQ-INT4@db1f81ad4b8c7e39777509fac66c652eb0a52f91` |

The Stanford AIMI CheXbert mirror is pinned by SHA-256. Byte equivalence to the author-linked Box download could not be verified. [CheXbert source](https://github.com/stanfordmlgroup/CheXbert/tree/6d22a96d73f18d0a7cf5b0dbebdac50cf8e4c1aa) · [Stanford AIMI weights](https://huggingface.co/StanfordAIMI/RRG_scorers/tree/6646433b3ad83a10f6e141db76d0ece44312b236) · [RadGraph](https://pypi.org/project/radgraph/0.1.18/) · [QBA author scorer](https://github.com/philip-mueller/mimic-ext-cxr-qba/tree/bb026e9bbe207e0872bd71c8008bf7e988fb8fc9/cxr_qba_train)

```bash
SCORE=(python scripts/gpu/score_q1.py)
FINAL=(python scripts/gpu/finalize_q1.py)
BACKENDS=(--private-root "$DATA"
  --radgraph-python "$RADGRAPH_PYTHON" --radgraph-archive "$RADGRAPH_ARCHIVE" --radgraph-encoder "$RADGRAPH_ENCODER"
  --chexbert-python "$CHEXBERT_PYTHON" --chexbert-source "$CHEXBERT_SOURCE"
  --chexbert-checkpoint "$CHEXBERT_CHECKPOINT" --chexbert-bert "$CHEXBERT_BERT"
  --radstrucvqa-python "$RADSTRUC_PYTHON" --qba-source "$QBA_SOURCE" --judge-snapshot "$JUDGE_SNAPSHOT")
INFER=("${DATA_ARGS[@]}" --config "$AGG/selected_config.json")
ADAPTER=(--variant adapter --adapter "$DURABLE_RUN/adapter")
"${SCORE[@]}" --show-config > "$AGG/scorer_config.json"

"${Q1[@]}" infer "${INFER[@]}" "${ADAPTER[@]}" --split validation --output "$RUN/validation"
"${SCORE[@]}" "${BACKENDS[@]}" --split validation --manifest "$MANIFEST/validation.jsonl" \
  --predictions "$RUN/validation" --private-output "$RUN/validation_scoring.json" --output "$AGG/validation.json"
"${FINAL[@]}" freeze --split-audit "$SPLIT_AUDIT" --test-manifest "$MANIFEST/test.jsonl" \
  --inference "$AGG/inference_settings.json" --scorer-config "$AGG/scorer_config.json" \
  --validation "$AGG/validation.json" --output "$AGG/comparison_lock.json"
LOCK="$AGG/comparison_lock.json"
for variant in adapter base; do
  selection=(--variant "$variant")
  if [[ "$variant" == adapter ]]; then selection+=("--adapter" "$DURABLE_RUN/adapter"); fi
  "${Q1[@]}" infer "${INFER[@]}" "${selection[@]}" --split test --lock "$LOCK" --output "$RUN/test-$variant"
  "${SCORE[@]}" "${BACKENDS[@]}" --split test --manifest "$MANIFEST/test.jsonl" --comparison-lock "$LOCK" \
    --predictions "$RUN/test-$variant" --private-output "$RUN/test-${variant}_scoring.json" \
    --output "$AGG/test-$variant.json"
done
"${FINAL[@]}" report --lock "$LOCK" --validation "$AGG/validation.json" \
  --adapter-scores "$AGG/test-adapter.json" --base-scores "$AGG/test-base.json" --out "$AGG"
```

Review the paired denominators, invalid outputs and scorer failures. Complete `report.md` with task coverage, throughput and limits from the actual host. Verify the adapter, configuration, evaluation records and aggregate files on durable private storage before releasing the instance.
