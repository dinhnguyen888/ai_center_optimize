from ceca_center.tui_views import RecordList


def summary(env):
    return RecordList("Workflow", {"state": "Trạng thái", "flow": "Flow", "step": "Bước", "id": "ID"},
                      lambda *args: env.registry.ai.workflows.search(env, *args),
                      filters=("waiting", "failed", "uncertain", "queued", "running",
                               "dispatching", "succeeded", "rejected"))


def register_tui(ui):
    ui.menu("workflow.list", "Workflow", summary,
            roles=("service_user",), sequence=20)

