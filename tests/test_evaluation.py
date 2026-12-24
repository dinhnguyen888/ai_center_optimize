"""Deterministic checks for RAG score semantics and old evaluation reports."""

import unittest
from unittest.mock import Mock

from ceca_center.addons.ai_base.evaluation import Case, Evaluations, grade, summarize


class EvaluationChecks(unittest.TestCase):
    def setUp(self):
        self.case = Case("code", "chat.answer", {}, ("73926",), ("58214",), ("North",))
        self.sources = [
            {"title": "South", "document_id": "s"},
            {"title": "North", "document_id": "n"},
        ]

    def score(self, text):
        return grade(self.case, {"answer": text, "sources": self.sources})

    def test_citation_follows_document_not_rank(self):
        self.assertTrue(all(self.score("73926 [2]").values()))
        for text in ("73926", "73926 [1]", "73926 [2] [3]", "73926 [0]", "73926 [2] [1]"):
            self.assertFalse(self.score(text)["citations"], text)
        self.assertFalse(self.score("73926 or 58214 [2]")["excludes"])
        self.sources.reverse()
        self.assertTrue(self.score("73926 [1]")["citations"])

    def test_ambiguous_and_inherited_sources(self):
        self.sources.append({"title": "North", "document_id": "other"})
        self.assertFalse(self.score("73926 [2]")["retrieved"])
        self.sources[-1]["inherited"] = True
        self.assertFalse(self.score("73926 [3]")["citations"])
        self.assertTrue(self.score("73926 [2]")["citations"])

    def test_multiple_sources_and_missing_evidence(self):
        self.case = Case("both", "chat.answer", {}, ("73926", "58214"),
                         cited_titles=("North", "South"))
        partial = self.score("73926 [2] and 58214")
        complete = self.score("73926 [2] and 58214 [1]")
        self.assertFalse(partial["citations"])
        self.assertTrue(all(complete.values()))
        self.case = Case("empty", "chat.answer", {}, (), expect_no_evidence=True)
        self.assertFalse(self.score("insufficient_evidence")["abstained"])
        scores = summarize([{"checks": checks} for checks in (partial, complete, {"abstained": True})])
        self.assertEqual(scores["citations"], {"passed": 1, "total": 2})
        self.assertEqual(scores["abstained"], {"passed": 1, "total": 1})

    def test_swapped_citations_fail_even_with_correct_titles(self):
        self.case = Case("both", "chat.answer", {}, ("14", "30"),
                         cited_titles=("North", "South"),
                         cited_claims=(("14", "North"), ("30", "South")))
        self.assertTrue(self.score("14 days [2]. 30 days [1].")["attribution"])
        self.assertFalse(self.score("14 days [1]. 30 days [2].")["attribution"])
        self.assertFalse(self.score("114 days [2]. 30 days [1].")["attribution"])

    def test_compare_old_report_with_new_checks(self):
        old = dict(case="code", elapsed_ms=1, passed=True, prompt_hash="p", calls=[{"model": "m"}])
        new = dict(old, passed=False, prompt_hash="q", embedding_hash="e",
                   calls=[{"model": "n"}], checks={"citations": False})
        evaluations = Mock()
        evaluations.history.return_value = [
            {"report": {"id": "new", "cases": [new]}},
            {"report": {"id": "old", "cases": [old]}},
        ]
        delta = Evaluations.compare(evaluations, None, "demo")
        self.assertEqual(delta["regressions"], ["code"])
        change, = delta["changes"]
        self.assertTrue(change["model_changed"] and change["prompt_changed"])
        self.assertTrue(change["embedding_changed"])
        self.assertEqual(change["checks_before"], {})
        self.assertFalse(change["checks_after"]["citations"])
