"""Read dataset endpoints from .env and fetch the selected run's inputs on Vast."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
from tempfile import NamedTemporaryFile

from dataset_sync import destination, parse_release_source, private_path, source_settings
from cxr_research.utils.aws_env import AWS_KEYS, CREDENTIAL_KEYS, load_aws_environment
from cxr_research.utils.errors import ContractError


@dataclass(frozen=True)
class Release:
    slug: str
    version: str
    directory: str
    keys: tuple[str, ...]


RELEASES = {
    "jpeg": Release("mimic-cxr-jpg", "2.1.0", "mimic-cxr-jpg/2.1.0", ("mimic_cxr_jpg_s3_uri", "mimic_cxr_jpg")),
    "ms": Release("ms-cxr", "1.1.0", "ms-cxr", ("ms_cxr_s3_uri", "ms_cxr")),
    "report": Release("mimic-cxr", "2.1.0", "mimic-cxr/2.1.0",
                      ("mimic_cxr_s3_uri", "mimic_cxr_database")),
    "qba": Release("mimic-ext-cxr-qba", "1.0.1", "mimic-ext-cxr-qba/1.0.1",
                   ("mimic_cxr_qba_s3_uri", "mimic_cxr_qba")),
}
PRESETS = {
    "q1": ("jpeg", "report", "qba", "ms"),
}
JPEG_METADATA = ("mimic-cxr-2.0.0-split.csv.gz", "mimic-cxr-2.0.0-metadata.csv.gz", "SHA256SUMS.txt", "LICENSE.txt")
RELEASE_METADATA = ("SHA256SUMS.txt", "LICENSE.txt")
Q1_OBJECTS = {
    "jpeg": JPEG_METADATA,
    "report": ("mimic-cxr-reports.zip", *RELEASE_METADATA),
    "qba": (
        "metadata/image_metadata.parquet", "metadata/patient_metadata.parquet", "exports/A_frontal/qa.zip",
        "exports/A_frontal/metadata/Ap_q1M/question_metadata.parquet",
        "exports/A_frontal/metadata/Ap_q1M/question_image_metadata.parquet",
        *RELEASE_METADATA,
    ),
    "ms": ("MS_CXR_Local_Alignment_v1.1.0.json", *RELEASE_METADATA),
}


def selected_releases(preset, extras):
    releases = {name: RELEASES[name] for name in PRESETS.get(preset, ())}
    for key, slug, version, directory in extras:
        key = key.lower()
        if (not re.fullmatch(r"[a-z_][a-z0-9_]*", key) or key in RELEASES or key in releases
                or any(key in release.keys for release in RELEASES.values())
                or not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", item) for item in (slug, version))
                or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", directory)
                or any(part in {".", ".."} for part in directory.split("/"))):
            raise ContractError("invalid or duplicate --extra KEY SLUG VERSION DIRECTORY")
        releases[key] = Release(slug, version, directory, (key,))
    directories = [PurePosixPath(release.directory.casefold()) for release in releases.values()]
    if any(a == b or a in b.parents for i, a in enumerate(directories) for j, b in enumerate(directories) if i != j):
        raise ContractError("dataset destinations overlap")
    if not releases:
        raise ContractError("select a run preset or at least one --extra release")
    return releases


def read_sources(path, releases):
    versions = {name: (release.slug, release.version) for name, release in releases.items()}
    aliases = {name: set(release.keys) for name, release in releases.items()}
    if not path.is_file():
        return {}
    return source_settings(path, versions, aliases, require_all=False)


def aws_read(executable, environment, arguments):
    result = subprocess.run([executable, *arguments], env=environment, capture_output=True, text=True)
    if result.returncode == 0:
        return result.stdout
    message = result.stderr.casefold()
    if any(reason in message for reason in ("accessdenied", "forbidden", "(403)")):
        raise ContractError("access_denied")
    if any(reason in message for reason in ("expiredtoken", "unable to locate credentials", "invalidaccesskeyid",
                                            "invalidtoken", "signaturedoesnotmatch", "unrecognizedclient")):
        raise ContractError("aws_credentials")
    raise ContractError("s3_read_failed")


def fetch_release(executable, environment, root, release, source, objects=None):
    bucket, prefix = source["bucket"], source["prefix"]
    region = ["--region", bucket.split(":")[3]] if bucket.startswith("arn:") else []
    folder = destination(root, release.directory)
    base = f"s3://{bucket}/{prefix}"
    # Give AWS CLI ownership of resume decisions for directory downloads.
    sync_path = "files/" if release.slug == RELEASES["jpeg"].slug and objects is not None else ""
    if objects is None or sync_path:
        contents = aws_read(executable, environment, [
            "s3api", "list-objects-v2", "--bucket", bucket, "--prefix", prefix + sync_path,
            "--max-keys", "1", "--no-paginate", "--output", "json", *region,
        ])
        if not json.loads(contents).get("Contents"):
            raise ContractError("empty_s3_prefix")
        target = destination(root, f"{release.directory}/{sync_path.rstrip('/')}") if sync_path else folder
        for current, directories, _ in os.walk(target):
            if any((path := Path(current) / name).is_symlink() or path.is_junction() for name in directories):
                raise ContractError("linked_download_directory")
        target.mkdir(parents=True, exist_ok=True)
        aws_read(executable, environment, ["s3", "sync", base + sync_path, str(target),
                                           "--no-follow-symlinks", "--no-progress", "--only-show-errors", *region])
    for item in objects or ():
        target = destination(root, f"{release.directory}/{item}")
        details = aws_read(executable, environment, [
            "s3api", "head-object", "--bucket", bucket, "--key", prefix + item, "--output", "json", *region,
        ])
        size = json.loads(details).get("ContentLength")
        if type(size) is not int or size <= 0:
            raise ContractError("invalid_object_size")
        if target.is_file() and target.stat().st_size == size:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as file:
            temporary = Path(file.name)
        try:
            aws_read(executable, environment, ["s3", "cp", base + item, str(temporary),
                                               "--no-progress", "--only-show-errors", *region])
            if temporary.stat().st_size != size:
                raise ContractError("incomplete_object")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def fetch(root, preset, releases, sources, environment, repository=None):
    root = private_path(root) if repository is None else private_path(root, repository)
    executable = shutil.which("aws", path=environment.get("PATH"))
    if not executable:
        raise ContractError("AWS CLI must be on the instance PATH")
    environment = {key: value for key, value in environment.items() if not key.upper().startswith("AWS_ENDPOINT_URL")}
    environment.update(AWS_PAGER="", AWS_CLI_AUTO_PROMPT="off", AWS_IGNORE_CONFIGURED_ENDPOINT_URLS="true")
    result = {}
    for name, source in sources.items():
        try:
            fetch_release(executable, environment, root, releases[name], source,
                          Q1_OBJECTS.get(name) if preset == "q1" else None)
            result[name] = "ready"
        except ContractError as error:
            result[name] = str(error)
        except (OSError, ValueError):
            result[name] = "download_failed"
    return result


def fetch_over_ssh(args, sources):
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", args.ssh)
            or not PurePosixPath(args.checkout).is_absolute()
            or not PurePosixPath(args.data_root.as_posix()).is_absolute()):
        raise ContractError("use an existing SSH config name and absolute Linux checkout/data paths")
    remote = ["python", "scripts/gpu/vast_datasets.py", "receive", "--data-root", args.data_root.as_posix()]
    if args.run:
        remote.extend(["--run", args.run])
    for extra in args.extra:
        remote.extend(["--extra", *extra])
    credentials = {}
    if args.forward_aws:
        environment = load_aws_environment(args.env_file)
        credentials = {key: environment[key] for key in AWS_KEYS if key in environment and key != "AWS_PROFILE"}
        if not all(credentials.get(key) for key in CREDENTIAL_KEYS[:2]):
            raise ContractError("--forward-aws requires AWS access and secret keys")
    command = "cd " + shlex.quote(args.checkout) + " && " + shlex.join(remote)
    result = subprocess.run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", args.ssh, command],
                            input=json.dumps({"sources": sources, "aws": credentials}), capture_output=True, text=True)
    try:
        status = json.loads(result.stdout)
        allowed = {"ready", "access_denied", "aws_credentials", "s3_read_failed", "empty_s3_prefix",
                   "invalid_object_size", "incomplete_object", "linked_download_directory", "download_failed"}
        if result.returncode not in {0, 2} or set(status.get("datasets", {})) != set(sources):
            raise ValueError
        if any(value not in allowed for value in status["datasets"].values()):
            raise ValueError
        return status["datasets"]
    except (ValueError, TypeError, AttributeError):
        raise ContractError("SSH dataset fetch failed; verify the known host, checkout, AWS CLI and private data root") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "fetch", "receive"))
    parser.add_argument("--run", choices=PRESETS, type=str.lower)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--data-root", type=Path)
    parser.add_argument("--ssh", help="existing SSH config name for the rented instance")
    parser.add_argument("--checkout", default="/workspace/efficient-reliable-vlm")
    parser.add_argument("--forward-aws", action="store_true", help="send only scoped AWS keys over the verified SSH channel")
    parser.add_argument("--extra", nargs=4, action="append", default=[], metavar=("KEY", "SLUG", "VERSION", "DIRECTORY"))
    args = parser.parse_args(argv)
    previous_umask = os.umask(0o077)
    try:
        releases = selected_releases(args.run, args.extra)
        if (args.command != "check" and args.data_root is None
                or args.ssh and args.command != "fetch" or args.forward_aws and not args.ssh):
            raise ContractError("fetch requires --data-root; use --ssh only for a remote fetch")
        if args.command == "receive":
            envelope = json.load(sys.stdin)
            sources = {}
            for name, value in envelope["sources"].items():
                release = releases[name]
                sources[name] = parse_release_source(f"s3://{value['bucket']}/{value['prefix']}", release.slug, release.version)
            credentials = envelope["aws"]
            if (not isinstance(credentials, dict) or set(credentials) - (set(AWS_KEYS) - {"AWS_PROFILE"})
                    or any(not isinstance(v, str) or not v or any(ord(c) < 32 or ord(c) == 127 for c in v)
                           for v in credentials.values())
                    or credentials and not all(credentials.get(key) for key in CREDENTIAL_KEYS[:2])):
                raise ContractError("invalid scoped AWS settings")
            env = dict(os.environ)
            if credentials:
                for key in list(env):
                    if key.upper() in AWS_KEYS:
                        del env[key]
                env.update(credentials)
        else:
            sources = read_sources(args.env_file, releases)
        missing = [release.keys[0].upper() for name, release in releases.items() if name not in sources]
        statuses = {name: "configured" for name in sources}
        if sources and args.command != "check":
            if args.ssh:
                statuses = fetch_over_ssh(args, sources)
            else:
                statuses = fetch(args.data_root, args.run, releases, sources,
                                 env if args.command == "receive" else load_aws_environment(args.env_file))
        print(json.dumps({"datasets": statuses, "missing_endpoints": missing}), flush=True)
        return 2 if missing or any(status not in {"configured", "ready"} for status in statuses.values()) else 0
    except ContractError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, TypeError):
        print("Dataset setup failed; check .env, the instance and AWS CLI privately.", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    finally:
        os.umask(previous_umask)


if __name__ == "__main__":
    raise SystemExit(main())
