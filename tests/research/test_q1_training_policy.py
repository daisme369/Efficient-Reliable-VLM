"""Verify the canonical training gate without GPU, model weights or real data."""

from contextlib import redirect_stderr
import hashlib
from importlib.util import find_spec
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from cxr_research.cli import main
from cxr_research.utils.errors import ContractError


class CanonicalLoRATests(unittest.TestCase):
    def test_legacy_real_training_stops_before_reading_manifest(self):
        config = SimpleNamespace(task="medgemma", baseline="B1", data=SimpleNamespace(synthetic=False))
        error = io.StringIO()
        with (patch("cxr_research.cli.load_config", return_value=config),
              patch("cxr_research.cli.load_manifest") as reader, redirect_stderr(error)):
            result = main(["--repository", str(ROOT), "train", "--config", "unused.json"])
        self.assertEqual(result, 2)
        self.assertIn("training.q1 train", error.getvalue())
        reader.assert_not_called()

    def test_retired_rental_commands_stop_before_opening_configs(self):
        for script, options in (
            ("bootstrap.py", ["--train", "--config", "unavailable.json", "--cache", "unused"]),
            ("run_m1.py", ["train", "--config", "unavailable.json"]),
        ):
            with self.subTest(script=script):
                result = subprocess.run([sys.executable, str(ROOT / "scripts/gpu" / script), *options],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertIn("training.q1 train", result.stderr)

    @unittest.skipUnless(all(find_spec(name) for name in ("torch", "PIL")), "Q1 runtime dependencies unavailable")
    def test_lock_checks_identity_audit_and_actual_bytes(self):
        from cxr_research.training import q1

        with TemporaryDirectory() as temp:
            root = Path(temp)
            hashes = {}
            for split in ("train", "validation", "test"):
                data = f"synthetic {split}".encode()
                (root / f"{split}.jsonl").write_bytes(data)
                hashes[split] = hashlib.sha256(data).hexdigest()
            summary = {"schema": "cxr-q1-v1", "decision_id": "fixture", "decision_sha256": "fixture",
                       "review_sha256": "fixture", "manifest_sha256": hashes}
            audit = {"reviewed": True, "deterministic_rebuild": True, "manifest_sha256": hashes,
                     "subject_assignments_sha256": "fixture"}
            summary_path, audit_path, lock_path = (root / name for name in
                                                    ("manifest_summary.json", "split_audit.json", "lock.json"))
            summary_path.write_text(json.dumps(summary))
            audit_path.write_text(json.dumps(audit))
            lock_path.write_text(json.dumps(summary | {"snapshot": "fixture", "subject_assignments_sha256": "fixture"}))
            args = SimpleNamespace(manifest_dir=root, split_audit=audit_path)
            with patch.object(q1, "MANIFEST_LOCK", lock_path):
                self.assertEqual(q1.reviewed_manifest(args), hashes)
                audit_path.write_text(json.dumps(audit | {"deterministic_rebuild": False}))
                with self.assertRaisesRegex(ContractError, "reviewed split audit"):
                    q1.reviewed_manifest(args)
                audit_path.write_text(json.dumps(audit))
                (root / "train.jsonl").write_text("changed")
                with self.assertRaisesRegex(ContractError, "manifest changed"):
                    q1.reviewed_manifest(args)
                summary_path.write_text(json.dumps(summary | {"decision_id": "alternate"}))
                with self.assertRaisesRegex(ContractError, "locked Q1 snapshot"):
                    q1.reviewed_manifest(args)
