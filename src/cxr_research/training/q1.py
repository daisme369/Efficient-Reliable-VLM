"""Run fresh Q1 BF16 LoRA and paired MedGemma generation from locked manifests."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import csv
import heapq
from itertools import batched
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import sys
from time import perf_counter
from types import SimpleNamespace

import torch
from torch.nn import functional as F

from cxr_research.experiments.checkpoints import artifact_inventory, verify_artifacts
from cxr_research.experiments.environment import environment, gpu_preflight
from cxr_research.models.medgemma import load_model
from cxr_research.preprocessing import q1 as preprocessing
from cxr_research.preprocessing.medgemma import answer_labels
from cxr_research.preprocessing.q1 import InputTooLong, PROMPTS, Q1Collator, Q1Dataset
from cxr_research.utils.errors import ContractError
from cxr_research.utils.hashing import file_hash
from cxr_research.utils.io import write_json


MODEL_ID = "google/medgemma-1.5-4b-it"
DEFAULTS = {
    "revision": "91850547d9f0b2fdd21aa7c5f4f3d1a8a52c243b",
    "seed": 42,
    "attention": "sdpa",
    "max_length": 8192,
    "max_new_tokens": {"findings": 512, "vqa": 1024, "grounding": 512},
    "lora_rank": 16,
    "lora_alpha": 32,
    "lora_dropout": 0.05,
    "epochs": 1,
    "batch_size": 1,
    "accumulation_steps": 8,
    "eval_batch_size": 1,
    "learning_rate": 0.0002,
    "weight_decay": 0.0,
    "warmup_ratio": 0.03,
    "gradient_checkpointing": True,
    "workers": 2,
    "prefetch_factor": 2,
    "logging_steps": 20,
    "checkpoint_steps": 10000,
}
SPLITS = ("train", "validation", "test")
REPOSITORY = Path(__file__).resolve().parents[3]
MANIFEST_LOCK = REPOSITORY / "configs/q1-manifest.json"


def configuration(path: Path) -> dict:
    overrides = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(overrides, dict) or overrides.keys() - DEFAULTS.keys():
        raise ContractError("Q1 config contains unknown keys")
    settings = {**DEFAULTS, **overrides}
    if not re.fullmatch(r"[0-9a-f]{40}", settings["revision"]):
        raise ContractError("Q1 requires a full immutable MedGemma revision")
    integers = ["max_length", "lora_rank", "lora_alpha", "epochs", "batch_size", "accumulation_steps",
                "eval_batch_size", "prefetch_factor", "logging_steps", "checkpoint_steps"]
    if any(type(settings[key]) is not int or settings[key] < 1 for key in integers):
        raise ContractError("Q1 config contains an invalid positive integer")
    if any(type(settings[key]) is not int or settings[key] < 0 for key in ("seed", "workers")):
        raise ContractError("Q1 seed and workers must be nonnegative integers")
    sizes = settings["max_new_tokens"]
    if not isinstance(sizes, dict) or sizes.keys() != PROMPTS.keys() or any(
            type(size) is not int or size < 1 for size in sizes.values()):
        raise ContractError("Q1 config must specify a positive generation limit for each task")
    if (settings["attention"] != "sdpa" or type(settings["gradient_checkpointing"]) is not bool
            or not 0 <= settings["lora_dropout"] < 1 or not 0 <= settings["warmup_ratio"] < 1
            or not 0 < settings["learning_rate"] or not 0 <= settings["weight_decay"]):
        raise ContractError("Q1 config contains an unsupported training setting")
    return settings


def inference_settings(config: dict) -> dict:
    return {
        "model_id": MODEL_ID,
        "processor_revision": config["revision"],
        "precision": "bf16",
        "attention": config["attention"],
        "seed": config["seed"],
        "batch_size": 1,
        "max_input_tokens": config["max_length"],
        "max_new_tokens": config["max_new_tokens"],
        "do_sample": False,
        "num_beams": 1,
        "do_pan_and_scan": False,
        "padding_side": "left",
        "prompts": PROMPTS,
        "runner_sha256": file_hash(Path(__file__)),
        "preprocessing_sha256": file_hash(Path(preprocessing.__file__)),
    }


def manifest_hashes(directory: Path, splits: tuple[str, ...]) -> dict:
    summary = json.loads((directory / "manifest_summary.json").read_text(encoding="utf-8"))
    expected = summary["manifest_sha256"]
    actual = {split: file_hash(directory / f"{split}.jsonl") for split in splits}
    if any(expected.get(split) != digest for split, digest in actual.items()):
        raise ContractError("Q1 manifest changed after the mapping and split review")
    return actual


def offline_cache(cache: Path) -> None:
    os.environ["HF_HUB_CACHE"] = str(cache.resolve())
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"


def runtime(config: dict, cache: Path, operation: str):
    offline_cache(cache)
    runtime_config = SimpleNamespace(
        device="cuda", runtime_profile="cu130", protocol=None,
        data=SimpleNamespace(synthetic=False),
        train=SimpleNamespace(precision="bf16", gradient_checkpointing=config["gradient_checkpointing"]),
        medgemma=SimpleNamespace(model_id=MODEL_ID, revision=config["revision"],
                                 attention=config["attention"], local_files_only=True, quantization="none",
                                 lora_rank=config["lora_rank"], lora_alpha=config["lora_alpha"],
                                 lora_dropout=config["lora_dropout"]),
    )
    gpu = gpu_preflight(runtime_config, operation, REPOSITORY)
    if not torch.cuda.is_bf16_supported(including_emulation=False):
        raise ContractError("Q1 requires native GPU BF16 support")
    if torch.distributed.is_initialized() or int(os.environ.get("WORLD_SIZE", 1)) != 1:
        raise ContractError("Q1 uses one process and GPU for reproducible optimizer updates")
    from transformers import set_seed

    set_seed(config["seed"])
    return runtime_config, {**environment(), "gpu": gpu}


def supervised_loss(model, inputs, num_items_in_batch=None, *, return_outputs=False):
    targets = inputs["labels"][..., 1:]
    active_positions = targets.ne(-100).any(dim=0).nonzero().flatten()
    # Pinned Gemma3 supports selecting decoder positions before projecting to vocabulary logits.
    outputs = model(**{key: value for key, value in inputs.items() if key != "labels"},
                    logits_to_keep=active_positions)
    targets = targets.index_select(1, active_positions)
    denominator = targets.ne(-100).sum() if num_items_in_batch is None else num_items_in_batch
    loss = F.cross_entropy(outputs.logits.flatten(0, 1).float(), targets.flatten(),
                           ignore_index=-100, reduction="sum") / denominator
    return (loss, outputs) if return_outputs else loss


def reviewed_manifest(args) -> dict:
    lock = json.loads(MANIFEST_LOCK.read_text(encoding="utf-8"))
    summary = json.loads((args.manifest_dir / "manifest_summary.json").read_text(encoding="utf-8"))
    fields = ("schema", "decision_id", "decision_sha256", "review_sha256", "manifest_sha256")
    if any(summary.get(key) != lock[key] for key in fields):
        raise ContractError(f"LoRA requires the locked Q1 snapshot {lock['snapshot']}")
    audit = json.loads(args.split_audit.read_text(encoding="utf-8"))
    if (audit.get("reviewed") is not True or audit.get("deterministic_rebuild") is not True
            or audit.get("manifest_sha256") != lock["manifest_sha256"]
            or audit.get("subject_assignments_sha256") != lock["subject_assignments_sha256"]):
        raise ContractError("Q1 requires the reviewed split audit matching all three manifests")
    return manifest_hashes(args.manifest_dir, SPLITS)


def run_identity(settings, hashes, args) -> dict:
    return {"model_id": MODEL_ID, "model_revision": settings["revision"],
            "processor_revision": settings["revision"], "manifest_sha256": hashes,
            "split_audit_sha256": file_hash(args.split_audit), "training_settings": settings,
            "manifest_lock_sha256": file_hash(MANIFEST_LOCK),
            "code_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPOSITORY,
                                                      text=True).strip(),
            "runner_sha256": file_hash(Path(__file__)),
            "preprocessing_sha256": file_hash(Path(preprocessing.__file__))}


def export_adapter(model, processor, directory: Path, identity: dict) -> None:
    temporary = directory.with_name(directory.name + ".partial")
    temporary.mkdir(mode=0o700)
    model.save_pretrained(temporary, safe_serialization=True, save_embedding_layers=False)
    processor.save_pretrained(temporary)
    write_json(temporary / "identity.json", identity)
    write_json(temporary / "artifact_hashes.json", artifact_inventory(temporary))
    verify_artifacts(temporary)
    temporary.rename(directory)


def train(args, settings: dict) -> None:
    hashes = reviewed_manifest(args)
    training = Q1Dataset(args.manifest_dir / "train.jsonl", "train")
    validation = Q1Dataset(args.manifest_dir / "validation.jsonl", "validation")
    config, env = runtime(settings, args.cache_dir, "train")
    from transformers import Trainer, TrainingArguments

    class Q1Trainer(Trainer):
        def __init__(self, *arguments, **kwargs):
            super().__init__(*arguments, **kwargs)
            self.model_accepts_loss_kwargs = True

        def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None):
            return supervised_loss(model, inputs, num_items_in_batch, return_outputs=return_outputs)

    identity = run_identity(settings, hashes, args)
    directory = args.output
    if args.resume:
        previous = json.loads((directory / "run_inputs.json").read_text(encoding="utf-8"))
        if previous["identity"] != identity or not args.resume.resolve().parent == directory.resolve():
            raise ContractError("Q1 resume requires an existing checkpoint for the identical run")
    else:
        directory.mkdir(mode=0o700)
        command = ["python", "-m", "cxr_research.training.q1", *sys.argv[1:]]
        write_json(directory / "run_inputs.json", {"identity": identity, "environment": env, "command": command,
                   "sampling": "natural unweighted row shuffle, gradient loss weighted by target tokens",
                   "validation_selection": "minimum mean validation answer-token loss per evaluation batch"})
    model, processor = load_model(config, training=True)
    period = settings["checkpoint_steps"]
    batch, accum = settings["batch_size"], settings["accumulation_steps"]
    workers, epochs = settings["workers"], settings["epochs"]
    updates = math.ceil(math.ceil(len(training) / batch) / accum) * epochs
    period = min(updates, period)
    train_args = TrainingArguments(
        output_dir=str(directory), num_train_epochs=epochs,
        per_device_train_batch_size=batch, per_device_eval_batch_size=settings["eval_batch_size"],
        gradient_accumulation_steps=accum, learning_rate=settings["learning_rate"],
        weight_decay=settings["weight_decay"], warmup_steps=math.ceil(updates * settings["warmup_ratio"]),
        bf16=True, optim="adamw_torch", eval_strategy="steps", save_strategy="steps",
        eval_steps=period, save_steps=period, logging_steps=settings["logging_steps"],
        logging_first_step=True, logging_nan_inf_filter=False,
        load_best_model_at_end=True, metric_for_best_model="eval_loss", greater_is_better=False,
        save_total_limit=2, report_to=[], push_to_hub=False, disable_tqdm=True,
        remove_unused_columns=False, dataloader_num_workers=workers, dataloader_pin_memory=True,
        dataloader_prefetch_factor=settings["prefetch_factor"] if workers else None,
        dataloader_multiprocessing_context="spawn" if workers else None,
        prediction_loss_only=True, label_names=["labels"], seed=settings["seed"], data_seed=settings["seed"],
    )
    trainer = Q1Trainer(model=model, args=train_args, processing_class=processor,
                        train_dataset=training, eval_dataset=validation,
                        data_collator=Q1Collator(processor, args.data_root, settings["max_length"]))
    trainer.train(resume_from_checkpoint=str(args.resume) if args.resume else None)
    if trainer.state.best_model_checkpoint is None or not math.isfinite(trainer.state.best_metric):
        raise ContractError("Q1 training produced no finite validation-selected checkpoint")
    if any(not math.isfinite(log[key]) for log in trainer.state.log_history
           for key in ("loss", "eval_loss", "grad_norm") if key in log):
        raise ContractError("Q1 training recorded nonfinite metrics")
    write_json(directory / "training_curves.json", trainer.state.log_history)
    selected = {"checkpoint": Path(trainer.state.best_model_checkpoint).name,
                "validation_loss": trainer.state.best_metric, "optimizer_updates": trainer.state.global_step,
                "trainable_parameters": sum(param.numel() for param in model.parameters() if param.requires_grad),
                "trainable_modules": [name for name, p in model.named_parameters() if p.requires_grad]}
    export_adapter(model, processor, directory / "adapter", {**identity, "selection": selected})
    write_json(directory / "training_summary.json", {**selected, "adapter": "adapter",
               "adapter_weights_sha256": file_hash(directory / "adapter" / "adapter_model.safetensors")})


def load_inference(args, settings, hashes, *, allow_probe=False):
    config, env = runtime(settings, args.cache_dir, "evaluate")
    adapter_hash = None
    if args.adapter:
        verify_artifacts(args.adapter)
        identity = json.loads((args.adapter / "identity.json").read_text(encoding="utf-8"))
        expected = {"model_id": MODEL_ID, "model_revision": settings["revision"],
                    "processor_revision": settings["revision"]}
        if any(identity.get(key) != value for key, value in expected.items()) or any(
                identity["manifest_sha256"].get(split) != digest for split, digest in hashes.items()):
            raise ContractError("Q1 adapter identity differs from the base revision or selected manifest")
        if "selection" not in identity and not (allow_probe and identity.get("probe") is True):
            raise ContractError("Q1 inference requires a validation-selected production adapter")
        adapter_hash = file_hash(args.adapter / "adapter_model.safetensors")
    model, processor = load_model(config, training=False)
    if args.adapter:
        from peft import PeftModel

        model = PeftModel.from_pretrained(model, args.adapter, is_trainable=False)
    model.eval()
    return model, processor, env, adapter_hash


@torch.inference_mode()
def generate(model, processor, collator, row, limits) -> dict:
    prediction = {key: row[key] for key in ("sample_id", "task")}
    prediction["images"] = [{key: ref[key] for key in ("dicom_id", "width", "height")} for ref in row["images"]]
    try:
        batch = collator.prompt_batch([row]).to(model.device)
    except InputTooLong:
        return {**prediction, "output": "", "error": "input_too_long"}
    limit = limits[row["task"]]
    generated = model.generate(**batch, do_sample=False, num_beams=1, max_new_tokens=limit, use_cache=True)
    tokens = generated[0, batch["input_ids"].shape[-1]:]
    output = processor.decode(tokens, skip_special_tokens=True, clean_up_tokenization_spaces=False)
    ends = model.generation_config.eos_token_id
    ends = [ends] if isinstance(ends, int) else (ends or [])
    prediction["output"] = output
    if not output.strip():
        prediction["error"] = "empty_output"
    elif len(tokens) == limit and int(tokens[-1]) not in ends:
        prediction["error"] = "generation_limit"
    return prediction


def check_lock(args, settings, digest):
    if args.split != "test" and not args.lock:
        return None
    if not args.lock:
        raise ContractError("Q1 test generation requires the comparison lock")
    lock = json.loads(args.lock.read_text(encoding="utf-8"))
    if (lock.get("test_manifest_sha256") != digest or lock.get("model_revision") != settings["revision"]
            or lock.get("inference") != inference_settings(settings)
            or not re.fullmatch(r"[0-9a-f]{64}", lock.get("scorer_config_sha256", ""))):
        raise ContractError("Q1 comparison lock differs from the manifest, model, or inference settings")
    return file_hash(args.lock)


def infer(args, settings: dict) -> None:
    if (args.variant == "adapter") != bool(args.adapter):
        raise ContractError("Q1 inference needs an adapter path only for the adapter variant")
    if args.variant == "base" and args.split != "test":
        raise ContractError("the paired Q1 base run uses the locked test split")
    hashes = manifest_hashes(args.manifest_dir, (args.split,))
    lock_sha = check_lock(args, settings, hashes[args.split])
    dataset = Q1Dataset(args.manifest_dir / f"{args.split}.jsonl", args.split)
    model, processor, env, adapter_hash = load_inference(args, settings, hashes)
    if args.split == "test" and args.variant == "adapter":
        expected = json.loads(args.lock.read_text(encoding="utf-8"))["adapter_weights_sha256"]
        if adapter_hash != expected:
            raise ContractError("Q1 test adapter differs from the validation-verified adapter")
    collator = Q1Collator(processor, args.data_root, settings["max_length"])
    directory = args.output
    record = {"model_revision": settings["revision"], "processor_revision": settings["revision"],
              "inference": inference_settings(settings), "comparison_lock_sha256": lock_sha,
              "split": args.split, "variant": args.variant, "manifest_sha256": hashes[args.split],
              "adapter_weights_sha256": adapter_hash}
    completed = {task: [] for task in PROMPTS}
    if args.resume:
        if (directory / "metadata.json").exists() or json.loads((directory / "inference_plan.json")
                .read_text(encoding="utf-8")) != record:
            raise ContractError("Q1 prediction resume requires the identical incomplete inference plan")
        for task in PROMPTS:
            path = directory / f"{task}.jsonl"
            if path.exists():
                with path.open(encoding="utf-8") as stream:
                    completed[task] = [json.loads(line)["sample_id"] for line in stream]
    else:
        directory.mkdir(mode=0o700)
        write_json(directory / "inference_plan.json", record)
    counts = dict.fromkeys(PROMPTS, 0)
    with ExitStack() as stack:
        files = {task: stack.enter_context((directory / f"{task}.jsonl").open("a", encoding="utf-8", newline="\n"))
                 for task in PROMPTS}
        for row in dataset:
            task = row["task"]
            index = counts[task]
            if index < len(completed[task]):
                if completed[task][index] != row["sample_id"]:
                    raise ContractError("Q1 resumed predictions are out of manifest order")
            else:
                prediction = generate(model, processor, collator, row, settings["max_new_tokens"])
                files[task].write(json.dumps(prediction, ensure_ascii=False, allow_nan=False) + "\n")
                files[task].flush()
            counts[task] += 1
        for task, stream in files.items():
            if len(completed[task]) > counts[task]:
                raise ContractError("Q1 resumed predictions exceed the manifest")
            os.fsync(stream.fileno())
    files = {task: {"filename": f"{task}.jsonl", "rows": counts[task],
                    "sha256": file_hash(directory / f"{task}.jsonl")} for task in PROMPTS}
    write_json(directory / "metadata.json", {**record, "environment": env, "tasks": files})


def select_sample(args, settings) -> None:
    digest = manifest_hashes(args.manifest_dir, ("train",))["train"]
    dataset = Q1Dataset(args.manifest_dir / "train.jsonl", "train")
    if not len(PROMPTS) <= args.count <= len(dataset):
        raise ContractError("Q1 probe sample size is outside the available train rows")
    if args.long:
        queues = {task: [] for task in PROMPTS}
        for index, row in enumerate(dataset):
            entry = (len(row["images"]), len(preprocessing.target_text(row)), index)
            queue = queues[row["task"]]
            if len(queue) < args.count:
                heapq.heappush(queue, entry)
            elif entry > queue[0]:
                heapq.heapreplace(queue, entry)
        ordered = [list(reversed(sorted(queue))) for queue in queues.values()]
        picks = [item[2] for group in zip(*ordered) for item in group][:args.count]
        if len(picks) < args.count:
            raise ContractError("Q1 long sample requires every task to have sufficient train rows")
    else:
        generator = random.Random(settings["seed"])
        picks = generator.sample(range(len(dataset)), args.count)
        if {dataset[index]["task"] for index in picks} != set(PROMPTS):
            raise ContractError("the sampled rows omit a Q1 task; use a larger fixed train sample")
    selection = {"manifest_sha256": digest, "indices": picks,
                 "policy": "most views then largest targets per task" if args.long else "seeded natural row sample"}
    dataset.close()
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(selection, stream, indent=2, allow_nan=False)


def probe(args, settings: dict) -> None:
    hashes = reviewed_manifest(args)
    train_set = Q1Dataset(args.manifest_dir / "train.jsonl", "train")
    selection = json.loads(args.sample.read_text(encoding="utf-8"))
    indices = selection["indices"]
    batch, accumulation = settings["batch_size"], settings["accumulation_steps"]
    effective = batch * accumulation
    if (selection["manifest_sha256"] != hashes["train"] or len(indices) != len(set(indices))
            or any(type(i) is not int or not 0 <= i < len(train_set) for i in indices)
            or len(indices) % effective or not 0 < args.warmup_updates < len(indices) // effective):
        raise ContractError("Q1 probe requires a fixed disjoint train sample with full optimizer batches and warm-up")
    config, env = runtime(settings, args.cache_dir, "train")
    identity = run_identity(settings, hashes, args)
    args.output.mkdir(mode=0o700)
    fields = {"status": "pending", "examples_per_second": None, "supervised_tokens_per_second": None,
              "peak_gpu_bytes": None, "elapsed_seconds": None, "examples": None, "supervised_tokens": None,
              "batch_size": batch, "accumulation_steps": accumulation, "effective_batch_size": effective,
              "workers": settings["workers"], "prefetch_factor": settings["prefetch_factor"],
              "gradient_checkpointing": settings["gradient_checkpointing"], "warmup_updates": args.warmup_updates,
              "sample_sha256": file_hash(args.sample)}
    try:
        model, processor = load_model(config, training=True)
        model.train()
        parameters = [param for param in model.parameters() if param.requires_grad]
        optimizer = torch.optim.AdamW(parameters, lr=settings["learning_rate"], weight_decay=settings["weight_decay"])
        workers = settings["workers"]
        loader = torch.utils.data.DataLoader(torch.utils.data.Subset(train_set, indices), batch_size=batch,
            num_workers=workers, prefetch_factor=settings["prefetch_factor"] if workers else None,
            multiprocessing_context="spawn" if workers else None, pin_memory=True,
            collate_fn=Q1Collator(processor, args.data_root, settings["max_length"]))
        data = iter(loader)
        seen_tokens = 0
        for update in range(len(indices) // effective):
            if update == args.warmup_updates:
                torch.cuda.synchronize()
                torch.cuda.reset_peak_memory_stats()
                start = perf_counter()
            batches = [next(data) for _ in range(accumulation)]
            token_count = sum(int(microbatch["labels"].ne(-100).sum()) for microbatch in batches)
            for microbatch in batches:
                with torch.autocast("cuda", dtype=torch.bfloat16):
                    loss = supervised_loss(model, microbatch.to(model.device, non_blocking=True), token_count)
                loss.backward()
            grad_norm = torch.nn.utils.clip_grad_norm_(parameters, 1.0, error_if_nonfinite=True)
            if not torch.isfinite(loss) or not grad_norm.gt(0):
                raise ContractError("Q1 probe needs finite loss and nonzero LoRA gradients")
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
            if update >= args.warmup_updates:
                seen_tokens += token_count
        torch.cuda.synchronize()
        elapsed = perf_counter() - start
        examples = len(indices) - effective * args.warmup_updates
        if not any(param.detach().ne(0).any() for name, param in model.named_parameters()
                   if param.requires_grad and "lora_B" in name):
            raise ContractError("Q1 probe did not update the fresh zero-initialized LoRA B weights")
        fields.update(status="passed", examples_per_second=examples / elapsed,
                      supervised_tokens_per_second=seen_tokens / elapsed, peak_gpu_bytes=torch.cuda.max_memory_reserved(),
                      elapsed_seconds=elapsed, examples=examples, supervised_tokens=seen_tokens)
        if args.export:
            export_adapter(model, processor, args.output / "adapter", {**identity, "probe": True})
    except Exception as error:
        fields["status"] = type(error).__name__
        raise
    finally:
        with (args.output / "throughput.csv").open("w", newline="", encoding="utf-8") as stream:
            table = csv.DictWriter(stream, fields.keys())
            table.writeheader()
            table.writerow(fields)
        write_json(args.output / "probe.json", {**identity, "environment": env, **fields})


def reload_adapter(args, settings) -> None:
    hashes = manifest_hashes(args.manifest_dir, ("train",))
    model, processor, env, adapter_hash = load_inference(args, settings, hashes, allow_probe=True)
    dataset = Q1Dataset(args.manifest_dir / "train.jsonl", "train")
    collator = Q1Collator(processor, args.data_root, settings["max_length"])
    prediction = generate(model, processor, collator, dataset[args.train_index], settings["max_new_tokens"])
    dataset.close()
    if prediction.get("error") in {"input_too_long", "empty_output"}:
        raise ContractError("Q1 adapter reloaded but did not return text on the train support row")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, {"verified": True, "adapter_weights_sha256": adapter_hash,
               "model_revision": settings["revision"], "train_manifest_sha256": hashes["train"], "environment": env,
               "generation_limit_reached": prediction.get("error") == "generation_limit"})


def audit_tokens(args, settings) -> None:
    splits = ("train", "validation")
    hashes = manifest_hashes(args.manifest_dir, splits)
    offline_cache(args.cache_dir)
    os.environ["TOKENIZERS_PARALLELISM"] = "true"
    torch.set_num_threads(1)
    from transformers import AutoProcessor

    processor = AutoProcessor.from_pretrained(MODEL_ID, revision=settings["revision"], local_files_only=True,
                                               trust_remote_code=False)
    processor.tokenizer.padding_side = "right"
    collator = Q1Collator(processor, args.manifest_dir, settings["max_length"])
    breakdown = {}
    for split in splits:
        counters = {task: {"rows": 0, "supervised_tokens": 0, "max_full_tokens": 0, "over_budget": 0}
                    for task in PROMPTS}
        dataset = Q1Dataset(args.manifest_dir / f"{split}.jsonl", split)
        for batch_index, rows in enumerate(batched(dataset, 64), 1):
            full = collator.text_batch(rows, supervised=True)
            prompt = collator.text_batch(rows, supervised=False)
            labels = answer_labels(full["input_ids"], full["attention_mask"],
                                   prompt["input_ids"], prompt["attention_mask"])
            lengths = full["attention_mask"].sum(dim=1).tolist()
            supervised = labels.ne(-100).sum(dim=1).tolist()
            for row, length, tokens in zip(rows, lengths, supervised, strict=True):
                counts = counters[row["task"]]
                counts["rows"] += 1
                counts["supervised_tokens"] += tokens
                counts["max_full_tokens"] = max(counts["max_full_tokens"], length)
                counts["over_budget"] += length > settings["max_length"]
            if batch_index % 1563 == 0:
                print(f"Checked tokens for {batch_index * 64:,} {split} rows", flush=True)
        dataset.close()
        breakdown[split] = counters
    write_json(args.output, {"model_revision": settings["revision"], "manifest_sha256": hashes,
                            "max_input_tokens": settings["max_length"], "splits": breakdown})
    if any(counts["over_budget"] for split in breakdown.values() for counts in split.values()):
        raise ContractError("Q1 development input audit found rows over the configured no-truncation budget")


def parser() -> argparse.ArgumentParser:
    command_line = argparse.ArgumentParser(description=__doc__)
    commands = command_line.add_subparsers(dest="command", required=True)
    commands.add_parser("defaults", help="Print the starting training and decoding config")
    settings = commands.add_parser("settings", help="Print the effective inference settings for the comparison lock")
    settings.add_argument("--config", required=True, type=Path)
    check = commands.add_parser("check-manifest", help="Verify the canonical LoRA inputs without CUDA")
    check.add_argument("--manifest-dir", type=Path, required=True)
    check.add_argument("--split-audit", type=Path, required=True)
    for name in ("train", "infer", "verify", "sample", "probe", "audit-tokens"):
        command = commands.add_parser(name)
        command.add_argument("--config", type=Path, required=True)
        command.add_argument("--manifest-dir", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
        if name not in {"sample", "audit-tokens"}:
            command.add_argument("--data-root", type=Path, required=True)
        if name != "sample":
            command.add_argument("--cache-dir", type=Path, required=True, help="The HF hub directory with pinned weights")
        if name in {"train", "probe"}:
            command.add_argument("--split-audit", type=Path, required=True)
        if name == "train":
            command.add_argument("--resume", type=Path)
        elif name == "infer":
            command.add_argument("--split", choices=("validation", "test"), required=True)
            command.add_argument("--variant", choices=("base", "adapter"), required=True)
            command.add_argument("--adapter", type=Path)
            command.add_argument("--lock", type=Path)
            command.add_argument("--resume", action="store_true")
        elif name == "verify":
            command.add_argument("--adapter", type=Path, required=True)
            command.add_argument("--train-index", type=int, default=0)
        elif name == "sample":
            command.add_argument("--count", type=int, required=True)
            command.add_argument("--long", action="store_true")
        elif name == "probe":
            command.add_argument("--sample", type=Path, required=True)
            command.add_argument("--warmup-updates", type=int, default=2)
            command.add_argument("--export", action="store_true")
    return command_line


def main() -> None:
    args = parser().parse_args()
    os.umask(0o077)
    if args.command == "defaults":
        print(json.dumps(DEFAULTS, indent=2))
        return
    try:
        if args.command == "check-manifest":
            print(json.dumps({"status": "verified", "manifest_sha256": reviewed_manifest(args)}))
            return
        settings = configuration(args.config)
        if args.command == "settings":
            print(json.dumps(inference_settings(settings), indent=2))
            return
        if args.command in {"train", "infer", "sample", "probe"} and args.output.resolve().is_relative_to(REPOSITORY):
            if not args.output.resolve().is_relative_to(REPOSITORY / "data"):
                raise ContractError("select access-controlled untracked storage for Q1 run data")
        handlers = {"train": train, "infer": infer, "verify": reload_adapter, "sample": select_sample,
                    "probe": probe, "audit-tokens": audit_tokens}
        handlers[args.command](args, settings)
    except ContractError as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit(f"Q1 {args.command} failed with {type(error).__name__}") from None


if __name__ == "__main__":
    main()
