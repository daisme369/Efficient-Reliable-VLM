"""Synthetic coverage for test locking and paired metric denominators."""

from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "gpu" / "finalize_q1.py"
SPEC = spec_from_file_location("finalize_q1", SCRIPT)
assert SPEC and SPEC.loader
finalize = module_from_spec(SPEC)
SPEC.loader.exec_module(finalize)


class Q1ComparisonTests(unittest.TestCase):
    def test_freeze_binds_validation_adapter_and_test_hash(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            args = SimpleNamespace(**{name: root / (name + ".json") for name in
                                       ("split_audit", "test_manifest", "inference", "scorer_config", "validation", "output")})
            args.test_manifest.write_text("synthetic test manifest", encoding="utf-8")
            test_hash = finalize.file_digest(args.test_manifest)
            validation_hash, revision, adapter_hash, scorer_hash = "a" * 64, "b" * 40, "c" * 64, "d" * 64
            inputs = {
                args.split_audit: {"reviewed": True, "manifest_sha256": {"test": test_hash, "validation": validation_hash}},
                args.inference: {"model_id": "google/medgemma-1.5-4b-it", "processor_revision": revision},
                args.scorer_config: {"scorer_config_sha256": scorer_hash},
                args.validation: {"variant": "adapter", "split": "validation", "model_revision": revision,
                                  "manifest_sha256": validation_hash, "adapter_weights_sha256": adapter_hash,
                                  "scorer_config_sha256": scorer_hash},
            }
            for path, value in inputs.items():
                path.write_text(json.dumps(value), encoding="utf-8")
            finalize.freeze(args)
            lock = finalize.read(args.output)
            self.assertEqual(lock["adapter_weights_sha256"], adapter_hash)
            self.assertEqual(lock["test_manifest_sha256"], test_hash)
            args.test_manifest.write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "must match"):
                finalize.freeze(args)

    def test_unpaired_rows_have_no_delta_and_wrong_adapter_fails(self):
        lock = {"test_manifest_sha256": "manifest", "scorer_config_sha256": "scorers",
                "model_revision": "base-rev", "adapter_weights_sha256": "adapter-rev"}
        provenance = {"schema": "q1-metrics-v1", "manifest_sha256": "manifest", "split": "test",
                      "comparison_lock_sha256": "lock", "model_revision": "base-rev", "scorer_config_sha256": "scorers"}

        def verified(variant, value, weights):
            return provenance | {"variant": variant, "adapter_weights_sha256": weights,
                                 "metrics": {key: {"score": value, "eligible": 2, "eligible_ids_sha256": "xy",
                                                   "scored": 1, "scored_ids_sha256": "x"} for key in finalize.LABELS}}

        adapter, base = verified("adapter", 0.75, "adapter-rev"), verified("base", 0.50, None)
        self.assertTrue(all(metric["delta"] == 0.25
                            for metric in finalize.comparison(adapter, base, lock, "lock").values()))
        adapter["metrics"]["miou"]["scored_ids_sha256"] = "y"
        self.assertIsNone(finalize.comparison(adapter, base, lock, "lock")["miou"]["delta"])
        with self.assertRaisesRegex(ValueError, "same locked comparison"):
            finalize.comparison(adapter | {"adapter_weights_sha256": "unexpected"}, base, lock, "lock")
