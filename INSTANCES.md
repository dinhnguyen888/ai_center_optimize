# Vận hành từng khách hàng trên VPS · P7.4–P7.6

Hướng dẫn dành cho CECA cài trực tiếp trên Linux với PostgreSQL. Tiếp nối [tạo dự án P7](P7.md). Các lệnh `ceca instance` hoạt động riêng với các lệnh [Compose](VPS.md). Chạy mỗi dự án bằng tài khoản dịch vụ và tiến trình riêng. Chỉ nạp addon tin cậy.

## 1. Phát hiện cấu hình trùng

```bash
ceca project init abc --port 8111 --dest /opt/ceca
ceca project init xyz --port 8112 --dest /opt/ceca
export CECA_CONFIG=/opt/ceca/ceca-abc/ceca.conf
peer=/opt/ceca/ceca-xyz/ceca.conf
```

Điền cấu hình riêng cho cả hai trước khi kiểm tra. Ví dụ rút gọn cho ABC

```ini
CECA_INSTANCE_ID=abc
CECA_HTTP_PORT=8111
AI_PUBLIC_URL=http://localhost:8111
AI_DATABASE_URL=host=127.0.0.1 port=5432 dbname=ceca_abc user=ceca_abc
AI_DATA_DIR=/var/lib/ceca/abc
AI_REGISTRY=/var/lib/ceca/abc/clients.json
AI_QDRANT_URL=http://127.0.0.1:6333
AI_QDRANT_COLLECTION=abc_documents
```

Với dự án cũ, thêm CECA_INSTANCE_ID và CECA_HTTP_PORT. Dùng tên bắt đầu bằng chữ thường, tối đa 63 ký tự gồm chữ thường ASCII, chữ số, dấu gạch ngang và gạch dưới. Tạo thư mục dữ liệu riêng chỉ cho tài khoản dịch vụ. Đặt khóa chính ngoài đó qua CECA_MASTER_KEY_FILE nếu dùng secret mã hóa. Cấu hình xác thực PostgreSQL riêng cho tài khoản chạy lệnh.

```bash
ceca instance check "$CECA_CONFIG" "$peer" --json
ceca config check --json
ceca instance serve --peer "$peer"
```

- `instance check` nhận ít nhất hai file. Nó chỉ đọc giá trị trong các file, không trộn biến môi trường của shell vào mọi khách hàng. Lệnh báo tên instance và trường trùng, không in mật khẩu, DSN hay khóa. Mã thoát 1 báo xung đột hoặc lỗi.
- Kiểm tra ID, cổng loopback, database theo host/cổng/tên, thư mục dữ liệu lồng nhau, registry, khóa chính và collection cùng endpoint Qdrant. localhost, 127.0.0.1 và ::1 được coi là cùng máy. Nhánh lexical không giữ chỗ collection. Tên khác nhau trỏ tới cùng máy qua DNS, proxy hoặc cấu hình PostgreSQL ngoài file có thể không được phát hiện.
- `serve` chạy Uvicorn một tiến trình trên 127.0.0.1 với CECA_HTTP_PORT. AI_PUBLIC_URL khai báo URL công khai, không quyết định cổng bind. Đặt reverse proxy và HTTPS cho truy cập từ ngoài. Kiểm tra `/health/ready` sau khởi động.
- `--peer` lặp được trên serve, backup, verify, upgrade và rollback. Các lệnh này xét cấu hình hiệu lực của instance chính, kể cả biến môi trường, và file tĩnh của từng peer. Không tự tìm khách hàng trên host. Dùng cấu hình đã kết xuất đầy đủ khi peer có override. Không cấp quyền đọc secret của doanh nghiệp khác chỉ để kiểm tra. Dùng file đối chiếu đã bỏ mật khẩu và giữ lại định danh tài nguyên.
- Đây là kiểm tra trước triển khai, không phải sandbox. Phân quyền PostgreSQL, Qdrant và filesystem vẫn phải thực hiện độc lập.

## 2. Backup và nâng cấp ngoại tuyến

Điều kiện áp dụng

