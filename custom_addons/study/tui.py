from ceca_center.tui_views import RecordList


def topics(env):
    def load(term, selected, limit, offset):
        env.invalidate_all()
        domain = [("title", "ilike", f"%{term}%")] if term else []
        return env["study.topic"].search(domain, limit=limit, offset=offset)

    def create(title):
        env["study.topic"].create({"title": title})

    form = ("Tên chủ đề", 200, create) if "service_user" in env.current()["role_ids"] else None
    return RecordList("Chủ đề", {"title": "Chủ đề", "id": "ID"}, load, form=form)


def register_tui(ui):
    ui.menu("study.root", "Học tập", sequence=40)
    ui.menu("study.topics", "Chủ đề", topics,
            roles=("service_user", "document_admin"), parent="study.root")

