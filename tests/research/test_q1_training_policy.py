"""Verify the canonical training gate without GPU, model weights or real data."""

from contextlib import redirect_stderr, redirect_stdout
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
from cxr_research.data import q1_manifest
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

    def test_lock_checks_identity_audit_and_actual_bytes(self):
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
            with patch.object(q1_manifest, "MANIFEST_LOCK", lock_path):
                output = io.StringIO()
                with redirect_stdout(output):
                    q1_manifest.main(["--manifest-dir", str(root), "--split-audit", str(audit_path)])
                self.assertEqual(json.loads(output.getvalue()), {"status": "verified", "manifest_sha256": hashes})
                audit_path.write_text(json.dumps(audit | {"deterministic_rebuild": False}))
                with self.assertRaisesRegex(ContractError, "reviewed split audit"):
                    q1_manifest.verify_reviewed_manifest(root, audit_path)
                audit_path.write_text(json.dumps(audit))
                (root / "train.jsonl").write_text("changed")
                with self.assertRaisesRegex(ContractError, "manifest changed"):
                    q1_manifest.verify_reviewed_manifest(root, audit_path)
                summary_path.write_text(json.dumps(summary | {"decision_id": "alternate"}))
                with self.assertRaisesRegex(ContractError, "locked Q1 snapshot"):
                    q1_manifest.verify_reviewed_manifest(root, audit_path)

    @unittest.skipUnless(all(find_spec(name) for name in ("torch", "PIL")), "Q1 runtime dependencies unavailable")
    def test_train_and_probe_reject_unreviewed_manifest_before_gpu_setup(self):
        from cxr_research.training import q1

        with TemporaryDirectory() as temp, patch.object(q1, "runtime") as runtime:
            root = Path(temp)
            (root / "manifest_summary.json").write_text("{}", encoding="utf-8")
            args = SimpleNamespace(manifest_dir=root, split_audit=root / "missing.json")
            for handler in (q1.train, q1.probe):
                with self.subTest(command=handler.__name__), self.assertRaisesRegex(ContractError, "locked Q1 snapshot"):
                    handler(args, q1.DEFAULTS)
            runtime.assert_not_called()
