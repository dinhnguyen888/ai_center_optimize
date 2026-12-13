import argparse
import hashlib
import json
from importlib.metadata import version
from pathlib import Path

from finetune.qwen.dataset import render_case, serving_contract_digest, validate


def tokenized_case(row, tokenizer, max_length):
    prompt, _ = render_case(row)
    prefix = "<|im_start|>user\n" + prompt + "<|im_end|>\n<|im_start|>assistant\n"
    target = json.dumps(row["expected"], ensure_ascii=False, separators=(",", ":"))
    inputs = tokenizer.encode(prefix, add_special_tokens=False)
    completion = tokenizer.encode(target + "<|im_end|>", add_special_tokens=False)
    if not completion or len(inputs) + len(completion) > max_length:
        raise ValueError(f"Context exceeds training limit: {row['id']}")
    return {
        "input_ids": inputs + completion,
        "attention_mask": [1] * (len(inputs) + len(completion)),
        "labels": [-100] * len(inputs) + completion,
    }


def train(data_dir, output, epochs=1.0, max_length=2048, gguf=False, revision="main"):
    if output.exists():
        raise ValueError("Use a new output directory")
    manifest = json.loads((data_dir / "manifest.json").read_text())
    if manifest["serving_prompt_sha256"] != serving_contract_digest():
        raise ValueError("Serving contract changed; rebuild the dataset")
    rows = {}
    for split in ["train", "dev"]:
        path = data_dir / (split + ".jsonl")
        if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["hashes"][split]:
            raise ValueError("Dataset checksum changed")
        rows[split] = [
            json.loads(line) for line in path.read_text().splitlines() if line.strip()
        ]
    if any(row["split"] != split for split, items in rows.items() for row in items):
        raise ValueError("A row is in the wrong partition file")
    origin = manifest.get("source", "synthetic")
    validate(rows["train"] + rows["dev"], origin=origin)
    if origin == "reviewed" and any(
        row.get("release_id") != manifest.get("release_id")
        for part in rows.values()
        for row in part
    ):
        raise ValueError("Release provenance mismatch")
    if not 0 < epochs <= 3 or not 256 <= max_length <= 4096:
        raise ValueError("Invalid training bounds")

    # isort: off
    from unsloth import FastLanguageModel, is_bfloat16_supported

    import torch
    from datasets import Dataset
    from transformers import DataCollatorForSeq2Seq, Trainer, TrainingArguments
    # isort: on

    if not torch.cuda.is_available():
        raise RuntimeError("Select a CUDA GPU runtime before training")
    model_name = "Qwen/Qwen2.5-0.5B-Instruct"
    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=model_name,
        revision=revision,
        max_seq_length=max_length,
        load_in_4bit=True,
        dtype=None,
    )
    if tokenizer.convert_tokens_to_ids("<|im_end|>") in (None, tokenizer.unk_token_id):
        raise ValueError("Expected Qwen ChatML tokenizer")
    encoded = {
        split: Dataset.from_list(
            [tokenized_case(row, tokenizer, max_length) for row in items]
        )
        for split, items in rows.items()
    }
    model = FastLanguageModel.get_peft_model(
        model,
        r=16,
        lora_alpha=16,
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
    )
    output.mkdir(parents=True, mode=0o700)
    trainer = Trainer(
        model=model,
        train_dataset=encoded["train"],
        eval_dataset=encoded["dev"],
        data_collator=DataCollatorForSeq2Seq(tokenizer=tokenizer, pad_to_multiple_of=8),
        args=TrainingArguments(
            output_dir=str(output / "checkpoints"),
            num_train_epochs=epochs,
            per_device_train_batch_size=2,
            per_device_eval_batch_size=2,
            gradient_accumulation_steps=4,
            learning_rate=5e-5,
            warmup_ratio=0.05,
            weight_decay=0.01,
            lr_scheduler_type="linear",
            seed=3407,
            fp16=not is_bfloat16_supported(),
            bf16=is_bfloat16_supported(),
            optim="adamw_8bit",
            logging_steps=5,
            eval_strategy="epoch",
            save_strategy="epoch",
            save_total_limit=1,
            report_to="none",
        ),
    )
    result = trainer.train()
    metrics = trainer.evaluate()
    model.save_pretrained(str(output / "adapter"))
    tokenizer.save_pretrained(str(output / "adapter"))
    metadata = dict(
        purpose="qwen-tool-calling-only",
        model=model_name,
        requested_revision=revision,
        resolved_revision=getattr(model.config, "_commit_hash", None),
        dataset_manifest=manifest,
        epochs=epochs,
        max_length=max_length,
        seed=3407,
        training_metrics=result.metrics,
        dev_loss=metrics,
        chat_template="explicit-chatml-user-prompt-v1",
        production_approved=False,
        method="Unsloth QLoRA SFT",
        lora_rank=16,
        learning_rate=5e-5,
        package_versions={
            name: version(name)
            for name in ["unsloth", "transformers", "torch", "datasets", "peft"]
        },
    )
    (output / "training.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2)
    )
    if gguf:
        model.save_pretrained_gguf(
            str(output / "gguf"), tokenizer, quantization_method="q4_k_m"
        )
        artifacts = list((output / "gguf").rglob("*Q4_K_M.gguf"))
        if len(artifacts) != 1:
            artifacts = list((output / "gguf").rglob("*q4_k_m.gguf"))
        if len(artifacts) != 1:
            raise ValueError("Locate the Q4_K_M artifact before creating Modelfile")

        (output / "Modelfile").write_text(
            "FROM " + str(artifacts[0].resolve()) + "\n"
            'TEMPLATE """<|im_start|>user\n{{ .Prompt }}<|im_end|>\n'
            '<|im_start|>assistant\n{{ .Response }}"""\n'
            "PARAMETER stop <|im_end|>\nPARAMETER stop <|im_start|>\n"
            "PARAMETER num_ctx 2048\n"
        )
    print(
        json.dumps(
            {"output": str(output), "dev_loss": metrics, "production_approved": False}
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--epochs", type=float, default=1.0)
    parser.add_argument("--max-length", type=int, default=2048)
    parser.add_argument("--revision", default="main")
    parser.add_argument("--gguf", action="store_true")
    args = parser.parse_args()
    train(
        args.data, args.output, args.epochs, args.max_length, args.gguf, args.revision
    )
