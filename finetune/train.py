"""Unsloth QLoRA training scaffold for the existing Qwen decision protocol.

QLoRA trains small low-rank adapters while loading a quantized base model. SFT
learns only the expected completion JSON. This is GPU training for Colab, never
VPS CPU training. Real held-out cases must not be uploaded as training data.
"""

import argparse
import importlib.metadata
import json
import subprocess
from pathlib import Path

from finetune.dataset import (
    SYSTEM,
    case_prompt,
    fingerprint,
    load_jsonl,
    question_key,
    validate_case,
)

BASE_MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
BASE_REVISION = "7ae557604adf67be50417f59c2c2f167def9a775"


def prepare_data(train_path, dev_path, manifest_path, tokenizer, max_length=512):
    """Verify group/hash isolation and build completion-only conversational pairs.

    No example is silently truncated. The frozen train/dev manifest and prompt
    hashes must match before any optimizer step. The true eval set is not loaded.
    """
    manifest = json.loads(Path(manifest_path).read_text())
    train, dev = load_jsonl(train_path), load_jsonl(dev_path)
    for name, rows in [("train", train), ("dev", dev)]:
        if fingerprint(rows) != manifest["partitions"][name]["hash"]:
            raise ValueError("Dataset manifest mismatch: " + name)
        if (
            fingerprint([case_prompt(r) for r in rows])
            != manifest["partitions"][name]["prompt_hash"]
        ):
            raise ValueError(
                "Serving prompt/tool contract changed; rebuild dataset: " + name
            )
    if not train or not dev:
        raise ValueError("Both train and dev are required")
    if {r["group_id"] for r in train} & {r["group_id"] for r in dev}:
        raise ValueError("Train/dev groups overlap")
    if {question_key(r["question"]) for r in train} & {
        question_key(r["question"]) for r in dev
    }:
        raise ValueError("Train/dev questions overlap")

    def convert(rows):
        output = []
        for row in rows:
            validate_case(row)
            if row["origin"] != "synthetic":
                raise ValueError("This starter run accepts synthetic train/dev only")
            prompt, _schema = case_prompt(row)
            if len(prompt.encode()) > manifest["max_prompt_bytes"]:
                raise ValueError("Serving prompt budget mismatch")
            messages = [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": prompt},
                {
                    "role": "assistant",
                    "content": json.dumps(
                        row["expected"], ensure_ascii=False, separators=(",", ":")
                    ),
                },
            ]
            input_ids = tokenizer.apply_chat_template(
                messages[:-1], tokenize=True, add_generation_prompt=True
            )
            if len(input_ids) > 384:
                raise ValueError("Serving input-token budget exceeded: " + row["id"])
            tokens = tokenizer.apply_chat_template(
                messages, tokenize=True, add_generation_prompt=False
            )
            if len(tokens) > max_length:
                raise ValueError(
                    "Training example exceeds sequence length: " + row["id"]
                )
            completion_ids = tokenizer.encode(
                messages[-1]["content"], add_special_tokens=False
            )
            if len(completion_ids) > 96:
                raise ValueError(
                    "Target JSON exceeds serving output budget: " + row["id"]
                )
            output.append({"prompt": messages[:-1], "completion": messages[-1:]})
        return output

    return convert(train), convert(dev)