- Đã khởi tạo CECA. Dùng một database riêng, kết nối trực tiếp một host, tên database tường minh và role có thể kết nối database bảo trì `postgres`. Cài `pg_dump` và `pg_restore` tương thích với server. Đường dẫn dữ liệu là đường dẫn tuyệt đối thực, không qua symlink. Registry nằm trong AI_DATA_DIR. Giữ cấu hình, khóa chính, wheel và mã addon ở ngoài và sao lưu chúng riêng.
- Dừng dịch vụ, worker, cron và các tiến trình ghi dữ liệu của đúng khách hàng trước. `--offline` xác nhận người vận hành đã dừng dịch vụ. Lệnh không tự dừng tiến trình. Có kiểm tra kết nối PostgreSQL và khóa bảo trì, nhưng không ngăn được client ngoài CECA kết nối lại. Không để service manager tự khởi động lại trong thời gian này.
- Lưu snapshot trong thư mục riêng có quyền truy cập hạn chế, ngoài dữ liệu đang chạy. Chuẩn bị đủ dung lượng cho dump, dữ liệu và bản khôi phục. Snapshot có thể chứa dữ liệu nghiệp vụ và thông tin xác thực, không tự mã hóa.

```bash
ceca addons status
ceca instance backup /srv/backup/abc/before-release --offline --peer "$peer"
ceca instance verify /srv/backup/abc/before-release
# Sau khi chọn wheel, mã addon và pin phiên bản đích
ceca config check --json
ceca addons plan
ceca instance upgrade /srv/backup/abc/before-migration --offline --peer "$peer"
ceca addons status
ceca addons history
```

