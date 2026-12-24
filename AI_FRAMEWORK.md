# CECA Center · Provider, agent và tool

[P8](P8.md) bổ sung `ReadAgent` cho câu hỏi cần tra cứu qua tool chỉ đọc. `Agent.prepare` vẫn dùng cho luồng cố định. Đăng ký tool trước agent. Provider hỗ trợ streaming cần thêm `choose_tool` khi phục vụ lượt đọc tự động.

[P7.6](INSTANCES.md#4-giới-hạn-provider-theo-doanh-nghiệp) bổ sung AI_ALLOWED_PROVIDERS, AI_ALLOWED_CHAT_MODELS, AI_ALLOWED_CHAT_URLS và AI_ALLOWED_EMBEDDING_URLS. Các giới hạn áp dụng theo instance. Chỉ chọn AI_CHAT_PROVIDER chưa đủ để khóa nhà cung cấp. Nếu bật giới hạn tên provider và dùng tìm kiếm vector, khai báo rõ endpoint embedding được phép.

[Điều phối nhiều agent, định tuyến provider, hạn mức và đánh giá hồi quy](AGENT_OPERATIONS.md)

Xem [TERMINAL.md](TERMINAL.md) để cấu hình model và khóa theo workspace thay cho giá trị mặc định trong môi trường, đăng ký TUI và gọi agent trong workflow.

Xem [vận hành bằng CLI](OPERATIONS.md) cho workflow, xử lý lỗi và đơn giá token.

Đọc cùng [vòng đời addon](ADDONS.md) và [ORM, quyền](ORM_SECURITY_AI.md). Mẫu chạy được nằm trong [tutor](custom_addons/tutor/__init__.py). Core cung cấp cơ chế dùng chung. Đặt quy trình khách hàng trong custom_addons.

## Nâng cấp từ ai_center

- Sao lưu theo ADDONS.md trước khi nâng cấp. Giữ tên project Compose và volume. Với volume PostgreSQL cũ có cả user và database tên ai_center, đặt `CECA_DB_NAME=ai_center` trong .env của Compose trước khi khởi động. Đổi biến môi trường không đổi tên database đã tạo. Cài mới mặc định dùng ceca_center.
- Đổi import Python, lệnh CLI thành `python -m ceca_center.modules`, ASGI thành `ceca_center.main:create_app --factory`. Cài lại package nếu dùng virtualenv. Đăng nhập lại sau khi đổi cookie.
- Giữ AI_*, /etc/ai-center, /var/lib/ai-center, volume ai-center-data và mã định dạng trao đổi v1 cũ. Nâng cấp ai_base 1.2 và chat 1.3 theo quy trình lifecycle trước khi mở lưu lượng. Kiểm tra lịch sử, quyền và tác vụ định kỳ.

## P1.1 · Chọn model

Ví dụ trên môi trường thử nghiệm, thay giá trị mẫu và giữ các addon đang cần trong AI_ADDONS.

```dotenv
AI_ADDONS=tutor,provider_openai
AI_CHAT_PROVIDER=openai
AI_OPENAI_MODEL=<model hỗ trợ chat streaming>
AI_OPENAI_API_KEY=<secret>
```

| AI_CHAT_PROVIDER | Addon | Tiền tố biến | Giao thức |
|---|---|---|---|
| openai | provider_openai | AI_OPENAI | [Chat Completions](https://platform.openai.com/docs/api-reference/chat/create) |
| ollama | provider_ollama | AI_OLLAMA | [OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility) |
| gemini | provider_gemini | AI_GEMINI | [OpenAI compatibility](https://ai.google.dev/gemini-api/docs/openai) |
| anthropic | provider_anthropic | AI_ANTHROPIC | [OpenAI compatibility](https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk) |

Thêm hậu tố _MODEL, _API_KEY và tùy chọn _URL (base URL). Mỗi addon đã bật cần cấu hình riêng, Ollama cục bộ có thể bỏ key. Trong Docker, localhost thuộc container. Dùng endpoint tin cậy, giữ bí mật ở server. Kiểm tra readiness rồi gửi một câu hỏi thử vì readiness chưa gọi model thật.

Mặc định chat.default dùng cấu hình chat hiện có. AI_CHAT_PROVIDER chọn đích cho chat.default. Agent có thể chỉ định provider riêng nếu manifest phụ thuộc addon tương ứng. Kiểm tra cả danh sách providers trong AI_AGENT_POLICIES vì nó có thể thay tuyến mặc định và cấu hình đích dự phòng. Embedding vẫn dùng cấu hình riêng. Bốn adapter dùng luồng SSE tương thích OpenAI, chưa bao phủ tính năng riêng của từng hãng.

Nếu doanh nghiệp chỉ cho phép Codex CLI hoặc SDK, CECA chưa có adapter tích hợp sẵn. Cần viết `custom_addons/provider_codex` phụ thuộc ai_base, đăng ký provider, model theo workspace và kiểm tra sức khỏe theo hợp đồng chat. Chỉ đặt `AI_CHAT_PROVIDER=codex` sau khi có addon và bật cùng chat. Đặt provider mặc định chưa khóa mọi đường gọi. Rà toàn bộ agent, chính sách định tuyến, addon được nạp, quyền ra mạng và chính sách embedding trước khi triển khai.

## P1.2 · Thêm agent

1. Khai báo depends gồm ai_base, chat và addon sở hữu dữ liệu. Đăng ký prompt qua registry.ai.prompt và tool trước register_agent.
2. Kế thừa AgentInput cho trường bổ sung. Trên Agent đặt _name duy nhất, prompt là khóa đã đăng ký, schema, role, provider, tools, memory và rag. Trong prepare(args, read), chỉ gọi tool đọc đã liệt kê, tối đa 8 lần. Code server chọn tool và thứ tự gọi.
3. Route có xác thực tạo registry.env(ctx, workspace), gọi registry.ai.call với kind agent và tên cố định. Không nhận tên capability hoặc URL từ client.
4. Với memory=True gửi lại conversation_id để tiếp tục đúng agent. Hội thoại đã gắn agent không dùng chung với chat thường. memory=False chặn tiếp tục bằng ID, lịch sử vẫn có thể được lưu. Chỉ bật rag khi đã cấu hình nguồn và kiểm tra quyền.

### Thử tutor

Dùng cùng danh tính có quyền trên workspace default. Gửi POST JSON lần lượt, thay ID bằng giá trị trả về.

| Đường dẫn | Body |
|---|---|
| /api/v1/study/default/topics | `{"title":"日本語"}` |
| /api/v1/tutor/default/ask | `{"topic_id":"<id>","question":"Cho ví dụ về trợ từ は"}` |
| /api/v1/tutor/default/ask | `{"topic_id":"<id>","conversation_id":"<conversation_id>","question":"Giải thích ví dụ trên"}` |
| /api/v1/tutor/default/rename | `{"arguments":{"topic_id":"<id>","title":"日本語入門"}}` |

## P1.3 · Xác nhận thao tác ghi

Đăng ký Tool(name, schema, handler, role, write=True, version="1") qua registry.ai.tools.add. Handler đồng bộ nhận env và args, dùng ORM để kiểm tra quyền bản ghi. Tool đọc chạy trong transaction chỉ đọc.

Lần gọi rename đầu trả tool, arguments, expires và confirmation. Hiển thị thay đổi cho người dùng. Chỉ khi người dùng đồng ý mới POST lại cùng đường dẫn với đúng hai trường arguments và confirmation. Không tự xác nhận, không đưa mã vào prompt hoặc log. API kiểm tra mã, ứng dụng giao diện chịu trách nhiệm lấy sự đồng ý. Chưa có giao diện duyệt riêng.

Mã dùng một lần trong 120 giây, gắn với người gọi, tenant, workspace, tool, phiên bản và dữ liệu chuẩn hóa. PostgreSQL lưu hash. Nếu gặp 409 hãy tạo bản xem trước mới và xin duyệt lại. Kiểm tra quyền ở cả hai bước. Tăng version khi đổi ý nghĩa thao tác. Chỉ ghi trong cùng transaction PostgreSQL để rollback cùng việc tiêu thụ mã và audit. Gửi email, gọi API ngoài hoặc ghi file cần cơ chế xử lý riêng.

## Đối chiếu Odoo 19

Tham khảo [registry model](https://github.com/odoo/odoo/blob/19.0/odoo/orm/model_classes.py), [điều phối server action](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_actions.py) và [quyền model](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_model.py). CECA áp dụng cách đăng ký theo addon và kiểm quyền khi chạy. Agent, adapter SSE và mã xác nhận là phần riêng của CECA.
