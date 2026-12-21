from ceca_center.models.schemas import ServiceError


def system_prompt(settings, role):
    if role not in {"qwen", "codex_single", "codex_coordinator"}:
        raise ValueError("unknown_prompt_role")
    try:
        common = (settings.prompts_dir / "common.txt").read_text()
        specific = (settings.prompts_dir / (role + ".txt")).read_text()
    except OSError:
        raise ServiceError(503, "prompt_not_configured") from None
    return common + "\n" + specific