Backup tạo thư mục mới chứa `database.dump`, bản sao `data/` và `manifest.json`. Manifest ghi instance, database, đường dẫn, phiên bản addon đang bật và checksum. Không ghi đè đích có sẵn. Verify kiểm tra định danh và SHA-256 ngoại tuyến. Checksum chỉ phát hiện thay đổi so với manifest. Chỉ khôi phục snapshot có xuất xứ tin cậy theo [cảnh báo pg_restore](https://www.postgresql.org/docs/14/app-pgrestore.html).

Upgrade tự tạo snapshot trước khi chạy lifecycle `upgrade` theo lựa chọn của database. Nếu migration lỗi, dừng tại đó, kiểm tra log và giữ snapshot. Không tự tải code hoặc tự chạy ngược migration. Có thể chọn một snapshot riêng trước khi thay code để dự phòng.

## 3. Rollback một khách hàng

1. Giữ dịch vụ dừng và xác nhận CECA_CONFIG, ID, database, registry, thư mục dữ liệu trùng với snapshot. Chọn lại đúng wheel, mã addon, cấu hình và khóa cũ. CLI đối chiếu phiên bản addon, không đối chiếu nội dung Git. Không dùng `addons upgrade` để ép hạ phiên bản.
2. Dùng chủ sở hữu database có quyền CREATEDB trong cửa sổ bảo trì. [PostgreSQL yêu cầu quyền phù hợp để đổi tên database](https://www.postgresql.org/docs/14/sql-alterdatabase.html). Thu hồi quyền nâng cao sau khi chạy. Lệnh dùng template0 và restore với no-owner, no-acl. Mô hình này dành cho database một chủ sở hữu. Cần phục hồi riêng các grant, thiết lập và locale đặc thù nếu có.

```bash
ceca instance verify /srv/backup/abc/before-release
ceca instance rollback /srv/backup/abc/before-release --offline --peer "$peer" --json
ceca addons status
```

3. CLI khôi phục vào database mới, kiểm tra danh sách addon và đổi tên trong giao dịch PostgreSQL. Thư mục dữ liệu được thay trên cùng filesystem. Kết quả `retained_database` và `retained_data` chỉ tới bản bị thay thế. Không tự xóa bản cũ. Nếu mất điện hoặc kết nối giữa các bước, giữ dịch vụ dừng, kiểm tra cả hai database và thư mục `.before-*` trước khi thao tác. PostgreSQL và filesystem không có giao dịch chung.
4. Qdrant và các hệ thống bên ngoài không nằm trong snapshot. Với kho vector, kiểm tra endpoint, model và collection, dùng `ceca --workspace sales vectors reindex` cho từng workspace cần khôi phục với tài khoản có quyền. Khởi động worker trong mạng nội bộ, kiểm tra `vectors status`, quyền và dữ liệu trước khi mở lại traffic. Lượt gọi hoặc thao tác đã thực hiện ở hệ thống ngoài không được hoàn tác khi phục hồi database.

## 4. Giới hạn provider theo doanh nghiệp

Ví dụ chỉ cho phép adapter Ollama, một model và một endpoint chat trong instance ABC

```ini
AI_ADDONS=abc_base,chat,provider_ollama
AI_CHAT_PROVIDER=ollama
AI_OLLAMA_URL=http://127.0.0.1:11434/v1
AI_OLLAMA_MODEL=approved-model
AI_ALLOWED_PROVIDERS=ollama
AI_ALLOWED_CHAT_URLS=http://127.0.0.1:11434/v1
AI_ALLOWED_CHAT_MODELS=approved-model
AI_RETRIEVAL_MODE=lexical
```

Thay tên model theo dịch vụ được duyệt. Để dùng Qdrant thay lexical, đặt AI_RETRIEVAL_MODE=qdrant và khai báo cả AI_EMBEDDING_PROVIDER_URL lẫn AI_ALLOWED_EMBEDDING_URLS. Nếu dùng adapter mặc định, tên trong danh sách là `chat.default` và cấu hình bằng AI_CHAT_PROVIDER_URL cùng AI_CHAT_PROVIDER_MODEL.

- Mỗi danh sách nhận các giá trị chính xác cách nhau bằng dấu phẩy. Không dùng wildcard hoặc giá trị rỗng. URL so sánh cả đường dẫn sau khi bỏ dấu / cuối. Khai báo URL tường minh cho adapter có sẵn khi bật giới hạn URL.
- Bỏ cả bốn biến giữ tương thích với triển khai cũ. Khi đặt AI_ALLOWED_PROVIDERS, mặc định chặn embedding cho tới khi cho phép tường minh. Giới hạn tên, endpoint và model chat là ba kiểm tra riêng. Đặt cả ba khi muốn ghim chặt.
- Kiểm tra `ceca config check --json` với cấu hình thực của doanh nghiệp. Addon provider ngoài danh sách, đích chat và tuyến dự phòng trong AI_AGENT_POLICIES có thể khiến cấu hình bị từ chối. Khi chạy, CECA còn kiểm tra tuyến agent, gọi thẳng catalog, model sau khi đọc workspace và adapter HTTP. Yêu cầu bị cấm trả 403 hoặc sự kiện failed nếu đã bắt đầu SSE.
- Chính sách ràng buộc các đường gọi qua CECA. Addon Python tự mở kết nối có thể đi ngoài cơ chế này. Giới hạn egress, quản lý khóa và rà mã addon riêng. Chính sách không cài Codex CLI/SDK hay tạo provider_codex.

## 5. Kiểm thử và đối chiếu

Chạy `python -m unittest discover -s tests -v` trong WSL. Dùng AI_TEST_DATABASE_URL cho test schema. Chỉ đặt AI_TEST_MAINTENANCE_URL trên cluster dành riêng cho test, cho phép tạo, đổi tên và xóa database thử. Test tạo hai database tên ngẫu nhiên, nâng phiên bản một bên, kiểm tra rollback, từ chối sai khách hàng, dữ liệu bị sửa và database còn kết nối. Bài HTTP dùng endpoint SSE mô phỏng cục bộ.

Tham khảo Odoo 19 ở [service/db.py](https://github.com/odoo/odoo/blob/19.0/odoo/service/db.py) cho manifest, dump và filestore, [cli/db.py](https://github.com/odoo/odoo/blob/19.0/odoo/cli/db.py) cho lệnh quản trị, [modules/loading.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/loading.py) cho nâng cấp module và [tools/config.py](https://github.com/odoo/odoo/blob/19.0/odoo/tools/config.py) cho cổng dịch vụ. Định dạng snapshot, kiểm tra peer và chính sách AI là thiết kế riêng của CECA.
