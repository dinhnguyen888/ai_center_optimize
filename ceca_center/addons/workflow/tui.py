def summary(env):
    return [{"ID": r["id"], "Flow": r["flow"], "Bước": r["step"], "Trạng thái": r["state"]}
            for r in env.registry.ai.workflows.manage(env)]


def register_tui(ui):
    ui.menu("workflow.list", "Workflow", summary,
            roles=("service_user",), sequence=20)

