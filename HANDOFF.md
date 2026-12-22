# CECA Center · Bàn giao ngày 21/12/2026

**Đã tách services** — Xem [bản đồ addon](ADDONS.md#phạm-vi-addon). Worker, audit và streaming nằm trong core/orchestration. RAG thuộc knowledge. Duyệt dữ liệu và mẫu phát hành thuộc datasets. Đã đổi lệnh nhập Markdown và cách tính mã băm của bản phát hành mới.

**Cập nhật phạm vi** — CECA chỉ chạy profile `generic`. Đã gỡ tích hợp ERP và huấn luyện ngoại tuyến. Giữ Odoo 19 làm tài liệu tham khảo cho ORM, phân quyền và vòng đời addon. ODOO.md và QWEN_ARCHIVE.md là tài liệu lịch sử. Dùng PostgreSQL riêng cho CECA, không tái sử dụng hàng đợi ERP cũ.

**Điểm dừng hiện tại** — P4.1 và P4.2 đã triển khai, P4.3 có kiểm tra dependency tự động. Xem kết quả và giới hạn ở mục P4 cuối tài liệu. Các roadmap P3 bên dưới là lịch sử và backlog. Checkout đang có nhiều thay đổi từ các đợt trước; không reset hoặc ghi đè khi tiếp tục.

## Hướng đã chọn

- CECA Center là template AI dùng lại cho nhiều lĩnh vực. Tham khảo vòng đời module, registry, quyền và menu của Odoo 19. Giữ core nhỏ, đặt tính năng dùng chung trong `ceca_center/addons`, nghiệp vụ từng khách trong `custom_addons`.
- Giao diện chính là terminal. `ceca` mở TUI tương tác bằng Textual. Lệnh CLI và JSON phục vụ automation. Giữ API để tích hợp. CLI, TUI và API dùng chung nghiệp vụ và quyền.
- Triển khai gọn trên một VPS với PostgreSQL và một worker. Chưa cần Redis hay Celery. Chỉ mở rộng ORM khi có nhu cầu cụ thể từ addon hoặc giao diện.

## Đã làm đến đâu

| Phạm vi | Đã có | Đọc tiếp |
|---|---|---|
| Nền tảng | Đổi package ai_center thành ceca_center, quản lý phụ thuộc, cài/gỡ/nâng cấp, scaffold, ORM, kế thừa model, quyền và workspace | [Addon](ADDONS.md) · [ORM](ORM_SECURITY_AI.md) |
| P1.1–1.3 | OpenAI, Gemini, Anthropic, Ollama, agent khai báo bằng Python, prompt, memory, RAG, tool đọc và xác nhận thao tác ghi | [AI Framework](AI_FRAMEWORK.md) · [Tutor](custom_addons/tutor/__init__.py) |
| P1.4–1.6 | Workflow phân nhánh, chờ duyệt, lưu tiến độ, retry, phục hồi và báo cáo token, chi phí ước tính, lỗi | [Vận hành](OPERATIONS.md) |
| P2 · Terminal | Lệnh ceca, TUI, menu do addon đăng ký theo quyền, tổng quan, chat một lượt, danh sách workflow, thống kê và chủ đề học tập | [CLI](ceca_center/cli.py) · [TUI](ceca_center/tui.py) · [Menu mẫu](custom_addons/study/tui.py) |
| P2 · Thực thi và cấu hình | Bước External gọi agent hoặc adapter async, chống tạo run trùng bằng request ID, đối soát kết quả chưa rõ, cấu hình model và API key mã hóa theo tenant/workspace | [Terminal và secrets](TERMINAL.md) · [Flow mẫu](custom_addons/study_review/__init__.py) |

Hai roadmap trước dùng trùng mã P2.2 và P2.3. Cả nhóm terminal lẫn nhóm thực thi và cấu hình đều đã được triển khai.

## Bắt đầu phiên tiếp theo

Không chạy Docker, build hoặc test container trên máy phát triển này theo yêu cầu của người dùng. Chỉ kiểm tra tĩnh hoặc sử dụng máy staging riêng khi được phép.

**Ưu tiên mới nhất** — Tạm dừng phát triển giao diện, tập trung core CECA. P3.5.1–4 đã triển khai [constraints, fields_get, cache sau savepoint và Rule](ORM_SECURITY_AI.md), [depends_min, kiểm cú pháp migration và history](ADDONS.md#cli). Lượt kiểm tra mới nhất trên PostgreSQL riêng qua WSL đạt 64 test, 1 test Gradio chạy riêng cũng qua. Chưa cập nhật container đang phục vụ. Các mục giao diện dưới đây là lịch sử và backlog.

**P3.5.5–7 đã triển khai** — [Điều phối agent, ngân sách và đánh giá](AGENT_OPERATIONS.md). ai_base 1.3, workflow 1.2, study_review 1.2. Test PostgreSQL riêng trên WSL đạt 67 bài, 1 bài Gradio cần môi trường riêng. Chưa nâng cấp Docker đang chạy, chưa gọi model thật.

**P3.6.1–3** — [CLI host, backup, restore và deploy](VPS.md) đã triển khai. Kiểm thử Docker trên project mới, khôi phục PostgreSQL và volume sang project trống, từ chối ghi đè, thử nâng cấp kèm backup. Script tái lập ở [compose_smoke.py](tests/compose_smoke.py). Dùng image cache, không gọi model thật. Bộ test WSL qua 70 bài và 1 bài Gradio ở môi trường riêng. Không nâng cấp DB CECA đang phục vụ. Open WebUI dùng image Docker chính thức khóa v0.14.3-slim, không cần fork. Xem cảnh báo trong [OPEN_WEBUI.md](OPEN_WEBUI.md).

**Tiếp theo đề xuất P3.6.4–6** — Tách khóa mã hóa và credential, hỗ trợ xoay khóa có thử khôi phục. Báo cáo khoản giữ chỗ chưa có usage, đối soát chi phí và cảnh báo. Đo tải đồng thời, thời gian restore và ngưỡng tài nguyên trên VPS staging.

**Cập nhật P3.1** — Ưu tiên [Open WebUI Docker cô lập](OPEN_WEBUI.md) ở 3100, đã gỡ Gradio và test tương ứng. Dùng cả compose.yaml và compose.webui.yaml. Chỉ gateway giữ service key CECA. Chưa có ánh xạ từng người dùng, chọn agent hay xác minh model thật.


Đọc [skill của repo](.agents/skills/ceca-center-addon/SKILL.md) và [TERMINAL.md](TERMINAL.md) trước khi tiếp tục.

1. **P3.3 · Đã triển khai.** [RecordList và ConfirmForm](ceca_center/tui_views.py) dùng cho chủ đề và workflow. Tìm kiếm và phân trang ở backend, lọc trạng thái workflow, form một trường và xác nhận tạo chủ đề. Test terminal 48×18 với tiếng Việt, 日本語 và thu hồi quyền khi F5. CLI thuần liệt kê 17 addon.
2. **P3.1 · Chat tương tác.** Hiện mỗi câu hỏi độc lập và trả kết quả khi sinh xong. Thêm streaming, Markdown, hiển thị code, lịch sử nhiều lượt, chọn agent và hủy yêu cầu. Tái sử dụng [ChatGraph](ceca_center/addons/chat/graph.py), kiểm tra quyền nguồn và giải phóng lease khi hủy.
3. **P3.2 · Quản trị trên TUI.** Bổ sung quản lý addon, provider, model, cấu hình, workflow và job. Ưu tiên xem trạng thái và duyệt đúng revision. Thay đổi module vẫn cần quy trình dừng worker, backup và khởi động lại.
4. **Để sau** — Remote client qua HTTPS, củng cố ORM theo nhu cầu, triển khai VPS và đánh giá chất lượng AI.

## Kiểm chứng và lưu ý vận hành

- Lượt P4 gần nhất trên WSL với PostgreSQL 14 riêng, Python 3.12 và extra tui đạt **88/88 test**. Đã kiểm wheel ngoài checkout, cấu hình addon, rollback và cách ly persistence. TUI được suite kiểm bằng bàn phím giả lập. Xem chi tiết P4 ở cuối tài liệu.
- Chưa kiểm thử provider tính phí thật. Lượt P4 không chạy Docker hoặc deploy. Các kết quả Docker ở mục P3 là lịch sử.
- Để chạy lại trên Linux/WSL, dùng virtualenv và `python -m pip install -e '.[tui]'`. Đặt `AI_TEST_DATABASE_URL` trỏ PostgreSQL thử nghiệm riêng rồi chạy `python -m unittest discover -s tests`. Dùng `ceca addons list --json` để xem manifest mà không cần mở app.
- TUI cục bộ chỉ dành cho người vận hành tin cậy. Không chạy thêm `ceca worker` khi API đã có worker. Không ghi key vào repo. Sao lưu khóa chính riêng với PostgreSQL. Với volume cũ có cả user và database tên ai_center, giữ project Compose và đặt `CECA_DB_NAME=ai_center` trước khi khởi động.
- Khi run ở trạng thái `uncertain`, đối soát với dịch vụ ngoài trước khi reconcile. Không tự gửi lại. Timeout không cưỡng bức dừng được Python bị treo. Số liệu thiếu token hoặc đơn giá không được tính là chi phí bằng 0.

Cập nhật điểm dừng, kết quả kiểm thử và việc tiếp theo ở cuối mỗi đợt triển khai.

## P4.1–P4.3 · Triển khai hiện tại

P4.1 đã tách cấu hình nghiệp vụ khỏi settings.py. Manifest của ai_base, knowledge,
chat, feedback và datasets trỏ tới __settings__.py literal; core/settings.py ghép
Settings frozen dataclass. Giữ constructor, dataclasses.replace, tên AI_* và ẩn
secret khỏi repr. Hỗ trợ custom_addons không cần sửa core, metadata chủ sở hữu,
kiểu dữ liệu, giới hạn, URL, cặp tham số và path tương đối theo addon. Catalog đọc
mọi khai báo trên đĩa, không import addon hoặc truy cập DB. Xem hợp đồng trong ADDONS.md.

P4.2 đã chuyển reservation upload khỏi Store sang Uploads.reserve của knowledge.
KnowledgeRepository.enqueue gom queue, reservation, audit và provenance trong một
transaction. Hook registry.job(admit=..., receipt_fields=...) giữ core không biết
schema upload và không chạy lại admission khi replay. request_sources chuyển từ
migration nền sang repository knowledge. Bản cài core rỗng không tạo bảng nghiệp vụ
knowledge. Dùng nguyên bảng và dữ liệu cũ, không đổi tên hay tạo bảng song song.
Knowledge tăng từ 1.2 lên 1.3; register hỗ trợ cả cài mới và schema đã tồn tại.

P4.3 có core/architecture.py kiểm AST import tuyệt đối/tương đối, dependency trực
tiếp và core không import addon, chạy tự động trong test_addon_boundaries. Không
phân tích import động; registry và test import trong tiến trình sạch vẫn cần thiết.

Đã khôi phục .venv Windows bằng Python 3.12, cài requirements, extra Textual và
package editable; pip check và CLI được kiểm tra. Linux dùng môi trường riêng
/tmp/ceca-p4-20261221-venv, UV_PROJECT_ENVIRONMENT và uv run --no-project với Python
3.12. PostgreSQL 14 tạm ở /tmp/ceca-p4-20261221-pg, cổng loopback 55441, không dùng
DB đang phục vụ. Đã đọc source Odoo 19 modules/module.py và addons/base/models/res_config.py.

Kiểm chứng: toàn suite 88/88 qua trong 41.902 giây. Sau khi bổ sung kiểm tra nâng
knowledge 1.2 → 1.3 giữ nguyên request_sources/provenance, cả 6 test persistence
chạy lại đều qua. Bao gồm replay, conflict, sai tenant/owner/workspace/role, hết hạn,
rollback provenance, reservation đồng thời và receipt khi recover. Bốn test cấu
hình kiểm legacy env, custom addon không import code, secret repr, kiểu và giới hạn.
Đã sửa lỗi Registry.job đăng ký độc lập chưa có Store; test_modules 5/5 và full suite qua.

Wheel đã build lại và giải nén vào /tmp/ceca-p4-20261221-installed. Kiểm ngoài checkout
xác nhận đủ 5 declarations, templates, dataset contract hash, dataclasses.replace và
discovery custom addon. Kiểm AST, compileall và git diff --check qua. .venv Windows
đã cài package editable, pip check qua, ceca addons list --json liệt kê 17 addon.
Không chạy Docker, không reset Git, không gọi provider thật. Bộ kiểm AST chưa phân
tích import động; chưa deploy hoặc nâng cấp database đang phục vụ.
PostgreSQL thử nghiệm của đợt P4 đã dừng sau khi kiểm chứng; không xóa dữ liệu thử.

Dọn các file Linux còn sót trong .venv bị automatic approval review chặn (blocked by
policy); giữ nguyên các file đó. Python Windows, dependencies và CLI đã hoạt động.
