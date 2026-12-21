import json

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from ceca_center.models.schemas import ServiceError


class DifficultyClassifier:
    def __init__(self, settings):
        self.settings = settings
        self.path = settings.router_model
        self.model = None

    def load(self):
        try:
            raw = self.path.read_bytes()
            if len(raw) > 20_000_000:
                raise ValueError("model_size")
            data = json.loads(raw)
            classes = data["classes"]
            if data["version"] != 1 or set(classes) != {"simple", "hard", "very_hard"}:
                raise ValueError("classes")
            vocabulary = data["vocabulary"]
            if (
                not isinstance(vocabulary, dict)
                or not vocabulary
                or sorted(vocabulary.values()) != list(range(len(vocabulary)))
                or len(data["idf"]) != len(vocabulary)
                or len(classes) != 3
            ):
                raise ValueError("vocabulary")
            vectorizer = TfidfVectorizer(
                analyzer="char_wb",
                ngram_range=(3, 5),
                sublinear_tf=True,
                vocabulary=data["vocabulary"],
            )
            vectorizer.idf_ = np.asarray(data["idf"], dtype=float)
            weights = np.asarray(data["coefficients"], dtype=float)
            bias = np.asarray(data["intercepts"], dtype=float)
            if weights.shape != (
                3,
                len(data["vocabulary"]),
            ) or bias.shape != (3,):
                raise ValueError("dimensions")
            if not all(np.isfinite(a).all() for a in (weights, bias, vectorizer.idf_)):
                raise ValueError("non_finite")

            self.model = (vectorizer, weights, bias, classes)
            return vectorizer, weights, bias, classes
        except (OSError, ValueError, TypeError, KeyError):
            self.model = None
            raise ServiceError(503, "router_model_invalid") from None

    def classify(self, text):
        model = self.model
        if model is None:
            model = self.load()
        vectorizer, weights, bias, classes = model
        features = vectorizer.transform([text])
        scores = np.asarray(features @ weights.T).ravel() + bias
        probabilities = np.exp(scores - scores.max())
        probabilities /= probabilities.sum()
        ranking = probabilities.argsort()
        confidence = float(probabilities[ranking[-1]])
        margin = confidence - float(probabilities[ranking[-2]])
        label = classes[ranking[-1]]
        if (
            features.nnz == 0
            or confidence < self.settings.router_threshold
            or margin < self.settings.router_margin
        ):
            label = "uncertain"
        return {"difficulty": label, "confidence": round(confidence, 4)}
