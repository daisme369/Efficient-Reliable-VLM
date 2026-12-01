"""Build the approved, private Q1 manifest from the pinned releases."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import asdict, dataclass
import gzip
import hashlib
from itertools import batched, chain
import json
import math
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from PIL import Image
from pyarrow.parquet import ParquetFile

from cxr_research.data.q1_reports import extract_findings


DECISION = "q1-mapping-20261129-v1"
REVIEW_SHA256 = "7ab03b6192dd0664ca89b96e9ed78f3c8ef32f5a514fa775db5b1d2777cf3b50"
SPLITS = ("train", "validation", "test")
SCHEMA = "cxr-q1-v1"
GRADES = {"5_A+", "6_A++"}
VIEWS = {"PA": 0, "AP": 1, "LATERAL": 2, "LL": 2, "RL": 2}
FRONTAL = {"PA", "AP"}
ANSWER_FIELDS = (
    "text", "answer_level", "answer_type", "name_tag", "laterality", "regions",
    "obs_entities", "obs_entities_parents", "obs_categories", "obs_subcategories",
    "certainty", "positiveness", "modifiers",
)


@dataclass(frozen=True)
class Frame:
    dicom_id: str
    path: str
    width: int
    height: int
    view: str


def digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def document_digest(path: Path) -> str:
    return hashlib.sha256(path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()


def json_line(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


def csv_rows(path: Path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        yield from csv.DictReader(file)


def parquet_rows(path: Path, columns: list[str]):
    for batch in ParquetFile(path).iter_batches(columns=columns):
        yield from batch.to_pylist()


def numeric_id(value: str, prefix: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(f"{prefix}?[0-9]{{8}}", value):
        raise ValueError("invalid source patient or study identifier")
    return value.removeprefix(prefix)


def source_split(value: str) -> str:
    value = {"validate": "validation", "val": "validation"}.get(value, value)
    if value not in SPLITS:
        raise ValueError("unknown source split")
    return value


def view_key(frame: Frame) -> tuple[int, str, str]:
    return VIEWS.get(frame.view, 3), frame.view, frame.dicom_id


def reserve_patients(ms_cxr: Path, ownership: dict[str, tuple[str, str]]) -> set[str]:
    source = json.loads(ms_cxr.read_text(encoding="utf-8"))
    images = {row["id"]: PurePosixPath(row["file_name"]).stem for row in source["images"]}
    by_split = {name: set() for name in SPLITS[1:]}
    for annotation in source["annotations"]:
        split = source_split(annotation["split"])
        if split in by_split:
            by_split[split].add(ownership[images[annotation["image_id"]]][0])
    excluded = by_split["validation"] | by_split["test"]
    if len(excluded) != 256 or any(len(patients) != 128 for patients in by_split.values()):
        raise ValueError("the pinned MS-CXR Q2 reserve must contain 256 disjoint patients")
    return excluded


def image_index(paths: dict[str, Path], root: Path, counts: Counter):
    ownership = {}
    patient_splits = defaultdict(set)
    study_owners = defaultdict(set)
    conflicts = set()
    for row in csv_rows(paths["jpg_split"]):
        image = row["dicom_id"]
        patient = numeric_id(row["subject_id"], "p")
        study = numeric_id(row["study_id"], "s")
        previous = ownership.setdefault(image, (patient, study))
        if previous != (patient, study):
            conflicts.update((previous[0], patient))
            counts["image_owner_conflict"] += 1
        patient_splits[patient].add(source_split(row["split"]))
        study_owners[study].add(patient)
    conflicts.update(patient for patient, splits in patient_splits.items() if len(splits) != 1)
    conflicts.update(patient for owners in study_owners.values() if len(owners) != 1 for patient in owners)
    reserve = reserve_patients(paths["ms_cxr"], ownership)
    if reserve & conflicts:
        raise ValueError("a Q2 reserve patient has conflicting source assignments")
    qba_patients = defaultdict(set)
    for row in parquet_rows(paths["qba_patients"], ["patient_id", "split"]):
        qba_patients[numeric_id(row["patient_id"], "p")].add(source_split(row["split"]))
    conflicts.update(patient for patient, splits in qba_patients.items() if splits != patient_splits.get(patient))
    if reserve & conflicts:
        raise ValueError("a Q2 reserve patient has conflicting QBA assignments")
    metadata = {}
    jpg_dir = paths["jpg_views"].parent.relative_to(root).as_posix()
    for row in csv_rows(paths["jpg_views"]):
        image = row["dicom_id"]
        p, s = numeric_id(row["subject_id"], "p"), numeric_id(row["study_id"], "s")
        owner = ownership.get(image)
        if owner != (p, s):
            conflicts.add(p)
            if owner:
                conflicts.add(owner[0])
            counts["image_metadata_owner_conflict"] += 1
            continue
        frame = Frame(
            image, f"{jpg_dir}/files/p{p[:2]}/p{p}/s{s}/{image}.jpg",
            int(row["Columns"]), int(row["Rows"]), row["ViewPosition"].strip().upper(),
        )
        if metadata.setdefault(image, frame) != frame:
            conflicts.add(p)
            counts["duplicate_conflicting_image_metadata"] += 1
    if reserve & conflicts:
        raise ValueError("a Q2 reserve patient has conflicting image metadata")
    counts["identity_conflict_patients"] = len(conflicts)
    counts["q2_reserved_patients"] = len(reserve)
    by_study = defaultdict(list)
    excluded = reserve | conflicts
    for image, frame in metadata.items():
        p, s = ownership[image]
        if p not in excluded:
            by_study[p, s].append(frame)
    for frames in by_study.values():
        frames.sort(key=view_key)
    published = {patient: next(iter(splits)) for patient, splits in patient_splits.items() if patient not in excluded}
    return ownership, by_study, published, reserve, conflicts


def jpeg_checks(root: Path, by_study, counts: Counter) -> set[str]:
    def check(frame):
        try:
            with (root / frame.path).open("rb") as file:
                file.seek(-2, 2)
                end = file.read() == b"\xff\xd9"
                file.seek(0)
                with Image.open(file) as image:
                    if image.format != "JPEG" or image.size != (frame.width, frame.height):
                        return "jpeg_header_or_frame_mismatch"
                    if not end:
                        image.load()
                        return "jpeg_readable_with_trailing_bytes"
            return "jpeg_readable_header"
        except (OSError, ValueError, SyntaxError):
            return "jpeg_missing_or_unreadable"

    readable = set()
    checked = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for batch in batched(chain.from_iterable(by_study.values()), 10000):
            for frame, status in zip(batch, pool.map(check, batch), strict=True):
                counts[status] += 1
                if status in ("jpeg_readable_header", "jpeg_readable_with_trailing_bytes"):
                    readable.add(frame.dicom_id)
            checked += len(batch)
            if checked % 100000 == 0:
                print(f"Checked {checked:,} JPEG files", flush=True)
    return readable


def findings_rows(path: Path, by_study, excluded, readable, counts: Counter):
    with ZipFile(path) as archive:
        entries = defaultdict(list)
        for item in archive.infolist():
            if not item.filename.endswith(".txt"):
                continue
            parts = PurePosixPath(item.filename).parts
            p, s = numeric_id(parts[-2], "p"), numeric_id(PurePosixPath(parts[-1]).stem, "s")
            if p not in excluded:
                entries[p, s].append(item)
            else:
                counts["findings_patient_excluded"] += 1
        for (p, s), items in sorted(entries.items()):
            if len(items) != 1:
                counts["duplicate_report_key"] += len(items)
                continue
            if (p, s) not in by_study:
                counts["report_without_exact_study_images"] += 1
                continue
            frames = by_study[p, s]
            if any(frame.dicom_id not in readable for frame in frames):
                counts["findings_study_with_unreadable_view"] += 1
                continue
            try:
                target, status = extract_findings(archive.read(items[0]).decode("utf-8"))
            except (UnicodeDecodeError, OSError, ValueError):
                counts["unreadable_report"] += 1
                continue
            counts["findings_" + status] += 1
            if target is not None:
                yield row("findings", p, s, frames, target, {"report": items[0].filename})


def question_cohort(paths, excluded, counts: Counter):
    questions = defaultdict(dict)
    fields = ["patient_id", "study_id", "question_id"]
    for entry in parquet_rows(paths["qba_questions"], fields + ["question.quality.rating"]):
        p, s, q = numeric_id(entry["patient_id"], "p"), numeric_id(entry["study_id"], "s"), entry["question_id"]
        grade = entry["question.quality.rating"]
        if p in excluded:
            counts["qba_patient_excluded"] += 1
        elif grade not in GRADES:
            counts["qba_grade_excluded"] += 1
        elif q in questions[p, s]:
            raise ValueError("duplicate question in the pinned question metadata")
        else:
            questions[p, s][q] = (grade, set())
    for entry in parquet_rows(paths["qba_question_images"], fields + ["image_id"]):
        p, s, q = numeric_id(entry["patient_id"], "p"), numeric_id(entry["study_id"], "s"), entry["question_id"]
        if q in questions.get((p, s), {}):
            questions[p, s][q][1].add(entry["image_id"])
    return questions


def answer_tree(parts: list, path=()):
    if not isinstance(parts, list):
        raise ValueError("answer roots or children are malformed")
    tree, flattened = [], []
    for index, part in enumerate(parts):
        if not isinstance(part, dict) or not isinstance(part.get("text"), str):
            raise ValueError("answer part cannot be represented by the QBA scorer")
        part_path = (*path, index)
        children, descendants = answer_tree(part.get("sub_answers", []), part_path)
        target = {key: part[key] for key in ANSWER_FIELDS if key in part}
        target["sub_answers"] = children
        tree.append(target)
        flattened.append((part_path, part))
        flattened.extend(descendants)
    return tree, flattened


def acceptable_boxes(localization, frame: Frame, counts: Counter):
    if localization.get("is_fallback") is not False:
        counts["grounding_fallback_or_unknown"] += 1
        return None
    if localization.get("localization_quality") not in (3, 4) or localization.get("missing_localization"):
        counts["grounding_incomplete"] += 1
        return None
    boxes = localization.get("bboxes")
    if not isinstance(boxes, list) or not boxes:
        counts["grounding_no_box"] += 1
        return None
    for box in boxes:
        if (not isinstance(box, list) or len(box) != 4
                or any(type(v) not in {int, float} or not math.isfinite(v) for v in box)
                or not (0 <= box[0] < box[2] <= frame.width and 0 <= box[1] < box[3] <= frame.height)):
            counts["grounding_invalid_box_set"] += 1
            return None
    return boxes


def model_boxes(boxes: list, frame: Frame) -> list:
    return [
        [math.floor(x1 * 1000 / frame.width), math.floor(y1 * 1000 / frame.height),
         math.ceil(x2 * 1000 / frame.width), math.ceil(y2 * 1000 / frame.height)]
        for x1, y1, x2, y2 in boxes
    ]


def row(task, patient, study, frames, target, source, question=None):
    identity = [task, patient, study, source.get("question_id"), [frame.dicom_id for frame in frames]]
    result = {
        "sample_id": hashlib.sha256(json_line(identity).encode("utf-8")).hexdigest(),
        "task": task, "subject_id": patient, "study_id": study,
        "images": [asdict(frame) for frame in frames], "target": target, "source": source,
    }
    if question is not None:
        result["question"] = question
    return result


def qba_rows(paths, by_study, excluded, readable, counts: Counter):
    cohort = question_cohort(paths, excluded, counts)
    dimensions = {}
    columns = ["patient_id", "study_id", "image_id", "img.width", "img.height"]
    for entry in parquet_rows(paths["qba_frames"], columns):
        p, s, image = numeric_id(entry["patient_id"], "p"), numeric_id(entry["study_id"], "s"), entry["image_id"]
        if (p, s) in cohort:
            dims = entry["img.width"], entry["img.height"]
            if dimensions.setdefault((p, s, image), dims) != dims:
                dimensions[p, s, image] = None
                counts["qba_conflicting_frame_dimensions"] += 1
    with ZipFile(paths["qba_qa"]) as archive:
        members = defaultdict(list)
        for item in archive.infolist():
            if not item.filename.endswith(".qa.json"):
                continue
            parts = PurePosixPath(item.filename).parts
            p, s = numeric_id(parts[-2], "p"), numeric_id(parts[-1].split(".")[0], "s")
            if (p, s) in cohort:
                members[p, s].append(item)
        for (p, s), selected in sorted(cohort.items()):
            items = members.get((p, s), [])
            if len(items) != 1:
                counts["qba_missing_or_duplicate_study_questions"] += len(selected)
                continue
            record = json.loads(archive.read(items[0]))
            if (numeric_id(record["patient_id"], "p"), numeric_id(record["study_id"], "s")) != (p, s):
                counts["qba_inconsistent_study_questions"] += len(selected)
                continue
            release = defaultdict(list)
            for question in record["questions"]:
                if question["question_id"] in selected:
                    release[question["question_id"]].append(question)
            available = [
                frame for frame in by_study.get((p, s), [])
                if frame.view in FRONTAL and frame.dicom_id in readable
                and dimensions.get((p, s, frame.dicom_id)) == (frame.width, frame.height)
            ]
            for question_id, (grade, associated) in sorted(selected.items()):
                raw = release.get(question_id, [])
                if len(raw) != 1:
                    counts["qba_missing_or_duplicate_question"] += 1
                    continue
                question = raw[0]
                archive_grade = (question.get("question_quality") or {}).get("rating")
                if archive_grade not in GRADES:
                    counts["qba_archive_grade_ineligible"] += 1
                    continue
                if archive_grade != grade:
                    counts["qba_eligible_grade_disagreement"] += 1
                text = question.get("question")
                if not isinstance(text, str) or not text.strip():
                    counts["qba_empty_question"] += 1
                    continue
                frames = [frame for frame in available if frame.dicom_id in associated]
                counts["qba_unusable_associated_image_pairs"] += len(associated) - len(frames)
                if not frames:
                    counts["qba_no_exact_readable_frontal"] += 1
                    continue
                try:
                    answers, parts = answer_tree(question.get("answers", []))
                except ValueError:
                    counts["qba_malformed_answer_structure"] += 1
                    continue
                counts["qba_answer_parts"] += len(parts)
                counts["qba_questions_with_nested_answers"] += any(len(path) > 1 for path, _ in parts)
                source = {"question_id": question_id, "archive_member": items[0].filename,
                          "grade": grade, "archive_grade": archive_grade}
                part_ids = [part.get("answer_id") for _, part in parts]
                if any(not isinstance(part_id, str) or not part_id for part_id in part_ids) or len(set(part_ids)) != len(part_ids):
                    counts["qba_missing_or_duplicate_answer_id"] += 1
                    continue
                if any(part["text"].strip() for _, part in parts):
                    vqa_source = source | {"answer_parts": [{"path": list(path), "answer_id": part["answer_id"]}
                                                            for path, part in parts]}
                    yield row("vqa", p, s, frames[:1], {"answers": answers}, vqa_source, text)
                else:
                    counts["qba_no_usable_answer_text"] += 1
                for frame in frames:
                    targets = []
                    for part_path, part in parts:
                        locations = part.get("localization") or {}
                        location = locations.get(frame.dicom_id) if isinstance(locations, dict) else None
                        if location is None:
                            counts["grounding_missing_exact_localization"] += 1
                            continue
                        if not isinstance(location, dict) or location.get("image_id") != frame.dicom_id:
                            counts["grounding_localization_identity_conflict"] += 1
                            continue
                        boxes = acceptable_boxes(location, frame, counts)
                        if boxes is not None:
                            counts["grounding_many_boxes"] += len(boxes) > 1
                            counts["grounding_eligible_negative_parts"] += part.get("positiveness") == "neg"
                            targets.append({"path": list(part_path), "answer_id": part["answer_id"],
                                            "boxes": model_boxes(boxes, frame), "boxes_px": boxes})
                    if targets:
                        yield row("grounding", p, s, [frame], {"parts": targets}, source, text)
                    else:
                        counts["grounding_image_without_eligible_part"] += 1


def assign_patients(eligible: set[str], published: dict[str, str]):
    weights = {"train": 8, "validation": 1, "test": 1}
    slots = {name: len(eligible) * weights[name] // 10 for name in SPLITS}
    by_remainder = sorted(SPLITS, key=lambda name: -(len(eligible) * weights[name] % 10))
    for name in by_remainder[:len(eligible) - sum(slots.values())]:
        slots[name] += 1
    assigned = {p: published[p] for p in eligible if published[p] != "train"}
    pinned = Counter(assigned.values())
    if any(pinned[name] > slots[name] for name in SPLITS):
        raise ValueError("published holdouts exceed the requested patient split targets")
    remaining = sorted(eligible - assigned.keys(), key=lambda p: (hashlib.sha256(f"42:{p}".encode()).digest(), p))
    begin = 0
    for name in SPLITS:
        end = begin + slots[name] - pinned[name]
        assigned.update(dict.fromkeys(remaining[begin:end], name))
        begin = end
    return assigned, slots, pinned


def split_files(spool: Path, out: Path, eligible, published, reserve):
    assignment, slots, pinned = assign_patients(eligible, published)
    (out / "patient_assignments.jsonl").write_text(
        "".join(json_line({"subject_id": p, "split": assignment[p]}) for p in sorted(assignment)),
        encoding="utf-8", newline="\n",
    )
    seen_ids = set()
    groups = {name: {key: set() for key in ("patients", "studies", "images")} for name in SPLITS}
    tasks = {name: Counter() for name in SPLITS}
    task_sets = defaultdict(lambda: {key: set() for key in ("patients", "studies", "images")})
    box_parts = Counter()
    handles = {name: (out / f"{name}.jsonl").open("w", encoding="utf-8", newline="\n") for name in SPLITS}
    try:
        with spool.open(encoding="utf-8") as source:
            for line in source:
                item = json.loads(line)
                patient, task = item["subject_id"], item["task"]
                name = assignment[patient]
                if item["sample_id"] in seen_ids:
                    raise ValueError("duplicate stable sample ID")
                seen_ids.add(item["sample_id"])
                item["split"] = name
                handles[name].write(json_line(item))
                measures = {"patients": {patient}, "studies": {item["study_id"]},
                            "images": {frame["dicom_id"] for frame in item["images"]}}
                for measure, values in measures.items():
                    groups[name][measure].update(values)
                    task_sets[name, task][measure].update(values)
                tasks[name][task] += 1
                if task == "grounding":
                    box_parts[name] += len(item["target"]["parts"])
    finally:
        for handle in handles.values():
            handle.close()
    overlap = {}
    for index, first in enumerate(SPLITS):
        for other in SPLITS[index + 1:]:
            overlap[f"{first}/{other}"] = {key: len(values & groups[other][key]) for key, values in groups[first].items()}
    q2 = {name: len(group["patients"] & reserve) for name, group in groups.items()}
    if any(value for operation in overlap.values() for value in operation.values()) or any(q2.values()):
        raise ValueError("patient, study, image, or Q2 isolation failed")
    if any(len(groups[name]["patients"]) != slots[name] for name in SPLITS):
        raise ValueError("written patient totals differ from the expected split")
    totals = {name: {**{key: len(values) for key, values in group.items()}, "rows": sum(tasks[name].values())}
              for name, group in groups.items()}
    totals_all = {key: sum(totals[name][key] for name in SPLITS) for key in totals["train"]}
    return {
        "protocol": "Q1 project split", "seed": 42, "ordering": "SHA-256 of UTF-8 '42:<subject_id>', then subject_id",
        "rounding": "largest remainder, train/validation/test tie order", "target_patients": slots,
        "pinned_eligible_patients": {name: pinned[name] for name in SPLITS[1:]},
        "published_pin_disagreements": sum(assignment[p] != published[p] for p in eligible if published[p] != "train"),
        "subject_assignments_sha256": digest(out / "patient_assignments.jsonl"), "pairwise_overlap": overlap,
        "q2_reserve_patients": len(reserve), "q2_patient_overlap": q2, "counts": totals,
        "percentages": {name: {key: 100 * count / totals_all[key] if totals_all[key] else 0
                               for key, count in totals[name].items()} for name in SPLITS},
        "task_rows": {name: dict(tasks[name]) for name in SPLITS},
        "task_coverage": {name: {task: {key: len(values) for key, values in task_sets[name, task].items()}
                                 for task in sorted(tasks[name])} for name in SPLITS},
        "shared_findings_vqa_studies": {name: len(task_sets[name, "findings"]["studies"] & task_sets[name, "vqa"]["studies"])
                                       for name in SPLITS},
        "grounding_scored_parts": dict(box_parts),
    }


def build(data: Path, output: Path, aggregate: Path, decision: Path, review: Path):
    data, output, aggregate = data.resolve(), output.resolve(), aggregate.resolve()
    if data not in output.parents or output.exists():
        raise ValueError("specify a new private manifest directory under the data root")
    if aggregate == data or data in aggregate.parents or aggregate.exists():
        raise ValueError("specify a new aggregate directory outside the private data root")
    if document_digest(review) != REVIEW_SHA256 or DECISION not in decision.read_text(encoding="utf-8"):
        raise ValueError("the approved Q1 decision and review are required")
    jpg = data / "mimic-cxr-jpg/2.1.0"
    qba = data / "mimic-ext-cxr-qba/1.0.1"
    ap = qba / "exports/A_frontal/metadata/Ap_q1M"
    paths = {
        "jpg_split": jpg / "mimic-cxr-2.0.0-split.csv.gz",
        "jpg_views": jpg / "mimic-cxr-2.0.0-metadata.csv.gz",
        "reports": data / "mimic-cxr/2.1.0/mimic-cxr-reports.zip",
        "ms_cxr": data / "ms-cxr/MS_CXR_Local_Alignment_v1.1.0.json",
        "qba_qa": qba / "exports/A_frontal/qa.zip",
        "qba_frames": qba / "metadata/image_metadata.parquet",
        "qba_patients": qba / "metadata/patient_metadata.parquet",
        "qba_questions": ap / "question_metadata.parquet",
        "qba_question_images": ap / "question_image_metadata.parquet",
    }
    print("Hashing pinned sources", flush=True)
    fingerprints = {name: {"path": path.relative_to(data).as_posix(), "bytes": path.stat().st_size,
                           "sha256": digest(path)} for name, path in paths.items()}
    counts = Counter()
    print("Checking exact identity, Q2 reserve and JPEG frames", flush=True)
    ownership, studies, published, reserve, conflicts = image_index(paths, data, counts)
    del ownership
    readable = jpeg_checks(data, studies, counts)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".q1-build-", dir=output.parent) as temp:
        work = Path(temp)
        spool = work / "eligible.jsonl"
        staged = work / "manifest"
        staged.mkdir(mode=0o700)
        eligible = set()
        with spool.open("w", encoding="utf-8", newline="\n") as handle:
            inputs = (
                ("Mapping Findings", findings_rows(paths["reports"], studies, reserve | conflicts, readable, counts)),
                ("Mapping structured QBA and anatomical boxes", qba_rows(paths, studies, reserve | conflicts, readable, counts)),
            )
            for phase, items in inputs:
                print(phase, flush=True)
                for item in items:
                    eligible.add(item["subject_id"])
                    handle.write(json_line(item))
        print("Assigning patients and verifying split isolation", flush=True)
        split = split_files(spool, staged, eligible, published, reserve)
        summary = {
            "schema": SCHEMA, "decision_id": DECISION, "decision_sha256": document_digest(decision),
            "review_sha256": REVIEW_SHA256,
            "source_files": fingerprints, "manifest_sha256": {name: digest(staged / f"{name}.jsonl") for name in SPLITS},
            "counts_and_exclusions": dict(counts), "task_rows": split["task_rows"],
            "grounding_scored_parts": split["grounding_scored_parts"],
            "geometry": "XYXY native pixels. Model grid floors starts and ceils ends at 1000 units per image axis.",
            "jpeg_validation": "JPEG headers and source dimensions. Decode files without the final end marker at EOF.",
        }
        for name, payload in (("manifest_summary.json", summary), ("split_audit.json", split)):
            (staged / name).write_text(json_line(payload), encoding="utf-8")
        staged.rename(output)
    aggregate.mkdir(parents=True)
    for name, payload in (("manifest_summary.json", summary), ("split_audit.json", split)):
        (aggregate / name).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("Verified manifest hashes and split audit saved", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--private-output", type=Path, required=True)
    parser.add_argument("--aggregate-output", type=Path, required=True)
    parser.add_argument("--decision", type=Path, default=Path("mapping_decision.md"))
    parser.add_argument("--review", type=Path, default=Path("mapping_review.md"))
    args = parser.parse_args()
    build(args.data_root, args.private_output, args.aggregate_output, args.decision, args.review)


if __name__ == "__main__":
    main()
