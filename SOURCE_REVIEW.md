# Đánh giá source và phạm vi refactor

Source gốc có nền tảng dùng lại được, nhưng chưa thể dùng nguyên trạng làm backend eBildung. FastAPI, kiểm tra quyền theo tenant/người dùng, tài liệu có phiên bản, Qdrant, hàng đợi và quy trình duyệt dataset đã có sẵn. Phần thiếu chính là tài khoản người dùng, Google login và luồng AI độc lập với Odoo.

## Các điểm xác định từ code gốc

| Phát hiện | Bằng chứng trong source gốc | Ảnh hưởng |
|---|---|---|
| Có xác thực API key và phân quyền, không phải hoàn toàn chưa có auth | `auth.py`, `delegation.py`, `routes/dependencies.py` | Phù hợp cầu nối Odoo; chưa có phiên đăng nhập người dùng, Google OIDC hay CSRF cho cookie |
| Composition root khởi tạo Inference/Execution/A2A cho mọi ứng dụng | `main.py`, `services/orchestration/execution.py` | Backend chung bị phụ thuộc classifier, Qwen/Codex và cấu hình Odoo |
| Readiness đòi model/budget/MCP | `routes/health.py` | Không dùng được một provider OpenAI-compatible độc lập mà thiếu các artifact Odoo |
| Chặn body dựa vào Content-Length | `middleware.py:guard` | Header không thay thế được việc đếm số byte thực sự nhận |
| Streaming phát câu trả lời đã xác nhận, không phải token gốc của model | `services/orchestration/streaming.py`, `execution.py` | Không đáp ứng trải nghiệm ghi trực tiếp từ stream của eBildung |
| Corpus đã có ACL, version, kiểm tra thu hồi quyền | `services/rag/documents.py`, `vector_store.py` | Nên tái sử dụng; không cần thay bằng vector store chỉ nằm trong RAM |
| Ngưỡng truy xuất từ khóa dài trả về rỗng; giới hạn corpus dùng chung | `Documents.retrieve`, `Documents.ingest` | Bất tiện cho prompt dài và nhiều tenant |
| Dataset hiện có phục vụ router/Odoo/Qwen | `finetune/data/router-synthetic-v1`, `services/tools/datasets.py` | Không thể coi đó là dataset đề thi đã kiểm chứng |
| Không có bộ regression tests trong cây source ban đầu | README và danh sách file | Khó xác nhận các thay đổi auth, quyền và streaming |

## Kết quả refactor

`ai_center.main:create_app` mặc định chạy runtime dùng chung. Composition Odoo chuyển sang `ai_center/integrations/odoo/app.py`, chỉ chạy khi đặt `AI_PROFILE=odoo`. Giữ module cũ phục vụ tích hợp và dữ liệu hiện có; chúng không được tự cấp quyền trong runtime mới.

Runtime mới tách identity, session, lớp kiểm tra request, model provider, hội thoại, API và đồ thị LangGraph. Provider được cấu hình/inject, không bắt buộc OpenAI, Codex hay Ollama. Các trường workspace công khai được ánh xạ sang dữ liệu scope cũ để giữ khả năng dùng lại kho tài liệu.

Google OIDC dùng Authlib. Tài khoản định danh bằng `sub`; email không quyết định vai trò hay tenant. Session lưu phía server và có thể thu hồi. Quyền lấy lại từ membership/API registry hiện tại; cookie writes yêu cầu Origin và CSRF token. Người dùng không tự gửi roles để đăng ký làm quản trị viên.

Đã bổ sung giới hạn body theo byte thực nhận, host/CORS allowlist, rate limit dùng chung trong SQLite, lease khi sinh nội dung, deadline và kiểm tra kết thúc SSE. Hội thoại có tenant/owner/workspace, idempotency, hạn lưu và xóa. Lỗi hoặc ngắt stream giữ trạng thái thất bại thay vì lưu câu trả lời thiếu như đã hoàn tất.

RAG giữ version/ACL của source gốc, hỗ trợ lexical hoặc hybrid Qdrant + embedding thật. Quyền được kiểm tra lại lúc truy xuất, phát delta và đọc lịch sử. Corpus có nguồn/giấy phép; manifest importer nạp Markdown qua API. Feedback và quyền đồng ý dùng cho huấn luyện tách khỏi lịch sử chat; bản export chờ duyệt, không tự trở thành dữ liệu huấn luyện.

## Repo tham khảo

Đã đọc README và các module app composition, embedding/RAG, vector store, rate limit của [fastapi-ai-starter](https://github.com/NotBeBarnon/fastapi-ai-starter). Tham khảo cách chia lớp app/provider/service và quản lý lifespan. Module embedding của repo này có fallback vector tổng hợp, vector store có chế độ chỉ nằm trong bộ nhớ, rate limiter có fallback theo từng process. Những chế độ đó phục vụ demo nhưng không chứng minh chất lượng RAG hoặc giới hạn chia sẻ giữa nhiều worker.

Runtime này dùng Authlib cho OIDC, provider adapter có SSE thật, SQLite/Qdrant để lưu dữ liệu. Không sao chép phần tự triển khai JWT hay đưa Kafka, WebSocket, admin UI vào khi chưa có nhu cầu cụ thể.

## Kiểm chứng và giới hạn

Bộ tests chạy graph LangGraph thật với model provider được thay bằng fixture, đồng thời kiểm tra provider SSE bằng HTTP mock. Có kiểm tra cô lập tenant/owner, phân vai, CSRF, session/key hết hạn hoặc bị thu hồi, callback OIDC lỗi state, role tự gửi, body sai Content-Length, rate limit chia sẻ, replay, lease, hủy stream, RAG, thu hồi quyền tài liệu và đồng ý dataset.

Chưa kiểm thử đăng nhập Google với OAuth project thật, model thật, chất lượng retrieval trên corpus giáo dục lớn, tải đồng thời hay triển khai hệ thống phân tán. Kiểm tra callback dùng claims đã được giả lập ở ranh giới Authlib; không thay cho kiểm thử Google Cloud. Không có lời bảo đảm chống mọi prompt injection; nội dung truy xuất được coi là dữ liệu và graph không cấp công cụ nghiệp vụ cho model.

Đây là backend dùng chung có giới hạn triển khai một node. PostgreSQL/Redis, resume checkpoint giữa chừng, PDF/DOCX/OCR, billing/quota theo gói và tích hợp Google login vào Office dialog còn cần phát triển theo yêu cầu sản phẩm. Bộ dữ liệu minh họa không phải dataset đề thi. Không thay dịch vụ eBildung đang chạy trong lần refactor source này.
