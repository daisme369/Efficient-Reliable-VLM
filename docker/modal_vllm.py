"""M1 model server on Modal: the backup to the AWS GPU host (docker/DEPLOY.md, "Model server").

Same vLLM image, merge pins and serving flags as docker/gpu-setup.sh. One-time setup, from the repo root:

    modal secret create thorax-hf HF_TOKEN=...       # gated MedGemma download; used by the merge only
    modal secret create thorax-vlm VLLM_API_KEY=...  # same value as /thorax/vlm/key
    M1_DIR=<folder with adapter/ and config.json> modal run docker/modal_vllm.py::merge
    modal deploy docker/modal_vllm.py               # prints the URL for /thorax/vlm/url

Stop it when not demoing: modal app stop thorax-vllm
"""

from __future__ import annotations

import json
import os
import subprocess

import modal

IMAGE = "vllm/vllm-openai:v0.33.0@sha256:d825baf9ce4b1b6bfc5ecc7b79880c7e6748c65a72d697ce3d47607aafa84c6e"
MERGED = "/models/medgemma-m1"

app = modal.App("thorax-vllm")
models = modal.Volume.from_name("thorax-models", create_if_missing=True)
base = modal.Image.from_registry(IMAGE).entrypoint([]).run_commands("ln -sf \"$(command -v python3)\" /usr/local/bin/python")  # the image ships only python3

merge_image = (base.pip_install("transformers==5.19.0", "peft==0.21.2", "accelerate==1.15.0", "huggingface-hub==2.2.0", "safetensors==0.8.0")
               .add_local_dir("src/cxr_research", "/code/src/cxr_research")
               .add_local_file("scripts/gpu/merge_m1_adapter.py", "/code/scripts/gpu/merge_m1_adapter.py"))
if os.environ.get("M1_DIR"):  # only the merge run uploads the adapter; the container re-imports this file without it
    merge_image = merge_image.add_local_dir(os.environ["M1_DIR"], "/m1")


@app.function(image=merge_image, cpu=4, memory=32768, timeout=3600, volumes={"/models": models},
              secrets=[modal.Secret.from_name("thorax-hf")])
def merge():
    """Merges M1 into MedGemma once (bfloat16, on CPU) and keeps only the merged copy on the volume."""
    if os.path.exists(f"{MERGED}/thorax_merge.json"):
        print("Already merged.")
        return
    subprocess.run(["python", "/code/scripts/gpu/merge_m1_adapter.py", "--config", "/m1/config.json", "--adapter", "/m1/adapter", "--out", MERGED],
                   check=True, env={**os.environ, "HF_HOME": "/tmp/hf", "PYTHONPATH": "/code/src"})
    models.commit()


# ponytail: scales to zero after 15 idle minutes; the first request after that waits 1–3 min for a cold start,
# longer than the app's 55 s AI deadline, so warm it up (GET /health) before a demo.
@app.function(image=base, gpu="L4", volumes={"/models": models}, secrets=[modal.Secret.from_name("thorax-vlm")],
              scaledown_window=15 * 60, timeout=24 * 3600)
@modal.concurrent(max_inputs=8)
@modal.web_server(8000, startup_timeout=15 * 60)
def serve():
    name = json.load(open(f"{MERGED}/thorax_merge.json"))["served_model_name"]
    # vLLM reads VLLM_API_KEY from the thorax-vlm secret, so every request needs the key.
    subprocess.Popen(["vllm", "serve", MERGED, "--served-model-name", name, "--dtype", "bfloat16", "--max-model-len", "4096",
                      "--limit-mm-per-prompt", '{"image": 1}', "--host", "0.0.0.0", "--port", "8000"])
