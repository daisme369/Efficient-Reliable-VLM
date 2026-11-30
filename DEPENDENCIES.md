# Dependency contract

`requirements.txt` contains the pinned direct dependencies for the first chest X-ray VQA baseline. The pins were resolved on Windows x86-64 with Python 3.14.2 on 9 October 2026. That environment is for local CPU development and CI checks; it is not the research GPU runtime.

GPU workloads run in the Linux `amd64` image defined by `docker/Dockerfile.gpu`. Its Python and uv base images are pinned by digest. `requirements/gpu-cu130.txt` locks the official CUDA 13.0 builds of PyTorch 2.14.1 and TorchVision 0.29.1; `requirements/gpu-runtime.txt` locks bitsandbytes 0.50.2 and NVIDIA DALI CUDA 13 2.3.0. The earlier dependency resolution covered the environment before DALI was added. Rebuild and validate the extended environment on Linux before a GPU run.

The CUDA 13.0 profile is shared across the approved hardware, while runtime validation enforces the allowed workload roles:

- Train on H100 or H200 (`sm90`), or RTX PRO 6000 Blackwell (`sm120`). Blackwell training checks the model name as well as capability; RTX 5090 is not a training profile.
- Run testing, inference, and deployment research on RTX 4090 (`sm89`), RTX 5090 (`sm120`), or RTX PRO 6000 Blackwell (`sm120`).
- Require an NVIDIA release 580 or newer host driver and NVIDIA Container Toolkit.
- Run `scripts/ci/check_gpu_environment.py` before every rented-GPU workload and record its output in the experiment manifest.

## Included packages

`pyproject.toml` packages `src/cxr_research` and reads its runtime dependencies from this repository's existing `requirements.txt`; it does not introduce a second runtime lock. The build backend is setuptools 84.0.0, the version already installed in the local development environment. Setuptools uses the MIT license. It is build tooling only; GPU pins, container images, wheel indexes and the runtime dependency list are unchanged. A source-path invocation using `PYTHONPATH=src` does not require an installation.

The dependency groups have bounded roles:

