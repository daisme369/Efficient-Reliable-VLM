"""Freeze a Q1 comparison or summarize a completed paired evaluation."""

import argparse
import hashlib
import json
from pathlib import Path
import re


LABELS = {
    "radgraph_f1": "RadGraph F1",
    "chexbert_f1": "CheXbert F1",
    "radstrucvqa_logical_f1": "RadStrucVQA Logical F1",
    "radstrucvqa_entity_f1": "RadStrucVQA Entity F1",
    "miou": "mIoU",
    "acc_at_iou_0_5": "Acc@IoU 0.5",
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")


def file_digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def freeze(args):
    report = read(args.split_audit)
    settings = read(args.inference)
    scoring = read(args.scorer_config)
    validation = read(args.validation)
    test_hash = report.get("manifest_sha256", {}).get("test")
    scorer_hash = scoring["scorer_config_sha256"]
    revision = settings.get("processor_revision")
    adapter_hash = validation.get("adapter_weights_sha256")
    if (report.get("reviewed") is not True or file_digest(args.test_manifest) != test_hash
            or not re.fullmatch(r"[a-f0-9]{40}", revision or "")
            or not re.fullmatch(r"[a-f0-9]{64}", adapter_hash or "")
            or settings.get("model_id") != "google/medgemma-1.5-4b-it"
            or validation.get("model_revision") != revision or validation.get("variant") != "adapter"
            or validation.get("split") != "validation"
            or validation.get("manifest_sha256") != report["manifest_sha256"].get("validation")
            or validation.get("scorer_config_sha256") != scorer_hash):
        raise ValueError("the reviewed manifest, validation scores and inference settings must match")
    write(args.output, {"test_manifest_sha256": test_hash, "model_revision": revision, "adapter_weights_sha256": adapter_hash,
                        "inference": settings, "scorer_config_sha256": scorer_hash})


def comparison(adapter, base, lock, lock_hash):
    expected = {"manifest_sha256": lock["test_manifest_sha256"], "comparison_lock_sha256": lock_hash,
                "scorer_config_sha256": lock["scorer_config_sha256"], "model_revision": lock["model_revision"],
                "split": "test", "schema": "q1-metrics-v1"}
    for scores, variant in ((adapter, "adapter"), (base, "base")):
        weights = lock["adapter_weights_sha256"] if variant == "adapter" else None
        if (scores.get("variant") != variant or scores.get("adapter_weights_sha256") != weights
                or any(scores.get(key) != value for key, value in expected.items())
                or set(scores["metrics"]) != set(LABELS)):
            raise ValueError("test metrics do not belong to the same locked comparison")
    comparisons = {}
    for metric in LABELS:
        a, b = adapter["metrics"][metric], base["metrics"][metric]
        paired = (a["eligible"], a["eligible_ids_sha256"], a["scored"], a["scored_ids_sha256"]) == (
            b["eligible"], b["eligible_ids_sha256"], b["scored"], b["scored_ids_sha256"])
        delta = a["score"] - b["score"] if paired and a["score"] is not None and b["score"] is not None else None
        comparisons[metric] = {"paired_rows": paired, "delta": delta}
    return comparisons


def format_score(value):
    return "Unavailable" if value is None else f"{value:.4f}"


def summarize(args):
    adapter, base, validation, lock = map(read, (args.adapter_scores, args.base_scores, args.validation, args.lock))
    lock_hash = file_digest(args.lock)
    results = comparison(adapter, base, lock, lock_hash)
    if (validation.get("variant") != "adapter" or validation.get("split") != "validation"
            or validation.get("model_revision") != lock["model_revision"]
            or validation.get("adapter_weights_sha256") != lock["adapter_weights_sha256"]
            or validation.get("scorer_config_sha256") != lock["scorer_config_sha256"]
            or set(validation["metrics"]) != set(LABELS)):
        raise ValueError("validation scores do not belong to the locked adapter comparison")
    paths = [args.out / name for name in ("metrics.json", "base_metrics.json", "report.md")]
    if any(path.exists() for path in paths):
        raise ValueError("comparison outputs already exist")
    args.out.mkdir(parents=True, exist_ok=True)
    report = [
        "# Q1 MedGemma comparison", "",
        f"MedGemma revision `{lock['model_revision']}`. Scores and deltas are fractions.",
        "The Q1 project split is held out from adapter fine-tuning. Grounding measures QBA anatomical localization.",
        "", "| Test metric | Base | Q1 | Base scored / eligible | Q1 scored / eligible | Base invalid | Q1 invalid | Q1 − base |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, label in LABELS.items():
        a, b = adapter["metrics"][key], base["metrics"][key]
        report.append(f"| {label} | {format_score(b['score'])} | {format_score(a['score'])} | "
                      f"{b['scored']} / {b['eligible']} | {a['scored']} / {a['eligible']} | "
                      f"{b['invalid_outputs']} | {a['invalid_outputs']} | {format_score(results[key]['delta'])} |")
    mismatched = [LABELS[key] for key, result in results.items() if not result["paired_rows"]]
    incomplete = [label for key, label in LABELS.items()
                  if any(scores["metrics"][key]["scorer_errors"] for scores in (adapter, base))]
    if mismatched:
        report.extend(["", "The eligible or scored row IDs differed for " + ", ".join(mismatched) + "."])
    if incomplete:
        report.extend(["", "Scorer errors reduced coverage for " + ", ".join(incomplete) + ". Counts are in the metrics files."])
    for direction, predicate in (("Gains", lambda value: value > 0), ("Regressions", lambda value: value < 0)):
        labels = [LABELS[key] for key, result in results.items() if result["delta"] is not None and predicate(result["delta"])]
        report.extend(["", f"**{direction}**", "", ", ".join(labels) if labels else "None among paired scores."])
    report.extend(["", "## Q1 validation", "", "| Metric | Score | Scored / eligible | Invalid |", "| --- | ---: | ---: | ---: |"])
    for key, label in LABELS.items():
        val = validation["metrics"][key]
        report.append(f"| {label} | {format_score(val['score'])} | {val['scored']} / {val['eligible']} | {val['invalid_outputs']} |")
    write(paths[0], {"schema": "q1-comparison-v1", "test": adapter, "validation": validation, "comparison": results})
    write(paths[1], base)
    with paths[2].open("x", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(report) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    lock = commands.add_parser("freeze")
    for arg in ("split-audit", "test-manifest", "inference", "scorer-config", "validation", "output"):
        lock.add_argument(f"--{arg}", type=Path, required=True)
    report = commands.add_parser("report")
    for arg in ("adapter-scores", "base-scores", "validation", "lock", "out"):
        report.add_argument(f"--{arg}", type=Path, required=True)
    args = parser.parse_args()
    (freeze if args.command == "freeze" else summarize)(args)


if __name__ == "__main__":
    main()
