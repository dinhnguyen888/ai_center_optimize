# CECA Center

Khi tiếp tục công việc, đọc [bản bàn giao](HANDOFF.md) và đối chiếu với trạng thái Git hiện tại. Phân biệt phần đã triển khai với đề xuất cho đợt sau.

[Provider, agent, tool và nâng cấp từ ai_center](AI_FRAMEWORK.md)

[CLI, workflow, job và báo cáo chi phí AI](OPERATIONS.md)

[CECA CLI và TUI · menu addon, cấu hình, API key và workflow gọi AI](TERMINAL.md)

Review [addon boundaries](ADDONS.md#phạm-vi-addon) before moving routes, services or schemas. Run tests/test_addon_boundaries.py in a clean interpreter.

Keep generic infrastructure in ceca_center/core and feature code in addons or custom_addons. Review [CLI selection and model inheritance](ADDONS.md#cli) before changing database state. Public addon imports use ceca_center.orm.

For models, record permissions or AI handlers read [ORM_SECURITY_AI.md](ORM_SECURITY_AI.md) and the study addon. Keep capability selection server-side.

Read [ADDONS.md](ADDONS.md) and [ceca-center-addon](.agents/skills/ceca-center-addon/SKILL.md) when modifying the AI runtime or customer addons. Customer-specific behavior belongs in custom_addons. Only the generic profile is supported. Odoo 19 is an architectural reference. ODOO.md is historical.

Use UTF-8 without BOM for new text. Preserve existing encoding and Vietnamese and Japanese text. Read files explicitly as UTF-8 in PowerShell. Run tests on Linux with an isolated PostgreSQL test database as documented in README.md.
