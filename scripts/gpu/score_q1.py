"""Score saved Q1 predictions locally and write aggregate and private results."""

import argparse
import csv
from functools import partial
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import traceback
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from cxr_research.evaluation import q1
from cxr_research.utils.errors import ContractError
from cxr_research.utils.hashing import digest, file_hash
from cxr_research.utils.io import write_json


RADGRAPH_VERSION = "0.1.18"
RADGRAPH_REVISION = "6646433b3ad83a10f6e141db76d0ece44312b236"
RADGRAPH_SHA256 = "fadb5a3454e8996714b609e3105a07e447fa61aa88fffe966b650959475117b6"
RADGRAPH_ENCODER_REVISION = "6172dbfa7c061d635a4b86761b80e324e1995496"
CHEXBERT_REVISION = "6d22a96d73f18d0a7cf5b0dbebdac50cf8e4c1aa"
CHEXBERT_AIMI_SHA256 = "6550703c92d640e1e04d8105a7a185d76ece0f25fcbf033d292785bf22c0fde1"
BERT_REVISION = "86b5e0934494bd15c9632b12f734a8a67f723594"
QBA_REVISION = "bb026e9bbe207e0872bd71c8008bf7e988fb8fc9"
JUDGE_REVISION = "db1f81ad4b8c7e39777509fac66c652eb0a52f91"


def score_config(chexbert_sha256, radgraph_encoder_revision):
    if (not re.fullmatch(r"[a-f0-9]{64}", chexbert_sha256 or "")
            or not re.fullmatch(r"[a-f0-9]{40}", radgraph_encoder_revision or "")):
        raise ContractError("set the CheXbert checkpoint SHA-256 and the immutable RadGraph encoder revision")
    return {
        "schema": "q1-scoring-v1",
        "implementation_sha256": {"module": file_hash(Path(q1.__file__)), "command": file_hash(Path(__file__)),
                                  "geometry": file_hash(Path(q1.__file__).with_name("m1.py"))},
        "radgraph": {"version": RADGRAPH_VERSION, "model": "radgraph-xl", "revision": RADGRAPH_REVISION,
                     "archive_sha256": RADGRAPH_SHA256, "encoder_revision": radgraph_encoder_revision,
                     "reward_level": "partial", "batch_rows": 32, "aggregation": "macro"},
        "chexbert": {"revision": CHEXBERT_REVISION, "checkpoint_sha256": chexbert_sha256,
                     "bert_revision": BERT_REVISION, "aggregation": "positive-label micro F1",
                     "zero_denominator": None, "invalid_prediction": "all labels nonpositive", "max_tokens": 512},
        "radstrucvqa": {"revision": QBA_REVISION, "judge": "hugging-quants/Meta-Llama-3.1-8B-Instruct-AWQ-INT4",
                        "judge_revision": JUDGE_REVISION, "metrics": ["logical", "entity"], "batch_rows": 32,
                        "temperature": 0.0, "max_tokens": 2048, "merge_children": False, "max_hierarchy_level": None,
                        "gpu_memory_utilization": 0.9, "cpu_offload_gb": 8.0,
                        "aggregation": "macro over scored rows", "invalid_prediction": 0},
        "grounding": {"unit": "answer-part/image", "path": "zero-based ordinal", "grid": [0, 1000],
                      "frame": "native pixel XYXY", "prediction_transform": "scale by native width and height; no rounding or clipping",
                      "boxes": "union IoU", "accuracy_min_iou": 0.5, "invalid_prediction": 0},
    }


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path, expected_hash):
    checksum = hashlib.sha256()
    with path.open("rb") as lines:
        rows = []
        for line in lines:
            checksum.update(line)
            rows.append(json.loads(line))
    if checksum.hexdigest() != expected_hash:
        raise ContractError("a Q1 scoring input changed or differs from its recorded checksum")
    return rows


