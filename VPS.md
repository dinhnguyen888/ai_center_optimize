# CECA trên VPS · P3.6

Tài liệu này dành cho Compose. Với cài đặt Python trực tiếp và nhiều khách hàng, đọc [quy trình vận hành instance P7](INSTANCES.md) trước khi sao lưu. Hai định dạng backup không hoán đổi cho nhau.

## Điều kiện và phạm vi

Dùng host tin cậy có Python 3.11+, Docker Engine và Compose v2 hỗ trợ --wait. Chạy tại thư mục repo. Bốn lệnh bên dưới dùng thư viện chuẩn Python trên host, không cấp Docker socket cho container. Nếu không cài entry point, thay ceca bằng python -m ceca_center.cli. Các lệnh dùng COMPOSE_PROJECT_NAME, COMPOSE_FILE, CECA_CONFIG và các biến của Compose. Đặt cùng project và bộ file cho mọi lần vận hành. Không chạy hai lệnh thay đổi cùng lúc.

### Cài mới

1. Nếu chưa có file cấu hình, sao chép ceca.conf.example thành ceca.conf và đặt POSTGRES_PASSWORD ngẫu nhiên trong .env riêng. Giới hạn quyền đọc file. UID 10001 của API cần đọc được ceca.conf gắn vào container. Xem [cấu hình P5](P5.md) để đặt endpoint embedding và lập lại chỉ mục Qdrant. Compose P5 chưa được kiểm thử Docker. Không ghi bí mật vào Git. Giữ AI_DATA_DIR=/var/lib/ai-center/generic. Cấu hình registry và provider. Cổng API mặc định 127.0.0.1:8002, đổi bằng CECA_API_PORT. Đặt reverse proxy HTTPS khi cần cung cấp API từ xa.
2. Chạy `ceca deploy`. Lệnh khởi động PostgreSQL, build API, đồng bộ addon qua CLI upgrade, chạy Compose và kiểm tra doctor. Nếu đã có bảng ai_modules, phải dùng `ceca deploy --backup-dir /srv/backups/ceca-before-002`. Chọn thư mục mới ngoài repo. Lệnh dừng API và backup trước khi build, có downtime. Với DB cũ dùng phương án backup riêng trước nếu chưa có ai_modules.
3. Với WebUI, cấp key theo [OPEN_WEBUI.md](OPEN_WEBUI.md) sau khi cài core. Trên Linux đặt `export COMPOSE_FILE=compose.yaml:compose.webui.yaml`, Windows PowerShell dùng `$env:COMPOSE_FILE='compose.yaml;compose.webui.yaml'`. Đặt cùng cấu hình cho mọi lệnh về sau. Không dùng chung volume giữa hai version WebUI.
4. Chạy `ceca doctor --json`. JSON chứa trạng thái container, PostgreSQL, bảng module, khóa worker, quyền ghi và dung lượng data, live, ready và đường tới gateway khi bật WebUI. Exit 1 nếu có mục false. Worker giữ khóa không chứng minh mọi job đang tiến triển. Ready chỉ kiểm tra cấu hình. Kiểm tra thêm bằng câu hỏi thử nếu được phép phát sinh chi phí.

Nếu nâng cấp lỗi, kiểm tra docker compose ps và logs. Không tự động ghi đè DB để rollback. API có thể đang dừng hoặc đang chạy nhưng chưa ready. Giữ bản code và cấu hình tương ứng để phục hồi sang project khác. Không dùng down -v trên dữ liệu thật.

## Sao lưu ngoại tuyến

```bash
docker compose stop api
ceca backup /srv/backups/ceca-001
docker compose start api
ceca doctor
```

Dừng mọi nguồn ghi khác, gồm CLI và worker độc lập. Lệnh từ chối API còn chạy hoặc database còn kết nối khác. Kiểm tra này chỉ phản ánh thời điểm bắt đầu. Không mở thêm kết nối đến khi xong. Đích phải là thư mục mới ngoài repo. pg_dump trong container db tạo database.dump định dạng custom. Một container API tạm dùng tar để đọc volume thành data.tar. manifest.json chứa phiên bản PostgreSQL, addon đã bật và SHA-256 hai file. Chỉ xem lần backup thành công khi lệnh hoàn tất và kiểm tra phục hồi định kỳ.

Backup có dữ liệu nhạy cảm, chưa mã hóa. Chỉ lưu vào đích riêng được bảo vệ và mã hóa, sao chép ra ngoài VPS. Hash phát hiện lỗi truyền, không xác thực người tạo. Giữ riêng cấu hình, source tương ứng, master key, webui.key, volume SQLite WebUI và chỉ mục ngoài như Qdrant. Không đổi master key trước khi phục hồi bí mật. Không đưa backup vào Docker build context.

## Phục hồi sang đích trống

Chỉ phục hồi backup đáng tin cậy. Với cùng source, ceca.conf, secret và role PostgreSQL tương thích, chọn project và cổng khác. Bắt đầu bằng core, không trỏ vào dịch vụ ngoài production khi thử khôi phục. DB có thể chứa job, token và session thật.

```bash
export COMPOSE_PROJECT_NAME=ceca-restore-test
export COMPOSE_FILE=compose.yaml
export CECA_API_PORT=18002
docker compose build api
docker compose up -d --wait db
ceca restore /srv/backups/ceca-001
# Kiểm tra job đang chờ và cấu hình trước khi bật worker
docker compose up -d --no-build --wait api
ceca doctor
```

Restore kiểm checksum, đường dẫn trong tar, phiên bản PostgreSQL và đích trống. pg_restore chạy một transaction, không áp dụng owner và ACL cũ. PostgreSQL và filesystem không cùng một transaction. Nếu giải nén lỗi sau khi DB đã commit, giữ hệ thống dừng và thử lại ở project trống khác. Sau khi kiểm tra quyền, file mẫu và lịch sử, mới chuyển lưu lượng.

## Kiểm thử tái lập

Chạy `python tests/compose_smoke.py` trên máy Docker thử nghiệm. Script dùng tên project ngẫu nhiên, cổng tự cấp, hai DB và volume mới. Nó cài addon study_review, tạo dữ liệu Tiếng Việt và 日本語, thử backup khi API còn mở, backup offline, restore sang đích mới, thử từ chối ghi đè, kiểm dữ liệu và dọn project thử nghiệm. Image nền và cache build có thể được dùng lại. Không thử gọi LLM thật hoặc backup WebUI.

Đối chiếu [Odoo 19 service/db.py](https://github.com/odoo/odoo/blob/19.0/odoo/service/db.py) về ghép DB và filestore, manifest và phục hồi. CECA dùng bộ ba file riêng, không đọc file backup Odoo.

