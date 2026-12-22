# Open WebUI trên Docker

## Phiên bản được khóa

Dùng image chính thức ghcr.io/open-webui/open-webui:v0.14.3-slim khóa theo digest trong compose.webui.yaml. Giữ nguyên volume webui-data. Không hạ phiên bản trên database đang dùng.

Mở [giao diện cục bộ](http://127.0.0.1:3100). Người đăng ký đầu tiên là quản trị viên. Chỉ dùng trên máy tin cậy, tạo tài khoản ngay sau khi khởi động. Không mở cổng ra LAN hoặc Internet. Đăng ký đại trà đã tắt.

## Dòng dữ liệu

    Trình duyệt → 127.0.0.1:3100 → webui-entry → webui
    webui → chat-gateway:8081 → api:8000 → PostgreSQL / provider

- WebUI chỉ ở mạng chat_ui nội bộ, bridge isolated. Nginx chuyển tiếp vào đúng webui:8080. API nằm ở chat_backend và mạng mặc định, PostgreSQL chỉ ở mạng mặc định. Không cấp Docker socket, thư mục source, key CECA hoặc credential PostgreSQL cho WebUI.
- WebUI giữ tài khoản, cấu hình, chat trong SQLite /app/backend/data/webui.db trên volume webui-data. Volume cũng có thể chứa tệp tải lên và khóa phiên. Backup volume này riêng khi WebUI đã dừng. Không dùng down -v khi nâng cấp. Xóa lịch sử ở WebUI không xóa bản ghi tương ứng của CECA hoặc của nhà cung cấp.
- GET /v1/models trả một bí danh ceca. POST /v1/chat/completions chỉ nhận văn bản, tối đa 24 tin, 64 KiB toàn request. Gateway tự tạo header, khóa, workspace và đích cố định. Không chuyển tiếp cookie, ID hội thoại, tools, RAG hoặc tham số provider tùy ý. CECA xử lý mỗi lượt như một yêu cầu mới kèm ngữ cảnh được gửi lại.
- Một instance dùng một danh tính service_user dành riêng cho một workspace. Người dùng WebUI chia sẻ quota và danh tính ở CECA. Không dùng chung instance cho khách hàng khác nhau. Trước khi hỗ trợ đa người dùng, cần ánh xạ danh tính có xác thực. Giao diện vẫn thấy nội dung người dùng nhập và câu trả lời. Cô lập mạng container không chặn lưu lượng của trình duyệt hoặc bảo vệ trước quản trị viên host.

## Triển khai mới

Dùng Docker Engine hỗ trợ bridge gateway_mode_ipv4=isolated và Compose v2. Thiết lập .env, runtime.env theo README với AI_ADDONS có chat, AI_ALLOWED_HOSTS có localhost, cấu hình provider thật và registry ở /var/lib/ai-center/generic/clients.json. Không đưa khóa provider vào WebUI. Tạo key một lần cho tenant và workspace riêng. Ví dụ Linux tại thư mục repo, dùng UID 10001 cho key nếu Docker chạy rootful.

```bash
docker compose up -d --build api
docker compose exec -T api python -m ceca_center.clients \
  --registry /var/lib/ai-center/generic/clients.json create \
  --tenant webui --subject webui-chat --roles service_user \
  --companies default --key-file /tmp/webui.key
docker compose cp api:/tmp/webui.key ./webui.key
sudo chown 10001:10001 webui.key
sudo chmod 600 webui.key
docker compose exec -T api python -c "from pathlib import Path; Path('/tmp/webui.key').unlink()"
docker compose -f compose.yaml -f compose.webui.yaml up -d --no-build
```

Windows Docker Desktop dùng ACL của host cho key. CECA_WEBUI_KEY_FILE cho phép đặt file ngoài repo. CECA_WEBUI_WORKSPACE phải khớp với --companies. Đừng ghi đè khóa đang dùng. Khi WebUI đã bật, luôn dùng cả hai file Compose để tránh mất mạng chat_backend khi tạo lại API. Khi nâng cấp, build api trước rồi tạo lại cả chat-gateway vì hai service dùng chung image.

## Kiểm tra

```bash
docker compose -f compose.yaml -f compose.webui.yaml ps
curl -fsS http://127.0.0.1:3100/health
docker compose -f compose.yaml -f compose.webui.yaml exec -T webui \
  curl -fsS http://chat-gateway:8081/v1/models
curl -fsS http://127.0.0.1:8002/health/ready
```

Health của WebUI chỉ cho biết giao diện đang chạy. Kiểm tra riêng provider và gửi thử một câu hỏi không nhạy cảm. Nếu CECA chưa có model, WebUI vẫn mở được nhưng không thể sinh câu trả lời. Không bật plugin hoặc mở thêm đường dẫn chỉ để xử lý lỗi cấu hình.

Tham khảo [mã cấu hình WebUI v0.14.3](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/config.py), [biến môi trường](https://docs.openwebui.com/reference/env-configuration/) và [Docker gateway modes](https://docs.docker.com/engine/network/port-publishing/).