def _verified_rows(manifest, predictions, split, lock, config_hash):
    metadata_bytes = (predictions / "metadata.json").read_bytes()
    metadata = json.loads(metadata_bytes)
    manifest_hash = file_hash(manifest)
    if (metadata.get("split") != split or metadata.get("manifest_sha256") != manifest_hash
            or metadata.get("variant") not in {"base", "adapter"}
            or not re.fullmatch(r"[a-f0-9]{40}", str(metadata.get("model_revision")))):
        raise ContractError("Q1 prediction metadata disagrees with the selected split or manifest")
    variant = metadata["variant"]
    adapter_weights = metadata.get("adapter_weights_sha256")
    if (variant == "adapter" and not re.fullmatch(r"[a-f0-9]{64}", str(adapter_weights))
            or variant == "base" and adapter_weights is not None):
        raise ContractError("Q1 prediction metadata disagrees with the adapter or base model variant")
    lock_hash = None
    if split == "test":
        if lock is None:
            raise ContractError("test scoring requires a frozen Q1 comparison lock")
        lock_bytes = lock.read_bytes()
        lock_hash = hashlib.sha256(lock_bytes).hexdigest()
        locked = json.loads(lock_bytes)
        if (metadata.get("comparison_lock_sha256") != lock_hash
                or locked.get("test_manifest_sha256") != manifest_hash
                or locked.get("model_revision") != metadata.get("model_revision")
                or locked.get("inference") != metadata.get("inference")
                or variant == "adapter" and locked.get("adapter_weights_sha256") != adapter_weights
                or locked.get("scorer_config_sha256") != config_hash):
            raise ContractError("Q1 model, manifest, scorer settings or prediction provenance differ from the comparison lock")
    if set(metadata.get("tasks", {})) != set(q1.TASKS):
        raise ContractError("Q1 prediction metadata must contain all three tasks")

    outputs = []
    for task in q1.TASKS:
        path = predictions / f"{task}.jsonl"
        recorded = metadata["tasks"][task]
        if recorded.get("filename") != path.name:
            raise ContractError("Q1 prediction file differs from its metadata")
        rows = _read_jsonl(path, recorded.get("sha256"))
        if recorded.get("rows") != len(rows) or any(row.get("task") != task for row in rows):
            raise ContractError("Q1 prediction file has the wrong task or row count")
        outputs.extend(rows)
    references = _read_jsonl(manifest, manifest_hash)
    if any(row.get("split") != split for row in references):
        raise ContractError("Q1 scoring manifest includes another split")
    provenance = {"variant": metadata["variant"], "model_revision": metadata["model_revision"], "split": split,
                  "adapter_weights_sha256": adapter_weights,
                  "manifest_sha256": manifest_hash, "comparison_lock_sha256": lock_hash,
                  "prediction_metadata_sha256": hashlib.sha256(metadata_bytes).hexdigest()}
    return references, outputs, provenance


def _check_commit(path, pin):
    head = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True)
    status = subprocess.run(["git", "-C", str(path), "status", "--porcelain"], capture_output=True, text=True)
    if head.returncode or head.stdout.strip() != pin or status.returncode or status.stdout.strip():
        raise ContractError("scorer source checkout must match the pinned commit and have a clean worktree")


def _check_snapshot(path, revision, model=None):
    if not path.is_dir() or path.name != revision or path.parent.name != "snapshots":
        raise ContractError("scorer model must be a complete immutable Hugging Face snapshot directory")
    if model and path.parent.parent.name != f"models--{model.replace('/', '--')}":
        raise ContractError("scorer snapshot does not belong to the pinned model")


def _chunks(rows, batch_rows):
    for offset in range(0, len(rows), batch_rows):
        yield rows[offset:offset + batch_rows]


def _radgraph(rows, config, resources, work):
    from importlib.metadata import version
    from radgraph import F1RadGraph

    if version("radgraph") != config["version"]:
        raise ContractError("RadGraph must use the pinned package version")
    archive = Path(resources["radgraph_archive"])
    if file_hash(archive) != config["archive_sha256"]:
        raise ContractError("RadGraph XL weights archive checksum differs from the scorer lock")
    model_cache = work / config["model"]
    with tarfile.open(archive, mode="r:gz") as bundle:
        bundle.extractall(model_cache, filter="data")
    config_path = model_cache / "config.json"
    archive_config = _read_json(config_path)
    indexer = archive_config["dataset_reader"]["token_indexers"]["bert"]
    embedder = archive_config["model"]["embedder"]["token_embedders"]["bert"]
    encoder = Path(resources["radgraph_encoder"])
    _check_snapshot(encoder, config["encoder_revision"], indexer["model_name"])
    if embedder["model_name"] != indexer["model_name"]:
        raise ContractError("RadGraph XL uses different embedder and tokenizer checkpoints")
    indexer["model_name"] = embedder["model_name"] = str(encoder)
    write_json(config_path, archive_config)
    scorer = F1RadGraph(reward_level=config["reward_level"], model_type=config["model"],
                        model_cache_dir=str(work), cuda=-1)

    def score(batch):
        hyps, refs = zip(*batch)
        _, scores, _, _ = scorer(hyps=list(hyps), refs=list(refs))
        return [float(value) if q1._finite_score(value) else None for value in scores]

    return _score_batches(rows, config["batch_rows"], score)


