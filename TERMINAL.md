# CECA Center · CLI và TUI

Lệnh mới cho máy chạy trực tiếp nằm trong [hướng dẫn instance](INSTANCES.md). Dùng `ceca instance check` với ít nhất hai file, `ceca instance serve --peer /path/to/peer.conf` cho một tiến trình loopback. Nhóm `ceca instance backup|verify|upgrade|rollback` dùng snapshot riêng. Các lệnh Compose cũ giữ nguyên.

Trước khi khởi động, dùng `ceca config check` hoặc `ceca config check --json` trên Linux/WSL để [kiểm tra ngoại tuyến](P5.md#kiểm-tra-ngoại-tuyến). Lệnh này không cần khóa người dùng và không truy cập PostgreSQL. Các lệnh `config get/set/reset` vẫn cần quyền workspace.

Xem [P5](P5.md) cho `ceca --workspace sales vectors status` và `ceca --workspace sales vectors reindex`. Hai lệnh cần `document_admin`. Đặt `CECA_KEY_FILE` trong `ceca.conf` hoặc dùng `--key-file`.

## Cài trên Linux hoặc WSL

Trong virtualenv của checkout, chạy `python -m pip install -e '.[tui]'`. Nếu chỉ chạy script và worker, cài `python -m pip install -e .`. Dùng cùng profile generic, biến môi trường PostgreSQL, registry và AI_DATA_DIR như [hướng dẫn vận hành](OPERATIONS.md). Sao lưu, dừng API và worker trước khi nâng cấp. Một bản cài chỉ chạy một worker. TUI kết nối trực tiếp ứng dụng cục bộ, không tự khởi động worker hoặc mở HTTP.

```bash
ceca addons list --json
ceca addons status
ceca addons upgrade
# Trên bản thử nghiệm, cài mẫu nếu cần
ceca addons install study_review
export CECA_KEY_FILE=/secure/operator.key
export CECA_WORKSPACE=default
ceca
```

Trong Docker, rebuild image rồi dùng `docker compose exec api ceca --key-file /secure/operator.key` sau khi mount key vào đúng đường dẫn. Worker đã chạy trong API. Nếu triển khai không HTTP, chạy `ceca worker` trong tiến trình riêng và mở TUI ở terminal khác.

Chỉ cấp shell cho người vận hành tin cậy. Tài khoản OS có quyền truy cập cấu hình và DB có thể vượt qua lớp phân quyền ứng dụng. Chưa hỗ trợ TUI từ xa qua API. Mỗi lần CLI tạo app đều đồng bộ addon theo cấu hình hiện hành. Không dùng checkout khác phiên bản để quản lý cùng một database.

## Thao tác

- Mũi tên lên xuống chọn menu, Enter mở, Esc trở về danh sách, F5 tải lại màn hình, q thoát khi đang ở menu. Dùng terminal UTF-8, khuyến nghị từ 100 cột.
- `ceca chat` mở thẳng Chat. Mỗi câu gửi cho agent chat.answer độc lập, hiển thị sau khi sinh xong. Chưa giữ lịch sử nhiều lượt trong TUI.
- Tổng quan liệt kê addon đang nạp. Menu Workflow hiển thị các run của tôi. Thống kê lấy 24 giờ gần nhất. Khi bật study sẽ có Học tập / Chủ đề.
- `ceca workflow list`, `ceca jobs show ID`, `ceca workflow approve ID --revision 2`, `ceca metrics --hours 24 --json`. jobs là bí danh của workflow, không truy vấn hàng đợi requests cũ. Kết quả ops mặc định là JSON. Dùng giá trị transitions hiện tại cho revision.
- `ceca --version` xem bản core. `ceca project init abc --dest /opt/ceca/customers` tạo dự án `ceca-abc`. `ceca scaffold school` tạo addon trong thư mục ngoài duy nhất nếu có. Dùng `--dest` khi có nhiều thư mục. Xem [P7](P7.md).
- `ceca clients --help` quản lý danh tính cục bộ. CLI cũ vẫn dùng được.

## Bảng tương tác P3.3

Mở **Học tập / Chủ đề** hoặc **Workflow**. Bảng chiếm toàn màn hình để dùng được trên terminal hẹp. Esc trở về menu.

| Phím | Thao tác |
|---|---|
| F3 rồi Enter | Tìm theo tiêu đề chủ đề hoặc tên flow, ID, bước. Xóa nội dung rồi Enter để bỏ tìm kiếm. PostgreSQL hiểu % và _ là ký tự đại diện. |
| PageUp / PageDown | Chuyển trang, mỗi trang 15 dòng |
| F4 | Trong Workflow, chuyển lần lượt qua các trạng thái và quay về Tất cả |
| F5 | Nạp lại dữ liệu, kiểm tra lại quyền |
| F2 | Tạo chủ đề nếu có service_user. Nhập tối đa 200 ký tự, Enter xem lại rồi Enter xác nhận. Esc hủy. |

Ví dụ tích hợp [RecordList](ceca_center/tui_views.py) trong tui.py của addon:

```python
from ceca_center.tui_views import RecordList

def topics(env):
    def load(term, state, limit, offset):
        domain = [("title", "ilike", f"%{term}%")] if term else []
        return env["study.topic"].search(domain, limit=limit, offset=offset)
    return RecordList("Chủ đề", {"title": "Tên", "id": "ID"}, load)
```

Truy vấn thực thi ngoài luồng giao diện. Trả tối đa limit dòng theo thứ tự ổn định, gồm một dòng dự phòng để xác định còn trang tiếp. Chỉ hiển thị cột khai báo. Tùy chọn filters nhận tuple trạng thái, form nhận bộ ba nhãn, độ dài tối đa và hàm lưu đồng bộ. Hàm lưu phải tự kiểm quyền qua ORM hoặc service. Xem [ví dụ chủ đề](custom_addons/study/tui.py) và [lọc workflow](ceca_center/addons/workflow/tui.py).

## Hợp đồng addon TUI

Tạo tui.py hoặc tui/__init__.py bên cạnh manifest. Khai báo phụ thuộc sở hữu model và menu cha. Loader duyệt registry.plan theo thứ tự phụ thuộc khi mở TUI. CLI thuần và API không cần import Textual. Khởi động lại TUI sau khi đổi addon hoặc role để dựng lại danh sách. Quyền được kiểm tra lại mỗi lần mở action.

```python
def register_tui(ui):
    ui.menu("school.root", "Nhà trường", sequence=40)
    ui.menu("school.items", "Danh sách",
            lambda env: env["school.item"].search(limit=25),
            roles=("service_user",), parent="school.root")
```

ID duy nhất, cha đăng ký trước con. Nếu có roles thì cần ít nhất một role ở mỗi cấp. Thứ tự theo sequence rồi ID, nhánh trống không hiển thị. Menu trỏ tới callable đồng bộ nhận env, chạy trong thread riêng. Trả dict, list các dict để dựng bảng, đối tượng Textual Screen cho giao diện riêng, hoặc hàm async nhận một dòng nhập và trả văn bản. Không truy cập widget từ thread xử lý dữ liệu. Screen riêng phải tự kiểm tra quyền cho mọi thao tác, kể cả khi menu đã hiển thị. Chỉ dùng ORM và service đã kiểm quyền. Không nhận tên model, URL hay code từ nội dung LLM để dispatch.

Xem [mẫu study](custom_addons/study/tui.py), [chat](ceca_center/addons/chat/tui.py) và [registry](ceca_center/tui.py). Tham khảo Odoo 19 [cli/command.py](https://github.com/odoo/odoo/blob/19.0/odoo/cli/command.py) và [ir_ui_menu.py](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_ui_menu.py) về lệnh, menu cha, thứ tự và quyền nhóm. CECA lưu định nghĩa menu trong code Python.

## Cấu hình và bí mật

Các addon khai báo tham số thường qua registry.config.declare, bí mật qua registry.secrets.declare. Tên nên có tiền tố addon. Mỗi giá trị tách theo tenant và workspace. config_admin đổi model, secret_admin quản lý API key. Key dùng đăng nhập CECA khác key gọi provider.

Tạo khóa chính **một lần** trên máy tin cậy trong thư mục riêng, ngoài checkout. Không ghi đè khóa đang dùng. Cấp quyền đọc cho đúng user chạy ứng dụng. Mọi tiến trình truy cập dữ liệu phải dùng cùng khóa.

```bash
export CECA_MASTER_KEY_FILE=/secure/ceca-master.key
(umask 077; set -C; python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())' > "$CECA_MASTER_KEY_FILE")
echo '"your-model"' | ceca config set provider_openai.model
ceca config get provider_openai.model
ceca secret set provider_openai.api_key
ceca secret status provider_openai.api_key
```

set của config nhận JSON qua stdin. secret set nhập ẩn hoặc nhận chuỗi thô từ stdin được bảo vệ. Không truyền API key qua argv. Không có lệnh đọc lại giá trị bí mật. Các namespace khác gồm provider_gemini, provider_anthropic, provider_ollama và chat cho chat.default. Bật addon và đặt AI_CHAT_PROVIDER ở cấp deployment. URL chỉ do server cấu hình.

- Model ưu tiên AI_PARAM_PROVIDER_OPENAI__MODEL nếu có, sau đó giá trị workspace, cuối cùng AI_OPENAI_MODEL. Dùng config reset để xóa override. Khi biến AI_PARAM_* được đặt, CLI không cho đổi.
- Khóa workspace ưu tiên hơn khóa môi trường. secret delete xóa override và có thể làm hệ thống dùng lại key chung. Để tránh chia sẻ tài khoản tính phí, bỏ key chung. Readiness workspace_credentials chỉ xác nhận cơ chế đọc khóa, cần thử gọi thật theo workspace.
- Bảng ai_secrets lưu bản mã [Fernet](https://cryptography.io/en/latest/fernet/) có gắn phạm vi. Tách bản sao khóa chính khỏi backup PostgreSQL. Mất khóa sẽ mất khả năng giải mã. Chưa có lệnh xoay khóa chính tự động. Chỉ addon tin cậy được gọi resolve nội bộ, không trả giá trị vào giao diện, prompt, audit hay workflow.
- Tham khảo [ir_config_parameter.py](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_config_parameter.py). Phân tách workspace và lớp mã hóa là thiết kế riêng của CECA.

## Workflow gọi AI hoặc dịch vụ ngoài

Nâng cấp workflow 1.1. Với [study_review 1.1](custom_addons/study_review/__init__.py), cấu hình model trước khi thử. Lệnh sau có thể phát sinh phí.

```bash
echo '{"question":"Giải thích PostgreSQL"}' | ceca workflow start study.explain --request-id lesson-42
ceca workflow show ID
```

Cùng tenant, workspace, chủ và request ID sẽ trả lại run cũ khi flow, version và dữ liệu giống nhau. Dữ liệu thay đổi bị từ chối. Bỏ request ID sẽ tạo run mới. Dùng ID ổn định cho lần gửi lại.

Khai báo `External("chat.answer", ("question",), "answer")` cho agent gọi LLM qua ChatGraph. Thay bằng tên agent khác đã đăng ký và khai báo đúng depends. Chỉ gửi các trường trong inputs. Kết quả phải tuần tự hóa được thành JSON, tổng data tối đa 64 KiB. Nội dung này được lưu trong run và có thể hiện cho người duyệt.

Với dịch vụ ngoài, dùng `External(send, ("invoice_id",), "receipt", "done")`. Viết async def send(env, args, operation_id) trong addon, kiểm quyền đối tượng, chỉ gọi endpoint cố định tin cậy, đặt timeout, truyền operation_id làm khóa chống trùng nếu đích hỗ trợ. Không dùng dữ liệu từ model để chọn đích. Không tự retry, không ghi token hoặc phản hồi nhạy cảm vào kết quả.

Worker commit dispatching trước khi gọi mạng. Nếu tiến trình chết, mất phản hồi hoặc không lưu được kết quả, run chuyển uncertain ngay khi phát hiện lỗi hoặc sau khi hết lease. Không tự gửi lại. Kiểm tra phía dịch vụ bằng operation_id. Nếu đã xác nhận kết quả, chủ run cần thêm role workflow_reconcile để nhập kết quả thật qua stdin bằng `ceca workflow reconcile ID --revision N`. Kết quả sẽ được lưu như đầu ra bước. Nếu chưa rõ, giữ uncertain. Nếu chắc chắn chưa thực thi, quyết định tạo run mới sau khi rà soát các bước trước. Đây là cơ chế ngăn tự phát lại, không bảo đảm dịch vụ ngoài xử lý đúng một lần. Chưa có cơ chế tự dọn ai_run_keys.

Chạy kiểm thử bằng `python -m unittest discover -s tests` với AI_TEST_DATABASE_URL riêng và extra tui. Kiểm tra test_terminal, test_external_steps_and_reconciliation, test_workspace_credentials và test_workspace_provider_http.