def train(
    train_path,
    dev_path,
    manifest_path,
    output,
    epochs=2,
    export_gguf=False,
    max_steps=-1,
    learning_rate=5e-5,
):
    """Train a reproducible adapter, save metadata, and optionally export Q4_K_M.

    Unsloth must import before transformers/TRL patches. A CUDA GPU is mandatory.
    Dev loss selects a checkpoint; it is not real-case routing accuracy. The trained
    artifact remains a candidate until the exact exported GGUF passes VPS replay.
    """
    # isort: off
    from unsloth import FastLanguageModel, is_bfloat16_supported
    import torch
    from datasets import Dataset
    from trl import SFTConfig, SFTTrainer
    # isort: on

    if not torch.cuda.is_available():
        raise RuntimeError("Use a Colab GPU runtime; CPU training is disabled")
    output = Path(output)
    if output.exists():
        raise ValueError("Output already exists; select a new run directory")
    output.mkdir(parents=True)
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=BASE_MODEL,
        revision=BASE_REVISION,
        max_seq_length=512,
        dtype=None,
        load_in_4bit=True,
    )
    model = FastLanguageModel.get_peft_model(
        model,
        r=16,
        lora_alpha=32,
        lora_dropout=0,
        bias="none",
        target_modules=[
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ],
        use_gradient_checkpointing="unsloth",
        random_state=3407,
        use_rslora=False,
        loftq_config=None,
    )
    training, development = prepare_data(train_path, dev_path, manifest_path, tokenizer)
    settings = SFTConfig(
        output_dir=str(output / "checkpoints"),
        max_length=512,
        packing=False,
        completion_only_loss=True,
        per_device_train_batch_size=2,
        per_device_eval_batch_size=2,
        gradient_accumulation_steps=4,
        num_train_epochs=epochs,
        max_steps=max_steps,
        learning_rate=learning_rate,
        warmup_ratio=0.05,
        weight_decay=0.01,
        lr_scheduler_type="linear",
        optim="adamw_8bit",
        fp16=not is_bfloat16_supported(),
        bf16=is_bfloat16_supported(),
        eval_strategy="epoch",
        save_strategy="epoch",
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        greater_is_better=False,
        save_total_limit=2,
        logging_steps=5,
        seed=3407,
        data_seed=3407,
        report_to="none",
        dataset_num_proc=1,
    )
    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        args=settings,
        train_dataset=Dataset.from_list(training),
        eval_dataset=Dataset.from_list(development),
    )
    stats = trainer.train()
    model.save_pretrained(str(output / "adapter"))
    tokenizer.save_pretrained(str(output / "adapter"))
    metadata = {
        "base_model": BASE_MODEL,
        "base_revision": BASE_REVISION,
        "seed": 3407,
        "learning_rate": learning_rate,
        "epochs": epochs,
        "max_steps": max_steps,
        "lora_rank": 16,
        "lora_alpha": 32,
        "method": "Unsloth QLoRA SFT",
        "dataset_manifest": json.loads(Path(manifest_path).read_text()),
        "gpu": torch.cuda.get_device_name(),
        "packages": {
            k: importlib.metadata.version(k)
            for k in (
                "unsloth",
                "unsloth-zoo",
                "torch",
                "transformers",
                "trl",
                "datasets",
                "peft",
            )
        },
        "train_metrics": stats.metrics,
        "dev_metrics": trainer.evaluate(),
        "real_eval_run": False,
        "promotion_state": "candidate",
        "system_prompt": SYSTEM,
        "chat_template": tokenizer.chat_template,
    }
    (output / "training-manifest.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n"
    )
    (output / "requirements-resolved.txt").write_text(
        subprocess.check_output(["python", "-m", "pip", "freeze"], text=True)
    )
    if export_gguf:
        model.save_pretrained_gguf(
            str(output / "gguf"), tokenizer, quantization_method="q4_k_m"
        )
    return model, tokenizer, trainer


def main():
    """Start one explicit Colab GPU run; importing this module never starts training."""
    p = argparse.ArgumentParser()
    p.add_argument("--train", type=Path, required=True)
    p.add_argument("--dev", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--epochs", type=int, default=2)
    p.add_argument("--learning-rate", type=float, default=5e-5)
    p.add_argument("--max-steps", type=int, default=-1)
    p.add_argument("--export-gguf", action="store_true")
    a = p.parse_args()
    train(
        a.train,
        a.dev,
        a.manifest,
        a.output,
        a.epochs,
        a.export_gguf,
        a.max_steps,
        a.learning_rate,
    )


if __name__ == "__main__":
    main()