def _chexbert(rows, config, resources, work):
    source = Path(resources["chexbert_source"])
    _check_commit(source, config["revision"])
    checkpoint = Path(resources["chexbert_checkpoint"])
    if file_hash(checkpoint) != config["checkpoint_sha256"]:
        raise ContractError("CheXbert checkpoint checksum differs from the scoring lock")
    bert = Path(resources["chexbert_bert"])
    _check_snapshot(bert, config["bert_revision"], "google-bert/bert-base-uncased")
    sys.path.insert(0, str(source / "src"))
    import pandas as pd
    from transformers import BertModel, BertTokenizer

    tokenizer = import_module("bert_tokenizer")
    datasets = import_module("datasets.unlabeled_dataset")
    models = import_module("models.bert_labeler")
    labeler = import_module("label")
    tokenizer.pd = SimpleNamespace(read_csv=partial(pd.read_csv, keep_default_na=False, dtype=str))
    datasets.BertTokenizer = SimpleNamespace(from_pretrained=lambda _: BertTokenizer.from_pretrained(str(bert)))
    models.BertModel = SimpleNamespace(from_pretrained=lambda _: BertModel.from_pretrained(str(bert)))
    labeler.load_unlabeled_data = partial(labeler.load_unlabeled_data, num_workers=0)
    records = work / "findings.csv"
    with records.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["Report Impression"])
        writer.writerows([value] for value in rows)
    labels = labeler.label(str(checkpoint), str(records))
    return [[int(value == 1) for value in vector] for vector in zip(*labels)]


def _score_batches(rows, batch_rows, score):
    def scored(batch):
        values = score(batch)
        if len(values) != len(batch):
            raise ContractError("scorer batch result does not match its inputs")
        return values

    results = []
    for batch in _chunks(rows, batch_rows):
        try:
            results.extend(scored(batch))
        except Exception:
            traceback.print_exc()
            for row in batch:
                try:
                    results.extend(scored([row]))
                except Exception:
                    traceback.print_exc()
                    results.append(None)
    return results


def _radstrucvqa(rows, config, resources, work):
    source = Path(resources["qba_source"])
    _check_commit(source, config["revision"])
    sys.path[:0] = [str(source / "cxr_qba_utils"), str(source / "cxr_qba_train" / "src")]
    from cxr_qba_train.metrics.structural_metric import StructuralMetric
    from cxr_qba_utils.datastrucs.qa_pairs import Answer
    from pydantic import ValidationError

    judge = Path(resources["judge_snapshot"])
    _check_snapshot(judge, config["judge_revision"], config["judge"])
    scorer = StructuralMetric(metrics=config["metrics"], nli_llm_model=str(judge), gpu=True, unload_models=False,
                              temperature=config["temperature"], max_tokens=config["max_tokens"],
                              gpu_memory_utilization=config["gpu_memory_utilization"], cpu_offload_gb=config["cpu_offload_gb"],
                              merge_children=config["merge_children"], max_hierarchy_level=config["max_hierarchy_level"])
    parsed, results = [], {}
    for sample_id, predictions, references, sizes in rows:
        try:
            reference = [Answer.model_validate(part) for part in references]
        except ValidationError:
            results[sample_id] = (None, None, "invalid_reference")
            continue
        try:
            prediction = [Answer.model_validate(part) for part in predictions]
        except ValidationError:
            results[sample_id] = (None, None, "invalid_output")
            continue
        parsed.append((sample_id, prediction, reference, sizes))

    logs = Path(resources["logs"]) / "judge"
    logs.mkdir(exist_ok=True)
    # Initialize once so GPU or checkpoint failures surface as run failures.
    if parsed:
        from cxr_qba_train.metrics.utils.nli_llm import NliLlm
        scorer.nli_model = NliLlm(**scorer.nli_args)

    def score(batch):
        ids, predictions, references, sizes = zip(*batch)
        scorer.reset(log_dir=str(logs))
        scorer.add_batch(pred=list(predictions), target=list(references), sample_ids=list(ids), image_sizes=list(sizes),
                         compute_batch_scores=True)
        scores = scorer.compute(return_aggregated=False)
        result = []
        for logical, entity in zip(scores["logical/f1"], scores["entity/f1"]):
            logical = float(logical) if q1._finite_score(logical) else None
            entity = float(entity) if q1._finite_score(entity) else None
            result.append((logical, entity, None if logical is not None and entity is not None else "judge_error"))
        return result

    for (sample_id, *_), result in zip(parsed, _score_batches(parsed, config["batch_rows"], score), strict=True):
        results[sample_id] = result if result is not None else (None, None, "judge_error")
    return [results[sample_id] for sample_id, *_ in rows]


BACKENDS = {"radgraph": _radgraph, "chexbert": _chexbert, "radstrucvqa": _radstrucvqa}


def _worker(name, input_path, output_path):
    job = _read_json(input_path)
    scores = BACKENDS[name](job["items"], job["config"], job["resources"], input_path.parent)
    write_json(output_path, scores)


