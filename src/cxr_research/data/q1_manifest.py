"""Verify the locked Q1 snapshot without loading the training runtime."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from cxr_research.utils.errors import ContractError
from cxr_research.utils.hashing import file_hash


SPLITS = ("train", "validation", "test")
MANIFEST_LOCK = Path(__file__).resolve().parents[3] / "configs/q1-manifest.json"


def manifest_hashes(
    directory: Path, splits: tuple[str, ...], *, expected: dict[str, str] | None = None
) -> dict[str, str]:
    if expected is None:
        summary = json.loads((directory / "manifest_summary.json").read_text(encoding="utf-8"))
        expected = summary["manifest_sha256"]
    actual = {split: file_hash(directory / f"{split}.jsonl") for split in splits}
    if any(expected.get(split) != digest for split, digest in actual.items()):
        raise ContractError("Q1 manifest changed after the mapping and split review")
    return actual


def verify_reviewed_manifest(directory: Path, split_audit: Path) -> dict[str, str]:
    lock = json.loads(MANIFEST_LOCK.read_text(encoding="utf-8"))
    summary = json.loads((directory / "manifest_summary.json").read_text(encoding="utf-8"))
    fields = ("schema", "decision_id", "decision_sha256", "review_sha256", "manifest_sha256")
    if any(summary.get(key) != lock[key] for key in fields):
        raise ContractError(f"LoRA requires the locked Q1 snapshot {lock['snapshot']}")
    audit = json.loads(split_audit.read_text(encoding="utf-8"))
    if (audit.get("reviewed") is not True or audit.get("deterministic_rebuild") is not True
            or audit.get("manifest_sha256") != lock["manifest_sha256"]
            or audit.get("subject_assignments_sha256") != lock["subject_assignments_sha256"]):
        raise ContractError("Q1 requires the reviewed split audit matching all three manifests")
    return manifest_hashes(directory, SPLITS, expected=lock["manifest_sha256"])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest-dir", type=Path, required=True)
    parser.add_argument("--split-audit", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        hashes = verify_reviewed_manifest(args.manifest_dir, args.split_audit)
    except ContractError as error:
        raise SystemExit(str(error)) from None
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as error:
        raise SystemExit(f"Q1 check-manifest failed with {type(error).__name__}") from None
    print(json.dumps({"status": "verified", "manifest_sha256": hashes}))


if __name__ == "__main__":
    main()
