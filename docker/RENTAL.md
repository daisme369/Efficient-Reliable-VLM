# Prepare a rented GPU run

For new MedGemma LoRA runs, follow the [Vast runbook](../docs/VAST_GROUNDING_TRAINING.md) and [Q1 execution](../docs/Q1_EXECUTION.md). Reuse the same Q1 manifest for every run. Keep data, credentials, and checkpoints on private storage.

## Build the locked image before renting

```bash
docker build --platform linux/amd64 -f docker/Dockerfile.gpu \
  -t efficient-reliable-vlm:rental-verified .
docker image inspect efficient-reliable-vlm:rental-verified --format '{{.Id}}'
```

The image contains dependencies, not source code, data, credentials, or weights.
Record the actual image ID and deploy that exact image. Build success does not
establish GPU functionality. See `IO_SMOKE_STATUS.md` for earlier smoke evidence.
Do not substitute an older smoke image for the final Dockerfile without recording
that difference.

## Vast.ai account and model preparation

Install the provider CLI in its own local environment using pip. It is not a
training dependency:

```powershell
.\.venv\Scripts\python.exe -m venv .test-tmp/vastai-cli
.test-tmp/vastai-cli/Scripts/python.exe -m pip install -r requirements/vastai-cli.txt
.test-tmp/vastai-cli/Scripts/vastai.exe --version
.test-tmp/vastai-cli/Scripts/python.exe scripts/gpu/rental_access.py --env-file .env credentials
.test-tmp/vastai-cli/Scripts/python.exe scripts/gpu/rental_access.py --env-file .env vast-instances --instance-id 123456
.test-tmp/vastai-cli/Scripts/python.exe scripts/gpu/rental_access.py --env-file .env vast-status --gpu rtx-pro-6000-blackwell --storage-gib 800 --min-ram-gb 64 --max-hourly 2
```

The helper accepts `vastai_api_key` or `VAST_API_KEY`, and
`hf_full_access_token` or `HF_TOKEN`, from the local file. It never sources that
file as shell code, prints credentials, or puts keys in command arguments.
Inspect a rented instance by ID or search on-demand offers. Confirm the offer
before creating a paid instance. The search uses one H100/H200 (`sm90`) or RTX
PRO 6000 Blackwell (`sm120` plus model identity), amd64, driver 580+, and CUDA 13
support. The real training preflight verifies those requirements. Datacenter,
provider verification, and minimum reliability are opt-in search filters.

The helper searches Hopper and RTX PRO 6000 Blackwell separately, restricting
Blackwell model names before the provider's result limit, then merges offers by
price. It accepts the full Blackwell family name and official edition suffixes;
ambiguous provider abbreviations are excluded until their identity is verified.

After accepting MedGemma terms, cache the pinned revision using the [Q1 commands](../docs/Q1_EXECUTION.md#data-on-the-host).

The project owner confirmed the team's access to the datasets configured in
`.env` on 2026-11-30. PhysioNet grants access to people and releases. Select a
Vast instance using the project GPU requirements, SSH access and storage suitable
for the dataset terms. Keep credentials and restricted files accessible only to
authorized users. Vast documents that operators can technically access their
machines' files, so account for operator access when choosing where to stage
restricted data. [PhysioNet access rules](https://physionet.org/about/faqs/) · [Vast security guidance](https://github.com/vast-ai/docs/blob/main/guides/instances/manage-instances.mdx#security)

Allocate room for the full JPEG release (about 612 GB), Q1 reports and QBA, the shared manifest, model cache and checkpoint storage.

Vast runs the image directly; do not try to run Docker inside the rental.
Publish the verified dependency image only after registry authorization, and
record its registry digest as well as its image ID. Validate the selected launch
mode before data transfer: Vast SSH mode injects its own startup code, while the
base image runs as `researcher`. Generate a separate SSH transport recipe from
the canonical Dockerfile; it appends pinned OpenSSH, rsync and curl packages and
uses root for provider startup. Its package versions and source recipe hash are
recorded next to the generated file. The build context allowlist stays unchanged.

```powershell
.\.venv\Scripts\python.exe scripts/gpu/prepare_vast_image.py `
  --output E:/Project/Efficient-Reliable-VLM/data/rental/next-run/vast-image/Dockerfile.vast
docker build --platform linux/amd64 `
  -f E:/Project/Efficient-Reliable-VLM/data/rental/next-run/vast-image/Dockerfile.vast `
  -t efficient-reliable-vlm:vast-verified .
```

The recipe removes build-generated SSH host keys. Host keys and the account's
public SSH key belong to instance startup. Use the provider's SSH launch mode;
the image's default command simply waits. Run research commands as `researcher`
with access-controlled private mounts and explicit environment variables.
Local SSH validation does not prove the provider's injected startup works.
See [Vast's execution environment](https://github.com/vast-ai/docs/blob/main/guides/instances/docker-environment.mdx).
Keep private data, model cache and run artifacts outside the source checkout.
Stopped instances can still incur storage charges; back up outputs before destruction.

## Stage storage before starting GPU billing

Restore the exact Git checkout and overlay any audited development source bundle.
Keep its base commit, dirty state, and file hashes. A clone alone omits uncommitted
preprocessing changes, while a source ZIP alone does not restore Git provenance.
Exclude credentials and restricted material from source staging.

The default remote configuration uses:

```text
/workspace/repo/                 source checkout, read-only
/private/project/data/           selected images and prepared manifests, read-only
/private/project/configs/        resolved run configuration and reviewed protocol
/private/project/cache/hf/       private persistent Hugging Face cache, writable
/private/project/runs/           private persistent run outputs, writable
```

The data root is mounted separately from the source checkout. Preserve manifest
relative paths. Use the exact selected model revision in the private cache after
the account holder accepts its terms. Neither script downloads weights or sends
restricted content to a remote service. Review the target storage and access
terms before transferring any restricted data.

Ensure UID 10001 can write cache and runs, and that Git can read the staged
checkout with its actual ownership. Keep secrets in the provider's runtime secret
mechanism. Verify volume retention separately from container lifetime.

Use one visible H100, H200 or RTX PRO 6000 Blackwell for training, the locked Linux amd64 image, NVIDIA
Container Toolkit, and host driver release 580 or newer.

## Check the container, then start the pilot

Record the immutable container image ID and run the GPU preflight. The
[Q1 commands](../docs/Q1_EXECUTION.md) verify the shared manifest before the
pilot and train commands. Resume Q1 using its own checkpoint and original
settings. Copy the adapter and aggregate receipts to durable private storage
and verify reload before releasing compute.
