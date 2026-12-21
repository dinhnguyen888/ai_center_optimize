# CECA Center · Bàn giao ngày 21/12/2026

**Điểm dừng** — Đã triển khai nền tảng P1 và cả hai nhóm P2. P3 mới là đề xuất, chưa bắt đầu. Nhánh hiện tại là `refactor/modularize_entire_system`. Nhiều thay đổi của đợt refactor vẫn nằm trong working tree, gồm cả file mới chưa được Git theo dõi. Chạy `git status --short --untracked-files=all` trước khi sửa. Đừng reset hoặc clean vì có thể mất phần đã làm.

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

**Đề xuất làm P3.3 trước**, sau đó P3.1 và P3.2. Chưa có quyết định bắt đầu P3. Khi tiếp tục, đọc [skill của repo](.agents/skills/ceca-center-addon/SKILL.md) và [TERMINAL.md](TERMINAL.md).

1. **P3.3 · Component dùng chung.** Bắt đầu từ bảng chủ đề trong [study/tui.py](custom_addons/study/tui.py). Tách bảng tìm kiếm, lọc và phân trang khỏi [render_data](ceca_center/tui.py). Thử dùng lại cho workflow trước khi mở rộng sang form và hộp thoại xác nhận. Kiểm thử bàn phím, terminal hẹp, tiếng Việt, 日本語 và thu hồi quyền trong phiên. Giữ CLI thuần hoạt động khi thiếu Textual.
2. **P3.1 · Chat tương tác.** Hiện mỗi câu hỏi độc lập và trả kết quả khi sinh xong. Thêm streaming, Markdown, hiển thị code, lịch sử nhiều lượt, chọn agent và hủy yêu cầu. Tái sử dụng [ChatGraph](ceca_center/addons/chat/graph.py), kiểm tra quyền nguồn và giải phóng lease khi hủy.
3. **P3.2 · Quản trị trên TUI.** Bổ sung quản lý addon, provider, model, cấu hình, workflow và job. Ưu tiên xem trạng thái và duyệt đúng revision. Thay đổi module vẫn cần quy trình dừng worker, backup và khởi động lại.
4. **Để sau** — Remote client qua HTTPS, củng cố ORM theo nhu cầu, triển khai VPS và đánh giá chất lượng AI.

## Kiểm chứng và lưu ý vận hành

- Lần kiểm tra gần nhất trên WSL với PostgreSQL riêng và extra tui đạt **59/59 test**. Đã thử cài package, chạy ceca ngoài checkout, worker độc lập, cấu hình và khóa thử. TUI được kiểm thử bằng bàn phím giả lập. Skill hợp lệ, kiểm tra UTF-8 và git diff --check đã qua.
- Chưa kiểm thử provider tính phí thật. Docker Compose đã kiểm tra cấu hình, chưa build hoặc deploy vì Docker Engine đang tắt. PostgreSQL thử nghiệm của phiên đã dừng.
- Để chạy lại trên Linux/WSL, dùng virtualenv và `python -m pip install -e '.[tui]'`. Đặt `AI_TEST_DATABASE_URL` trỏ PostgreSQL thử nghiệm riêng rồi chạy `python -m unittest discover -s tests`. Dùng `ceca addons list --json` để xem manifest mà không cần mở app.
- TUI cục bộ chỉ dành cho người vận hành tin cậy. Không chạy thêm `ceca worker` khi API đã có worker. Không ghi key vào repo. Sao lưu khóa chính riêng với PostgreSQL. Với volume cũ có cả user và database tên ai_center, giữ project Compose và đặt `CECA_DB_NAME=ai_center` trước khi khởi động.
- Khi run ở trạng thái `uncertain`, đối soát với dịch vụ ngoài trước khi reconcile. Không tự gửi lại. Timeout không cưỡng bức dừng được Python bị treo. Số liệu thiếu token hoặc đơn giá không được tính là chi phí bằng 0.

Cập nhật điểm dừng, kết quả kiểm thử và việc tiếp theo ở cuối mỗi đợt triển khai.
