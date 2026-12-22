# CECA Center qua CLI

[Điều phối nhiều agent, định tuyến provider, hạn mức và đánh giá hồi quy](AGENT_OPERATIONS.md)

Xem [giao diện terminal](TERMINAL.md) để dùng lệnh ceca, quản lý model và khóa theo workspace. Từ workflow 1.1, giới hạn transaction bên dưới áp dụng cho bước đồng bộ. Gọi mạng phải dùng External tách khỏi transaction, có mã thao tác và bước đối soát riêng.

Dùng Linux hoặc WSL, profile generic, PostgreSQL và cùng cấu hình, mã nguồn, AI_DATA_DIR cho mọi tiến trình. CLI cục bộ chỉ dành cho người vận hành tin cậy có quyền trên VPS. Lệnh tạo app và đồng bộ addon như lúc khởi động. Không cấp tài khoản shell hay mật khẩu DB cho khách để chạy CLI.

## Chạy thử từ đầu

Theo [ADDONS.md](ADDONS.md), dừng API và worker, backup, kiểm tra `python -m ceca_center.modules status`. Cài `python -m ceca_center.modules install study_review` để thử mẫu. Trên production chỉ cài workflow và addon nghiệp vụ cần thiết. Nâng cấp bằng `python -m ceca_center.modules upgrade`. Kiểm tra ai_base 1.2. Không đổi phiên bản flow giữa chừng nếu chưa xử lý các run cũ.

Chạy một tiến trình duy nhất. Nếu đã chạy API có worker thì bỏ qua lệnh này. Lệnh giữ terminal mở, nhận SIGTERM hoặc Ctrl+C và không mở cổng HTTP.

```bash
python -m ceca_center.ops worker
```

Ở terminal thứ hai dùng hai key file được cấp qua ceca_center.clients. Cả hai cùng tenant, workspace default và khác subject. Chủ đề bài có role service_user. Người duyệt có workflow_approver. Bảo vệ key bằng quyền 0600.

```bash
owner() { python -m ceca_center.ops --key-file /secure/owner.key --workspace default "$@"; }
reviewer() { python -m ceca_center.ops --key-file /secure/reviewer.key --workspace default "$@"; }
echo '{"title":"日本語"}' | owner start study.propose
owner list
id='<id từ start>'
owner show "$id"
reviewer show "$id"
# Chỉ duyệt sau khi kiểm tra data và thấy state waiting, transitions 2
reviewer approve "$id" --revision 2
owner show "$id"
owner metrics --hours 24
```

Nếu từ chối dùng reject thay cho approve. Người duyệt cần ID do chủ run cung cấp, chỉ xem được khi waiting. Luôn dùng giá trị transitions vừa xem. Duyệt trùng hoặc sai revision bị chặn. Dữ liệu `{"title":"Bản nháp","draft":true}` kết thúc ngay sau start, không tạo topic. Mẫu không gọi model nên metrics có thể rỗng.

## P1.4 và P1.5 · Hợp đồng thực thi

Xem [study_review](custom_addons/study_review/__init__.py) và [engine](ceca_center/addons/workflow/__init__.py). Khai báo depends workflow và addon sở hữu model. Đăng ký Flow qua registry.ai.workflows.add. Đặt schema Pydantic, version và bước start. Handler đồng bộ nhận env, data, cập nhật dict JSON tối đa 64 KiB, trả tên bước tiếp theo hoặc None để kết thúc. Approval chỉ tới bước tiếp sau duyệt. Giới hạn 100 chuyển trạng thái. Dữ liệu trong ai_runs được lưu lâu dài, có thể hiển thị cho người duyệt. Chỉ lưu dữ liệu họ được phép đọc. Không lưu bí mật.

Worker nhận từng bước đến hạn bằng FOR UPDATE SKIP LOCKED, ghi lease rồi khóa hàng trong transaction thực thi. Mỗi lần chạy kiểm tra lại credential, chủ, workspace và role. Dùng ORM cùng thread và cùng store để thay đổi và checkpoint cùng commit hoặc rollback. Chỉ dùng bước ngắn với PostgreSQL. Không gọi dịch vụ ngoài, tự commit, mở thread hoặc ghi file trong handler. Nếu cần inference hoặc gửi email, tách thành job có khóa chống trùng và cơ chế đối soát.

Mặc định 30 giây mỗi bước, giới hạn từng SQL statement và kiểm tra thời gian trước khi lưu. Không thể cưỡng bức dừng vòng lặp Python. Khi tiến trình chết, khóa hàng tự giải phóng, worker nhận lại sau hạn lease. Thử tối đa 3 lần, chờ 2 rồi 4 giây. ServiceError dưới 500 dừng ngay. Xem error qua show. Sau khi khắc phục lỗi, chủ chạy `owner retry "$id"` để thử lại bước failed với credential hiện tại. Không tự retry thao tác bị reject. Hàng đợi requests cũ vẫn có chính sách riêng. Chưa hỗ trợ nhiều VPS.

Tham khảo [ir.cron Odoo 19](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_cron.py) về khóa, tiến độ và đếm lỗi, [ir.actions.server](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_actions.py) về chuỗi hành động. Bảng run, lease và duyệt theo revision thuộc CECA.

## P1.6 · Đọc báo cáo

metrics mặc định 24 giờ, tối đa 8760 giờ. service_user xem riêng mình. metrics_admin xem cả workspace được phép. Tổng hợp mỗi lần sinh trong ChatGraph theo provider, model và agent. Gồm số lượt, lỗi, độ trễ trung bình tính bằng ms, token vào và ra. Không tính phát lại lịch sử, embedding, các lần gọi provider ngoài graph hay thời gian truy xuất trước khi sinh.

Đặt AI_OPENAI_INPUT_USD_PER_M và AI_OPENAI_OUTPUT_USD_PER_M theo USD trên một triệu token. Đổi OPENAI thành GEMINI, OLLAMA, ANTHROPIC hoặc CHAT_DEFAULT tương ứng. Chi phí ước tính theo đơn giá lúc gọi, chưa trừ cache hoặc chiết khấu. OpenAI yêu cầu stream_options.include_usage. Các adapter còn lại đọc usage nếu có. unknown_usage đếm lượt thiếu token, unpriced đếm lượt chưa tính được giá. estimated_usd chỉ cộng phần có dữ liệu. Không dùng làm hóa đơn.

ai_generations không lưu prompt, câu trả lời, khóa hay chi tiết lỗi bên ngoài. Ghi thống kê theo khả năng, có thể thiếu nếu mất kết nối hoặc tiến trình chết. Chưa tự dọn ai_runs và ai_generations. Đặt quy định lưu trữ trước khi triển khai dữ liệu khách hàng.
