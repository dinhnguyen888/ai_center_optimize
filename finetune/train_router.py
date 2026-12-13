import argparse
import csv
import hashlib
import json
from pathlib import Path

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report
from sklearn.model_selection import GroupShuffleSplit


def train_router(source, output, release=False):
    if output.exists():
        raise ValueError("Output exists; use a new model version")
    if release:
        manifest = json.loads((source / "manifest.json").read_text())
        if manifest.get("purpose") != "router" or manifest.get("source") != "reviewed":
            raise ValueError("Expected a reviewed router release")
        partitions, rows = {}, []
        for name in ["train", "dev", "test"]:
            path = source / (name + ".csv")
            if (
                hashlib.sha256(path.read_bytes()).hexdigest()
                != manifest["hashes"][name]
            ):
                raise ValueError("Release checksum mismatch")
            with path.open(newline="") as handle:
                part = list(csv.DictReader(handle))
            partitions[name] = list(range(len(rows), len(rows) + len(part)))
            rows.extend(part)
        train, dev = partitions["train"], partitions["dev"]

        groups, questions = {}, {}
        for name, indexes in partitions.items():
            for index in indexes:
                row = rows[index]
                for key, mapping in [
                    (row["group"], groups),
                    (row["question"].strip().casefold(), questions),
                ]:
                    if mapping.setdefault(key, name) != name:
                        raise ValueError("Release partitions overlap")
        source_hash = hashlib.sha256(
            (source / "manifest.json").read_bytes()
        ).hexdigest()
    else:
        with source.open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    labels = {"simple", "hard", "very_hard"}
    if len(rows) < 30 or any(
        r["difficulty"] not in labels
        or not r["question"].strip()
        or not r["group"].strip()
        for r in rows
    ):
        raise ValueError("Need at least 30 valid labeled rows")
    if not release:
        split = GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=3407)
        train, dev = next(split.split(rows, groups=[r["group"] for r in rows]))
    if any({rows[i]["difficulty"] for i in part} != labels for part in (train, dev)):
        raise ValueError("Each partition must cover all labels; add independent groups")
    train_questions = {rows[i]["question"].strip().casefold() for i in train}
    if train_questions & {rows[i]["question"].strip().casefold() for i in dev}:
        raise ValueError("Duplicate questions cross train/dev")
    vectorizer = TfidfVectorizer(
        analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, max_features=15000
    )
    x_train = vectorizer.fit_transform([rows[i]["question"] for i in train])
    model = LogisticRegression(max_iter=1000, class_weight="balanced", C=2.0)
    model.fit(x_train, [rows[i]["difficulty"] for i in train])
    predicted = model.predict(vectorizer.transform([rows[i]["question"] for i in dev]))
    report = classification_report(
        [rows[i]["difficulty"] for i in dev],
        predicted,
        output_dict=True,
        zero_division=0,
    )
    data = {
        "version": 1,
        "classes": model.classes_.tolist(),
        "vocabulary": {k: int(v) for k, v in vectorizer.vocabulary_.items()},
        "idf": vectorizer.idf_.tolist(),
        "coefficients": model.coef_.tolist(),
        "intercepts": model.intercept_.tolist(),
        "seed": 3407,
        "source_sha256": source_hash,
        "source_release_id": manifest["release_id"] if release else None,
        "test_count": len(partitions["test"]) if release else None,
        "train_count": len(train),
        "dev_count": len(dev),
        "dev_report": report,
        "production_approved": False,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, ensure_ascii=False))
    output.chmod(0o600)
    print(
        json.dumps(
            {"train": len(train), "dev": len(dev), "report": report}, ensure_ascii=False
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--data", type=Path)
    inputs.add_argument("--release", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    train_router(args.release or args.data, args.output, release=bool(args.release))
