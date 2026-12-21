def summary(env):
    return [{"Agent": row["agent"], "Model": row["model"], "Lượt": row["calls"],
             "Lỗi": row["errors"], "ms": row["avg_ms"], "USD": row["estimated_usd"],
             "Thiếu giá": row["unpriced"]} for row in env.registry.ai.metrics.report(env)]


def register_tui(ui):
    ui.menu("ai.metrics", "Thống kê · 24 giờ", summary,
            roles=("service_user", "metrics_admin"), sequence=30)