def _evaluate(backend, config, items, executable, resources, private_logs):
    environment = os.environ.copy()
    environment.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                       DO_NOT_TRACK="1", VLLM_NO_USAGE_STATS="1", WANDB_DISABLED="true", TOKENIZERS_PARALLELISM="false")
    if backend == "chexbert":
        environment["CUDA_VISIBLE_DEVICES"] = ""
    with TemporaryDirectory(prefix=f"{backend}-", dir=private_logs) as directory:
        input_path = Path(directory) / "input.json"
        output_path = Path(directory) / "scores.json"
        write_json(input_path, {"items": items, "config": config, "resources": resources})
        with (private_logs / f"{backend}.log").open("w", encoding="utf-8") as log:
            result = subprocess.run([str(executable), "-B", str(Path(__file__).resolve()), "--worker", backend,
                                     str(input_path), str(output_path)],
                                    env=environment, stdout=log, stderr=subprocess.STDOUT)
        if result.returncode or not output_path.is_file():
            raise ContractError(f"{backend} failed to run. Inspect its log in the private scoring directory")
        return _read_json(output_path)


def main():
    os.umask(0o077)
    if len(sys.argv) == 5 and sys.argv[1] == "--worker" and sys.argv[2] in BACKENDS:
        _worker(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]))
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--show-config", action="store_true")
    parser.add_argument("--chexbert-sha256", default=CHEXBERT_AIMI_SHA256)
    parser.add_argument("--radgraph-encoder-revision", default=RADGRAPH_ENCODER_REVISION)
    parser.add_argument("--split", choices=("validation", "test"))
    for arg in ("manifest", "predictions", "comparison-lock", "output", "private-root", "private-output",
                "radgraph-python", "radgraph-archive", "radgraph-encoder", "chexbert-python", "chexbert-source",
                "chexbert-checkpoint", "chexbert-bert", "radstrucvqa-python", "qba-source", "judge-snapshot"):
        parser.add_argument(f"--{arg}", type=Path)
    args = parser.parse_args()
    try:
        config = score_config(args.chexbert_sha256, args.radgraph_encoder_revision)
        config_hash = digest(config)
        if args.show_config:
            print(json.dumps({"scorer_config_sha256": config_hash, "scorer_config": config}, indent=2, sort_keys=True))
            return 0
        resource_names = ("radgraph_archive", "radgraph_encoder", "chexbert_source", "chexbert_checkpoint",
                          "chexbert_bert", "qba_source", "judge_snapshot")
        if not all(getattr(args, name) for name in (*resource_names, "split", "manifest", "predictions", "output",
                                                    "private_root", "private_output")):
            raise ContractError("scoring requires the split, inputs, outputs, private root and all evaluator resources")
        private = args.private_root.resolve()
        manifest, predictions_dir, private_output = (path.resolve() for path in
                                                     (args.manifest, args.predictions, args.private_output))
        if any(not path.is_relative_to(private) or path.is_relative_to(ROOT)
               for path in (manifest, predictions_dir, private_output)):
            raise ContractError("manifest, predictions and audit output must belong to the access-controlled root outside the checkout")
        output = args.output.resolve()
        lock = args.comparison_lock.resolve() if args.comparison_lock else None
        if output == private_output or any(path in (manifest, lock) or path.is_relative_to(predictions_dir)
                                           for path in (output, private_output)):
            raise ContractError("use distinct standard aggregate and private audit paths outside the prediction directory")
        references, predictions, provenance = _verified_rows(manifest, predictions_dir, args.split, lock, config_hash)
        output.parent.mkdir(parents=True, exist_ok=True)
        private_output.parent.mkdir(parents=True, exist_ok=True)
        logs = private_output.with_suffix(".logs")
        logs.mkdir(exist_ok=True)
        resources = {name: str(getattr(args, name).resolve()) for name in resource_names} | {"logs": str(logs)}
        adapters = {name: partial(_evaluate, name, config[name], executable=getattr(args, name + "_python") or sys.executable,
                                  resources=resources, private_logs=logs) for name in BACKENDS}
        metrics, audit = q1.score_rows(references, predictions, radgraph=adapters["radgraph"],
                                       chexbert=adapters["chexbert"], radstruc=adapters["radstrucvqa"])
        write_json(private_output, {"provenance": provenance, "rows": audit})
        write_json(output, {"schema": "q1-metrics-v1", **provenance, "scorer_config_sha256": config_hash,
                            "scorer_config": config, "metrics": metrics})
        print(f"Q1 {args.split} aggregate metrics and private audit written.")
        return 0
    except ContractError as error:
        print(f"Q1 scoring blocked: {error}", file=sys.stderr)
        return 2
    except Exception as error:
        print(f"Q1 scoring failed ({type(error).__name__}). Input values are recorded in private logs when available.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