- PyTorch and TorchVision provide tensor, training, and image transforms.
- Transformers, Accelerate, PEFT, Datasets, Evaluate, and Hugging Face Hub provide MedGemma-compatible loading, data processing, and parameter-efficient fine-tuning. The MedGemma 1.5 model card requires Transformers 4.50.0 or newer.
- NumPy, pandas, SciPy, scikit-learn, Pillow, pydicom, PyYAML, and tqdm provide numerical processing, metadata handling, chest X-ray input handling, configuration, and progress reporting.
- BERTScore, ROUGE Score, SacreBLEU, and Matplotlib support the locked open-ended VQA metrics and result plots.
- safetensors, SentencePiece, and protobuf support model serialization and tokenizer or processor loading.
- bitsandbytes is confined to the Linux CUDA 13.0 profile for QLoRA and quantized inference. It is not installed in the Windows CPU environment.
- `nvidia-dali-cuda130==2.3.0` supplies mixed JPEG decoding and CPU fallback for PNG. Its published wheel targets Linux x86-64 and Python 3.10–3.14; the project declares Apache-2.0 licensing. This dependency was added for the requested I/O work, not installed or executed on Windows. See [NVIDIA's package metadata](https://pypi.org/project/nvidia-dali-cuda130/2.3.0/). CUDA/platform compatibility must still pass a real container build and smoke test.
- The Dockerfile adds Debian `git=1:2.39.5-0+deb12u3` for source checkout and run provenance. The prior image omitted Git and failed the Linux CLI training smoke test. Git is standalone GPL-2.0 tooling, not a Python runtime dependency. The version is listed by [Debian Bookworm](https://packages.debian.org/bookworm/git); installation requires the Debian repositories to be reachable. The base image and CUDA locks are unchanged.
- The local indexed reader writes and reads standard WebDataset tar shards using Python's `tarfile` and a checksum-bound sidecar index. It does not require the `webdataset` Python package and does not implement its remote streaming pipeline. This is an explicit local-storage choice for finite epochs, length grouping and Trainer resume.
- `requirements/api.txt` pins the Thorax AI backend in `src/thorax_api`: FastAPI 0.135.3 (MIT), Starlette 1.0.0 (BSD-3-Clause), Uvicorn 0.44.0 (BSD-3-Clause), and HTTPX 0.28.1 (BSD-3-Clause) for the FastAPI test client. These are the versions already installed in the local Windows CPU environment on 12 November 2026; nothing new was installed. FastAPI, SQLite and a single Uvicorn worker follow `SYSTEM_DESIGN_PLAN.md`. Password hashing uses the standard-library `hashlib.scrypt` (N=2^17, r=8, p=1, the OWASP minimum), so no Argon2 package is added; the plan's Argon2id proposal remains open. CI installs this file so `tests/api` runs; locally the tests skip when FastAPI is absent. Pillow 12.3.0 (MIT-CMU), already pinned in `requirements.txt`, is added for upload validation: it decodes uploaded PNG/JPEG images fully and re-encodes them as PNG to drop metadata. Their transitive dependencies are pinned in the same file to the versions installed alongside them (Pydantic 2.13.4 and pydantic-core 2.46.4, AnyIO 4.13.0, Click 8.3.1, h11 0.16.0, HTTP Core 1.0.9, idna 3.18, certifi 2026.5.20, typing-extensions 4.15.0, typing-inspection 0.4.2, annotated-types 0.7.0, annotated-doc 0.0.4, and colorama 0.4.6 on Windows only); all are MIT, BSD-3-Clause, PSF-2.0 or MPL-2.0 (certifi) licensed.
- `requirements/api.txt` adds `psycopg[binary]==3.3.8` (with `psycopg-binary==3.3.8`, and `tzdata==2025.3` on Windows only) so the backend can use PostgreSQL on AWS RDS when `THORAX_DATABASE_URL` is set; SQLite stays the default. Approved by the user on 23 November 2026 and pinned to the version `apps/api/pyproject.toml` already uses. psycopg is LGPL-3.0-only and is used unmodified as a library; the binary wheel bundles libpq (PostgreSQL License) and OpenSSL (Apache-2.0). tzdata is Apache-2.0. Tests run on PostgreSQL 18.3, the RDS default in ap-southeast-2, with `THORAX_TEST_DATABASE_URL` (`tests/api/dbtarget.py`).
- `src/thorax-web` adds the dev dependency `@playwright/test@1.64.1` (Apache-2.0, released 14 October 2026) for end-to-end browser tests (`pnpm e2e`). It downloads Chromium (about 120 MiB) into the user cache with `pnpm exec playwright install chromium`; CI installs it with system dependencies. It is not part of the production build.
- `requirements/vastai-cli.txt` pins `vastai==1.8.3` for the user-selected rental provider. It is MIT-licensed local CLI/SDK tooling, installed with pip into a separate environment; it does not alter research or CUDA dependencies. `scripts/gpu/rental_access.py` uses only account inspection and offer search endpoints. See the [official package metadata](https://pypi.org/project/vastai/1.8.3/).
- The optional Vast SSH transport recipe generated by `scripts/gpu/prepare_vast_image.py` appends Debian Bookworm `openssh-server=1:9.2p1-2+deb12u10`, `rsync=3.2.7-1+deb12u6` and `curl=7.88.1-10+deb12u15`. These versions were checked against the Debian repositories on 23 October 2026. They provide SSH startup and file transfer; they do not replace scientific packages. OpenSSH uses BSD-style licensing, rsync GPL-3.0-or-later, and curl the curl license; Debian dependency licenses also apply. Generated SSH host keys are removed before the layer is committed.

The direct projects use Apache-2.0, BSD-family, MIT-family, PSF-compatible, or MPL-2.0 licensing. Binary wheels can include components under additional licenses and exceptions. Review the installed package metadata before redistributing a bundled environment. This dependency choice does not grant permission to redistribute MedGemma, MIMIC-CXR, another dataset, model weights, or adapters. Review those licenses separately.

## Deferred packages

The model server uses the official image `vllm/vllm-openai:v0.33.0` (Apache-2.0, released 2 November 2026), pinned by digest `sha256:d825baf9ce4b1b6bfc5ecc7b79880c7e6748c65a72d697ce3d47607aafa84c6e` and run only on the GPU host (`docker/gpu-setup.sh`, `docker/DEPLOY.md` "Model server"). Approved by the user on 25 November 2026, replacing v0.11.0 (approved 23 November): v0.20 and later run on transformers 5, the major version M1 was trained with, so the merged model loads without a 4.x downgrade. It is not installed in any Python requirements file. It serves Gemma 3 image-text models and returns per-token log-probabilities, which the calibrated abstention needs. The one-time merge runs inside that image with the training pins from `requirements/medgemma-cu128.txt` (transformers 5.19.0, peft 0.21.2, accelerate 1.15.0, huggingface-hub 2.2.0, safetensors 0.8.0).

The backup model server runs the same image on Modal (`docker/modal_vllm.py`) because the AWS GPU quota was refused. Its client `modal==1.6.4` (Apache-2.0, released 12 November 2026) was approved by the user on 30 November 2026. It is installed only in a separate operator environment (`python -m venv ~/.venvs/thorax-modal` then `pip install modal==1.6.4`), never in the project requirements or the app containers.

Do not add `flash-attn`, `xformers`, DeepSpeed, vLLM, or another CUDA-specific package to the base requirements. Add one only after the backbone and measured bottleneck justify it, then lock it in a platform-specific profile. Do not move bitsandbytes into the cross-platform base requirements.

## Install and verify

GitHub CI installs only the existing NumPy, Pillow, pydicom, Hugging Face Hub and
PyYAML packages for synthetic data/config tests, with this same root requirement
file used as pip constraints. This adds no new runtime project or CUDA pin and
does not install model weights or the tensor-training stack into public CI.

Install into the repository virtual environment:

```powershell
$env:UV_CACHE_DIR = Join-Path (Resolve-Path '.').Path '.uv-cache'
uv pip install --python .\.venv\Scripts\python.exe --requirements requirements.txt
```

Verify dependency consistency and imports:

```powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe scripts\ci\check_environment.py
```

Create a separate lock for the selected CUDA platform before a GPU experiment. Record the Python, CUDA, driver, PyTorch, Transformers, PEFT, and GPU versions in every experiment manifest.

## Linux Docker GPU environment

Build and validate the locked GPU image as documented in `docker/README.md`. The two GPU manifests install:

```text
torch==2.14.1+cu130
torchvision==0.29.1+cu130
bitsandbytes==0.50.2
nvidia-dali-cuda130==2.3.0
```

The Dockerfile intentionally resolves PyPI packages and PyTorch CUDA wheels in separate uv operations. This avoids mixing indexes under an unsafe best-match policy while still replacing the cross-platform PyTorch pin with the explicit `+cu130` build.

## App deployment images

`docker/compose.yaml` (see `docker/DEPLOY.md`) uses three images, all pinned by digest:

| Image | Pin | Use |
| --- | --- | --- |
| `python:3.12.12-slim-bookworm` | Same Linux/amd64 digest as `docker/Dockerfile.gpu` | `docker/Dockerfile.api`; installs `requirements/api.txt` |
| `node:22.20.0-bookworm-slim` | `sha256:b21fe589dfbe5cc39365d0544b9be3f1f33f55f3c86c87a76ff65a02f8f5848e` | `docker/Dockerfile.web`; matches the local Node 22.20.0 |
| `caddy:2.11.9-alpine` | `sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0` | HTTPS reverse proxy with automatic certificates (Apache-2.0) |

The web image installs `pnpm@10.34.9`, the version recorded in `src/thorax-web/node_modules/.modules.yaml`, and runs `pnpm install --frozen-lockfile` against the committed `pnpm-lock.yaml`. All three images were pulled and the stack was built and smoke-tested locally on 18 November 2026.

## GPU environment validation

The final Dockerfile built successfully on 23 October 2026, including the pinned Git package. Its dependency consistency check, local RTX 3060 smoke preflight and two synthetic DALI integration tests passed. The build uses a BuildKit uv cache with copy linking so completed public package downloads survive a failed build; the runtime package pins and context allowlist remain unchanged. These local checks do not establish compatibility on approved research hardware; the first rented instance must pass the real GPU preflight before training or inference. The private rental readiness record contains the actual image identifier and validation evidence.
