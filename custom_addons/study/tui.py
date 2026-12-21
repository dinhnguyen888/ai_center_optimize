def register_tui(ui):
    ui.menu("study.root", "Học tập", sequence=40)
    ui.menu("study.topics", "Chủ đề", lambda env: env["study.topic"].search(limit=25),
            roles=("service_user", "document_admin"), parent="study.root")

