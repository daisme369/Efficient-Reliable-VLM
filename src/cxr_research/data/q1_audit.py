"""Audit the written Q1 split and compare independently rebuilt manifest hashes."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
import gzip
import hashlib
import json
from pathlib import Path, PurePosixPath


SPLITS = ("train", "validation", "test")
TASKS = {"findings", "vqa", "grounding"}


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def records(path: Path, hasher=None):
    with path.open("rb") as handle:
        for raw_line in handle:
            if hasher is not None:
                hasher.update(raw_line)
            yield json.loads(raw_line)


def audit(data: Path, manifest: Path, rebuilt: Path) -> dict:
    summary = read_json(manifest / "manifest_summary.json")
    repeat = read_json(rebuilt / "manifest_summary.json")
    original = read_json(manifest / "split_audit.json")
    if summary != repeat or original != read_json(rebuilt / "split_audit.json"):
        raise ValueError("independent builds do not have identical source, task and split records")
    if summary["schema"] != "cxr-q1-v1" or set(summary["manifest_sha256"]) != set(SPLITS):
        raise ValueError("unexpected manifest schema or splits")
    assignment = {}
    assignment_digest = hashlib.sha256()
    for item in records(manifest / "patient_assignments.jsonl", assignment_digest):
        patient, split = item["subject_id"], item["split"]
        if split not in SPLITS or patient in assignment:
            raise ValueError("invalid or duplicate patient assignment")
        assignment[patient] = split
    if assignment_digest.hexdigest() != original["subject_assignments_sha256"]:
        raise ValueError("patient assignment bytes differ from the manifest record")
    with gzip.open(data / summary["source_files"]["jpg_split"]["path"], "rt", encoding="utf-8", newline="") as handle:
        published = {row["dicom_id"]: (row["subject_id"], row["study_id"], row["split"])
                     for row in csv.DictReader(handle)}
    mapping = read_json(data / summary["source_files"]["ms_cxr"]["path"])
    q2_images = {item["image_id"] for item in mapping["annotations"]
                 if item["split"] in {"val", "validate", "validation", "test"}}
    q2_dicom = {PurePosixPath(item["file_name"]).stem for item in mapping["images"] if item["id"] in q2_images}
    q2 = {published[image][0] for image in q2_dicom}
    if len(q2) != 256 or assignment.keys() & q2:
        raise ValueError("a Q2 reserve patient has a Q1 assignment")
    pinned = {"validate": "validation", "test": "test"}
    if any(p in assignment and assignment[p] != pinned[s] for p, _, s in published.values() if s in pinned):
        raise ValueError("a published holdout patient lost their assignment")
    checked = {name: {key: set() for key in ("patients", "studies", "images")} for name in SPLITS}
    unique_samples = set()
    shapes = {name: Counter() for name in SPLITS}
    grounding_parts = Counter()
    for name in SPLITS:
        hasher = hashlib.sha256()
        tasks = Counter()
        for item in records(manifest / f"{name}.jsonl", hasher):
            patient, study, row_id = item["subject_id"], item["study_id"], item["sample_id"]
            frames, task = item["images"], item["task"]
            if (not frames or task not in TASKS or item["split"] != name
                    or assignment.get(patient) != name or row_id in unique_samples):
                raise ValueError("written row has inconsistent assignments, task or sample ID")
            unique_samples.add(row_id)
            images = {frame["dicom_id"] for frame in frames}
            if len(images) != len(frames) or any(published[image][:2] != (patient, study) for image in images):
                raise ValueError("written row points at a duplicate or incorrect study image")
            if task != "findings" and (len(frames) != 1 or frames[0]["view"] not in {"PA", "AP"}):
                raise ValueError("written QBA row uses an incorrect view")
            if task == "findings":
                shapes[name][len(frames)] += 1
            if task == "grounding":
                parts = item["target"]["parts"]
                if not parts or len({tuple(part["path"]) for part in parts}) != len(parts):
                    raise ValueError("written grounding row has invalid reference paths")
                grounding_parts[name] += len(parts)
            checked[name]["patients"].add(patient)
            checked[name]["studies"].add(study)
            checked[name]["images"].update(images)
            tasks[task] += 1
        if hasher.hexdigest() != summary["manifest_sha256"][name]:
            raise ValueError("written split bytes differ from the manifest record")
        if tasks != original["task_rows"][name] or grounding_parts[name] != original["grounding_scored_parts"].get(name, 0):
            raise ValueError("written task counts differ from the manifest record")
        for key, values in checked[name].items():
            if len(values) != original["counts"][name][key]:
                raise ValueError("written identity counts differ from the manifest record")
    for index, a in enumerate(SPLITS):
        for b in SPLITS[index + 1:]:
            for key in ("patients", "studies", "images"):
                if checked[a][key] & checked[b][key]:
                    raise ValueError("written files overlap by patient, study or exact image")
    if set(assignment) != set.union(*(checked[name]["patients"] for name in SPLITS)):
        raise ValueError("written rows do not cover exactly the assigned patients")
    q2_studies = {study for patient, study, _ in published.values() if patient in q2}
    q2_all_images = {image for image, (patient, _, _) in published.items() if patient in q2}
    reserve = {"patients": q2, "studies": q2_studies, "images": q2_all_images}
    q2_overlap = {name: {key: len(values & reserve[key]) for key, values in checked[name].items()} for name in SPLITS}
    if any(overlap for split in q2_overlap.values() for overlap in split.values()):
        raise ValueError("a written row overlaps the Q2 reserve")
    return original | {
        "reviewed": True,
        "reviewer": "Q1 executor",
        "review_method": "Independent read of written rows, source ownership, Q2 reserve and both build summaries",
        "manifest_sha256": summary["manifest_sha256"],
        "deterministic_rebuild": True,
        "q2_reserve_overlap": q2_overlap,
        "findings_rows_by_view_count": {name: dict(shapes[name]) for name in SPLITS},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest-dir", type=Path, required=True)
    parser.add_argument("--rebuilt-manifest-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.data_root, args.manifest_dir, args.rebuilt_manifest_dir)
    if args.output.exists():
        raise ValueError("give the reviewed split audit a new output filename")
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("Reviewed manifest hashes, task coverage and split isolation")


if __name__ == "__main__":
    main()
