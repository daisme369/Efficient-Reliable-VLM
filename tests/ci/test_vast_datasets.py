"""Exercise dataset setup with synthetic S3 metadata and no network access."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from types import SimpleNamespace
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/gpu"))
import vast_datasets as vast


class VastDatasetTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = self.root / ".env"
        self.env.write_text(
            'mimic_cxr_jpg="aws s3 sync s3://private-bucket/mimic-cxr-jpg/2.1.0/ E:/ignored"\n'
            "mimic_cxr_database=s3://private-bucket/mimic-cxr/2.1.0\n"
            "aws_access_key_id=unrelated-private-value\n",
            encoding="utf-8",
        )

    def test_partial_configuration_fetches_available_releases_then_resumes_after_edit(self):
        command = ["fetch", "--run", "Q1", "--env-file", str(self.env), "--data-root", str(self.root / "data")]
        result = io.StringIO()

        def available(root, preset, releases, sources, env):
            return dict.fromkeys(sources, "ready")

        with (patch.object(vast, "load_aws_environment", return_value={}),
              patch.object(vast, "fetch", side_effect=available) as fetch, redirect_stdout(result)):
            self.assertEqual(vast.main(command), 2)
            self.assertEqual(set(fetch.call_args.args[3]), {"jpeg", "report"})
        self.assertEqual(json.loads(result.getvalue())["missing_endpoints"],
                         ["MIMIC_CXR_QBA_S3_URI", "MS_CXR_S3_URI"])
        self.assertNotIn("private-bucket", result.getvalue())
        with self.env.open("a", encoding="utf-8") as out:
            out.write("mimic_cxr_qba=s3://private-bucket/mimic-ext-cxr-qba/1.0.1\n"
                      "ms_cxr=s3://private-bucket/ms-cxr/1.1.0\n")
        with (patch.object(vast, "load_aws_environment", return_value={}),
              patch.object(vast, "fetch", side_effect=available), redirect_stdout(io.StringIO())):
            self.assertEqual(vast.main(command), 0)

    def test_q1_downloads_only_report_objects_and_reuses_finished_archive(self):
        calls = []

        def aws(executable, environment, arguments):
            calls.append(arguments)
            if arguments[:2] == ["s3api", "head-object"]:
                return '{"ContentLength":4}'
            self.assertEqual(arguments[:2], ["s3", "cp"])
            Path(arguments[3]).write_bytes(b"test")
            return ""

        with patch.object(vast, "aws_read", side_effect=aws):
            for _ in range(2):
                vast.fetch_release("aws", {}, self.root, vast.RELEASES["report"],
                                   {"bucket": "private-bucket", "prefix": "mimic-cxr/2.1.0/"},
                                   vast.Q1_OBJECTS["report"])
        copies = [cmd[2] for cmd in calls if cmd[:2] == ["s3", "cp"]]
        self.assertEqual(copies, [f"s3://private-bucket/mimic-cxr/2.1.0/{item}"
                                  for item in vast.Q1_OBJECTS["report"]])
        self.assertEqual((self.root / "mimic-cxr/2.1.0/mimic-cxr-reports.zip").read_bytes(), b"test")

    def test_new_release_uses_declared_env_key_and_rejects_wrong_release(self):
        extra = [("FUTURE_SOURCE", "future-fixture", "3.0", "future-fixture/3.0")]
        releases = vast.selected_releases(None, extra)
        self.env.write_text("future_source=s3://private-bucket/future-fixture/\n")
        self.assertEqual(vast.read_sources(self.env, releases)["future_source"]["prefix"], "future-fixture/3.0/")
        self.env.write_text("future_source=s3://private-bucket/future-fixture/2.0/\n")
        with self.assertRaisesRegex(vast.ContractError, "future_source") as caught:
            vast.read_sources(self.env, releases)
        self.assertNotIn("private-bucket", str(caught.exception))

    def test_ssh_sends_endpoints_only_and_requires_strict_host_key(self):
        args = SimpleNamespace(ssh="vast-research", checkout="/workspace/checkout", data_root=Path("/private/data"),
                               run="q1", extra=[], env_file=self.env, forward_aws=False)
        sources = {"jpeg": {"bucket": "private-bucket", "prefix": "mimic-cxr-jpg/2.1.0/"}}
        response = SimpleNamespace(stdout='{"datasets":{"jpeg":"ready"},"missing_endpoints":[]}', returncode=0)
        with patch.object(vast.subprocess, "run", return_value=response) as ssh:
            self.assertEqual(vast.fetch_over_ssh(args, sources), {"jpeg": "ready"})
        call = ssh.call_args
        self.assertIn("StrictHostKeyChecking=yes", call.args[0])
        self.assertNotIn("private-bucket", " ".join(call.args[0]))
        self.assertEqual(json.loads(call.kwargs["input"]), {"sources": sources, "aws": {}})
