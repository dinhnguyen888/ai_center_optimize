"""Opt-in synthetic benchmark. Installation never writes documents or calls a model."""

from ceca_center.addons.ai_base import Case


def register(app, registry):
    def question(text):
        return {"question": text, "rag": True}

    registry.ai.evaluations.add("rag.grounding", [
        Case("similar", "chat.answer", question("What is the North depot pickup code?"),
             ("73926",), ("58214",), cited_titles=("North",)),
        Case("conflict", "chat.answer", question(
            "What conflicting refund deadlines do Policy A and Policy B give? Cite both."
        ), ("14", "30"), cited_titles=("Policy A", "Policy B"),
             cited_claims=(("14", "Policy A"), ("30", "Policy B"))),
        Case("unrelated", "chat.answer", question("Describe photosynthesis in algae."),
             (), expect_no_evidence=True),
    ])
