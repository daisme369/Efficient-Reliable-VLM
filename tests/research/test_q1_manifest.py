"""Synthetic Q1 release-to-manifest checks for task eligibility and isolation."""

import csv
import gzip
import hashlib
from importlib.util import find_spec
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile


HAS_DATA_DEPS = all(find_spec(name) is not None for name in ("PIL", "pyarrow"))
if HAS_DATA_DEPS:
    from PIL import Image
    import pyarrow as pa
    from pyarrow.parquet import write_table

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from cxr_research.data import q1, q1_audit


def write_csv(path, rows):
    with gzip.open(path, "wt", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def localization(image, boxes):
    return {"image_id": image, "is_fallback": False, "localization_quality": 4,
            "missing_localization": [], "bboxes": boxes}


def synthetic_release(root):
    data = root / "data"
    jpg = data / "mimic-cxr-jpg/2.1.0"
    reports = data / "mimic-cxr/2.1.0"
    qba = data / "mimic-ext-cxr-qba/1.0.1"
    ms = data / "ms-cxr"
    ap = qba / "exports/A_frontal/metadata/Ap_q1M"
    for directory in (jpg, reports, ms, ap, qba / "metadata"):
        directory.mkdir(parents=True)

    splits, metadata, patients, frames, ms_images, ms_annotations = [], [], [], [], [], []
    with ZipFile(reports / "mimic-cxr-reports.zip", "w") as archive:
        for index in range(276):
            p, s = str(99000000 + index), str(95000000 + index)
            reserved = index >= 20
            split = {18: "validate", 19: "test"}.get(index, "train")
            prefix = f"files/p99/p{p}"
            patients.append({"patient_id": f"p{p}", "split": split})
            views = [(f"image-{index}", "AP")]
            if index == 0:
                views = [
                    ("other", "OBLIQUE"), ("lateral", "LL"), ("ap-secondary", "AP"),
                    ("pa-preferred", "PA"), ("pa-earlier", "PA"),
                ]
            for image, view in views:
                splits.append({"dicom_id": image, "subject_id": p, "study_id": s, "split": split})
                metadata.append({"dicom_id": image, "subject_id": p, "study_id": s,
                                 "Columns": 80, "Rows": 40, "ViewPosition": view})
                frames.append({"patient_id": f"p{p}", "study_id": f"s{s}", "image_id": image,
                               "img.width": 80, "img.height": 40})
                if reserved:
                    ms_images.append({"id": index, "file_name": f"{prefix}/s{s}/{image}.jpg"})
                    ms_annotations.append({"image_id": index, "split": "val" if index < 148 else "test"})
                else:
                    folder = jpg / prefix / f"s{s}"
                    folder.mkdir(parents=True, exist_ok=True)
                    Image.new("L", (80, 40)).save(folder / f"{image}.jpg")
            body = "FINDINGS:    \n" if index == 1 else "FINDINGS: No left finding.\n  Possible small right finding.\n"
            archive.writestr(f"{prefix}/s{s}.txt", b"\xff" if reserved else body + "IMPRESSION: Excluded.")
    write_csv(jpg / "mimic-cxr-2.0.0-split.csv.gz", splits)
    write_csv(jpg / "mimic-cxr-2.0.0-metadata.csv.gz", metadata)
    (ms / "MS_CXR_Local_Alignment_v1.1.0.json").write_text(
        json.dumps({"images": ms_images, "annotations": ms_annotations}), encoding="utf-8",
    )
    write_table(pa.Table.from_pylist(patients), qba / "metadata/patient_metadata.parquet")
    write_table(pa.Table.from_pylist(frames), qba / "metadata/image_metadata.parquet")

    negative = {
        "answer_id": "child", "text": "No right finding.", "answer_level": 1,
        "answer_type": "details", "name_tag": "synthetic-label", "laterality": "right",
        "obs_entities": ["synthetic entity"], "certainty": "uncertain", "positiveness": "neg",
        "localization": {"ap-secondary": localization("ap-secondary", [[1, 1, 16, 13], [15, 4, 21, 10]])},
    }
    answer = {
        "answer_id": "parent", "text": "Look at the right region.", "obs_entities": [],
        "answer_level": 0, "answer_type": "main_answer",
        "sub_answers": [negative],
        "localization": {
            "pa-preferred": localization("ap-secondary", [[1, 1, 16, 13]]),
            "ap-secondary": localization("ap-secondary", [[2, 2, 8, 8], [5, 3, 5, 9]]),
        },
    }
    no_box = {"answer_id": "unlocalized", "text": "Synthetic answer.", "obs_entities": [],
              "answer_level": 0, "answer_type": "main_answer", "sub_answers": []}
    chosen = [
        (0, "multi", "5_A+", ("pa-preferred", "ap-secondary", "lateral"), [answer]),
        (0, "vqa-only", "6_A++", ("pa-preferred",), [no_box]),
        (0, "outside-grade", "4_A", ("pa-preferred",), [no_box]),
        (1, "empty-findings", "6_A++", ("image-1",), [no_box]),
        (20, "q2-reserve", "6_A++", ("image-20",), [no_box]),
    ]
    qa_metadata, qa_images, records = [], [], {}
    for index, question_id, grade, image_ids, answers in chosen:
        p, s = f"p{99000000 + index}", f"s{95000000 + index}"
        ids = {"patient_id": p, "study_id": s, "question_id": question_id}
        qa_metadata.append(ids | {"question.quality.rating": grade})
        qa_images.extend(ids | {"image_id": image_id} for image_id in image_ids)
        record = records.setdefault((p, s), {"patient_id": p, "study_id": s, "questions": []})
        archive_grade = "6_A++" if question_id == "multi" else grade
        record["questions"].append({"question_id": question_id, "question_quality": {"rating": archive_grade},
                                    "question": "Synthetic question?", "answers": answers})
    write_table(pa.Table.from_pylist(qa_metadata), ap / "question_metadata.parquet")
    write_table(pa.Table.from_pylist(qa_images), ap / "question_image_metadata.parquet")
    with ZipFile(qba / "exports/A_frontal/qa.zip", "w") as archive:
        for (p, s), record in records.items():
            body = b"unreadable reserved payload" if p == "p99000020" else json.dumps(record)
            archive.writestr(f"files/p99/{p}/{s}.qa.json", body)

    decision, review = root / "decision.md", root / "review.md"
    decision.write_text("Synthetic approval q1-mapping-20261129-v1.", encoding="utf-8")
    review.write_text("Synthetic mapping review.", encoding="utf-8")
    return data, decision, review


@unittest.skipUnless(HAS_DATA_DEPS, "Q1 manifest test requires Pillow and PyArrow")
class Q1ManifestTests(unittest.TestCase):
    def test_build_preserves_exact_views_target_hierarchy_and_task_eligibility(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            data, decision, review = synthetic_release(root)
            first = data / "manifest-a"
            aggregate = root / "aggregate-a"
            with patch.object(q1, "REVIEW_SHA256", hashlib.sha256(review.read_bytes()).hexdigest()):
                q1.build(data, first, aggregate, decision, review)
                q1.build(data, data / "manifest-b", root / "aggregate-b", decision, review)
            names = ("train", "validation", "test")
            for name in (*names, "patient_assignments"):
                self.assertEqual((first / f"{name}.jsonl").read_bytes(),
                                 (data / "manifest-b" / f"{name}.jsonl").read_bytes())
            rows = [row for name in names for row in read_jsonl(first / f"{name}.jsonl")]
            summary = json.loads((aggregate / "manifest_summary.json").read_text(encoding="utf-8"))
            audit = json.loads((aggregate / "split_audit.json").read_text(encoding="utf-8"))
            assignments = {r["subject_id"]: r["split"] for r in read_jsonl(first / "patient_assignments.jsonl")}
            reviewed = q1_audit.audit(data, first, data / "manifest-b")
            self.assertTrue(reviewed["reviewed"])
            self.assertEqual(reviewed["manifest_sha256"], summary["manifest_sha256"])
            self.assertEqual(reviewed["q2_reserve_overlap"],
                             {name: dict.fromkeys(("patients", "studies", "images"), 0) for name in names})

            self.assertEqual(len(rows), 23)
            self.assertEqual(len(assignments), 20)
            self.assertEqual(audit["target_patients"], {"train": 16, "validation": 2, "test": 2})
            self.assertEqual({p for p, split in assignments.items() if split == "validation"},
                             {"99000009", "99000018"})
            self.assertEqual({p for p, split in assignments.items() if split == "test"},
                             {"99000010", "99000019"})
            self.assertEqual(audit["pinned_eligible_patients"], {"validation": 1, "test": 1})
            self.assertEqual(audit["q2_reserve_patients"], 256)
            self.assertEqual(audit["q2_patient_overlap"], dict.fromkeys(names, 0))
            self.assertEqual(audit["pairwise_overlap"], {
                pair: {"patients": 0, "studies": 0, "images": 0} for pair in (
                    "train/validation", "train/test", "validation/test",
                )
            })
            for name in names:
                self.assertEqual(summary["manifest_sha256"][name],
                                 hashlib.sha256((first / f"{name}.jsonl").read_bytes()).hexdigest())
            primary = [row for row in rows if row["subject_id"] == "99000000"]
            self.assertEqual({r["split"] for r in primary}, {"train"})
            findings, = [row for row in primary if row["task"] == "findings"]
            self.assertEqual(findings["target"], "No left finding.\n  Possible small right finding.")
            self.assertEqual([frame["dicom_id"] for frame in findings["images"]],
                             ["pa-earlier", "pa-preferred", "ap-secondary", "lateral", "other"])
            vqa = {r["source"]["question_id"]: r for r in rows if r["task"] == "vqa"}
            self.assertEqual(set(vqa), {"multi", "vqa-only", "empty-findings"})
            self.assertEqual([frame["dicom_id"] for frame in vqa["multi"]["images"]], ["pa-preferred"])
            self.assertEqual(vqa["multi"]["source"]["grade"], "5_A+")
            self.assertEqual(vqa["multi"]["source"]["archive_grade"], "6_A++")
            self.assertEqual(vqa["multi"]["target"]["answers"], [{
                "text": "Look at the right region.", "obs_entities": [], "answer_level": 0,
                "answer_type": "main_answer", "sub_answers": [{
                    "text": "No right finding.", "answer_level": 1, "answer_type": "details",
                    "name_tag": "synthetic-label", "laterality": "right", "obs_entities": ["synthetic entity"],
                    "certainty": "uncertain", "positiveness": "neg", "sub_answers": [],
                }],
            }])
            self.assertEqual(vqa["multi"]["source"]["answer_parts"], [
                {"path": [0], "answer_id": "parent"}, {"path": [0, 0], "answer_id": "child"},
            ])
            self.assertEqual([row["task"] for row in rows if row["subject_id"] == "99000001"], ["vqa"])
            ground, = [row for row in rows if row["task"] == "grounding"]
            self.assertEqual(ground["images"][0]["dicom_id"], "ap-secondary")
            self.assertEqual(ground["target"]["parts"], [{
                "path": [0, 0], "answer_id": "child", "boxes_px": [[1, 1, 16, 13], [15, 4, 21, 10]],
                "boxes": [[12, 25, 200, 325], [187, 100, 263, 250]],
            }])
            counts = summary["counts_and_exclusions"]
            for key, value in {
                "findings_empty_explicit": 1, "findings_patient_excluded": 256,
                "qba_patient_excluded": 1, "qba_grade_excluded": 1, "qba_eligible_grade_disagreement": 1,
                "grounding_missing_exact_localization": 3, "grounding_localization_identity_conflict": 1,
                "grounding_invalid_box_set": 1, "grounding_eligible_negative_parts": 1,
            }.items():
                with self.subTest(exclusion=key):
                    self.assertEqual(counts[key], value)

    def test_split_rejects_reusing_a_study_image_or_q2_patient(self):
        patients = [f"synthetic-{index}" for index in range(10)]
        published = dict.fromkeys(patients, "train") | {patients[8]: "validation", patients[9]: "test"}
        sample_rows = [
            {"sample_id": f"row-{index}", "subject_id": patient, "study_id": f"study-{index}",
             "task": "findings", "images": [{"dicom_id": f"image-{index}"}]}
            for index, patient in enumerate(patients)
        ]
        violations = {
            "shared study": ({"study_id": "study-0"}, set()),
            "shared image": ({"images": [{"dicom_id": "image-0"}]}, set()),
            "Q2 patient": ({}, {patients[9]}),
        }
        for mode, (changes, reserve) in violations.items():
            with self.subTest(mode=mode), TemporaryDirectory() as temporary:
                root = Path(temporary)
                rows = [*sample_rows[:-1], sample_rows[-1] | changes]
                spool = root / "eligible.jsonl"
                spool.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "patient, study, image, or Q2 isolation failed"):
                    q1.split_files(spool, root, set(patients), published, reserve)


if __name__ == "__main__":
    unittest.main()
