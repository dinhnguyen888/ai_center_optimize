# CECA Center · Phát triển và vận hành addon

[Provider, agent, tool và nâng cấp từ ai_center](AI_FRAMEWORK.md)

[CLI, workflow, job và báo cáo chi phí AI](OPERATIONS.md)

[CECA CLI và TUI · menu addon, cấu hình, API key và workflow gọi AI](TERMINAL.md)

Khi tạo model, phân quyền, agent, tool hoặc workflow, đọc [ORM, security và AI](ORM_SECURITY_AI.md). Mẫu đầy đủ nằm ở [study](custom_addons/study/__init__.py).

Áp dụng cho `AI_PROFILE=generic`. Mỗi bản cài chạy một tiến trình API, một worker nền trong tiến trình và một database PostgreSQL riêng. Các tenant của cùng bản cài dùng chung danh sách addon. Muốn hai khách chạy code khác nhau, tách hai bản cài và hai kho dữ liệu. Chỉ chạy addon Python đã được rà soát vì chúng có toàn quyền của tiến trình.

## Bản đồ mã nguồn

| Cần thay đổi | Điểm bắt đầu |
|---|---|
| Nghiệp vụ khách hàng | `custom_addons/<tên>/`, lấy `education` làm mẫu |
| Chức năng dùng chung | `ceca_center/addons/` |
| Đọc cấu hình và chọn profile | `ceca_center/settings.py`, `main.py` |
| Nạp addon và quản lý tài nguyên | `ceca_center/modules.py`, `core/app.py` |
| Xác thực, quyền, giới hạn | `runtime/boundary.py`, `routes/dependencies.py`, `auth.py` |
| Gọi model, kiểm tra trích dẫn, lưu lượt chat | `addons/chat/graph.py`, `addons/ai_base/provider.py`, `addons/chat/conversations.py` |
| PostgreSQL, hàng đợi và audit | `models/store.py`, `models/migrations.py`, `services/orchestration/` |
| Quan hệ, recordset, domain và computed | `core/orm.py`, `core/relations.py`, `custom_addons/study/` ở gốc repo |
| Cấu hình workspace và provider | `core/parameters.py`, `runtime.env.example` |

Các đường dẫn con trong bảng tính từ `ceca_center/`. `odoo_addons/` chạy ở máy chủ ERP. Profile tương thích `odoo` có app riêng, xem [ODOO.md](ODOO.md).

## Đối chiếu mã nguồn Odoo 19

- [module.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/module.py) đọc manifest bằng literal Python. CECA Center lấy tên kỹ thuật từ thư mục, đọc UTF-8 bằng `ast.literal_eval`. Đừng gọi hàm hoặc import trong manifest.
- [module_graph.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/module_graph.py) tổ chức quan hệ phụ thuộc. CECA Center duyệt theo thứ tự cấu hình và danh sách depends, nạp mỗi addon một lần. Tên trùng giữa hai thư mục, thiếu phụ thuộc, vòng lặp và addon được chọn có installable=False đều chặn khởi động.
- [loading.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/loading.py) và [migration.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/migration.py) là cơ sở cho các hook cài lần đầu và ba giai đoạn nâng cấp trong [lifecycle.py](ceca_center/core/lifecycle.py).
- [registry.py](https://github.com/odoo/odoo/blob/19.0/odoo/orm/registry.py) quản lý model theo database. Ở đây mỗi app có `app.state.addons` quản lý dịch vụ, tác vụ và vòng đời. `app.state.registry` vẫn dành cho danh tính.

## CLI

Chạy tại thư mục repo trên Linux hoặc WSL. Các lệnh thay đổi trạng thái dùng profile generic, AI_DATABASE_URL và AI_DATA_DIR của bản cài. Dừng API, đợi job xong và backup trước khi nâng cấp. Không sửa danh sách addon khi worker còn chạy.

| Lệnh sau `python -m ceca_center.modules` | Ý nghĩa |
|---|---|
| list | Liệt kê manifest, version và phụ thuộc trên đĩa |
| plan | Tính thứ tự từ AI_ADDONS, không truy vấn database |
| status | Nguồn cấu hình và phiên bản đã đồng bộ trong database |
| scaffold school | Tạo package mới trong custom_addons với model school.item, không ghi đè |
| install study study_grade | Thêm hai addon gốc, tự nạp phụ thuộc và đồng bộ schema |
| upgrade | Đồng bộ phiên bản toàn bộ addon đang chọn |
| uninstall study_grade | Tắt addon và phụ thuộc không còn cần, giữ dữ liệu |
| use-env | Đồng bộ lại từ AI_ADDONS rồi bỏ lựa chọn đã lưu trong database |

Lần install hoặc uninstall đầu tiên lấy AI_ADDONS làm danh sách gốc. CLI lưu danh sách mới trong ai_selection cùng giao dịch đồng bộ. Các lần khởi động sau ưu tiên danh sách này, kể cả danh sách rỗng. Nếu chỉ cài study_grade rồi gỡ nó, study có thể cũng bị tắt vì chỉ là phụ thuộc. Cài study làm addon gốc để giữ nó. Khi addon còn được yêu cầu, CLI từ chối gỡ. Thay đổi có hiệu lực trên API sau khi khởi động lại. CLI không xóa package Python, bảng hay cột.

Trên VPS, scaffold trong bản checkout, build lại image trước khi cài. Ví dụ khi đã dừng API và backup xong:

```bash
docker compose build api
docker compose run --rm api python -m ceca_center.modules install study study_grade
docker compose up -d api
docker compose exec api python -m ceca_center.modules status
```

## Kế thừa model

Xem [study_grade](custom_addons/study_grade/__init__.py) và [model_classes.py của Odoo 19](https://github.com/odoo/odoo/blob/19.0/odoo/orm/model_classes.py). Khai báo depends trực tiếp vào study. Registry ghép lớp theo app, lớp nạp cuối được gọi trước. super() gọi tiếp lớp trước đó. Dùng env["study.topic"].methods.prompt_title(id) để lấy hành vi đã ghép.

```python
from ceca_center.orm import Field, Model

class GradedTopic(Model):
    _inherit = "study.topic"
    grade = Field(int)

    def prompt_title(self, topic_id):
        title = super().prompt_title(topic_id)
        grade = self.records.read(topic_id)["grade"]
        return title if grade is None else f"{title} (lớp {grade})"

def register(app, registry):
    registry.model(GradedTopic)
```

Kiểu kế thừa này chỉ mở rộng model bảng thật. Cột mới phải chấp nhận NULL để giữ bản ghi cũ và cho phép tắt addon. ai_field_owners ghi nhận chủ cột và kiểu. Không khai báo lại field gốc, thay ACL, thay chính sách hoặc kế thừa view. Không có _inherits theo kiểu ủy quyền. Khi tắt addon, ORM ẩn field và bỏ method mở rộng, dữ liệu cột vẫn còn. Cần migration riêng nếu thay kiểu hoặc đổi tên. API nhận dữ liệu qua schema tường minh, nên thêm field không tự mở quyền ghi qua HTTP.

## Chọn tính năng

| AI_ADDONS | Thứ tự nạp |
|---|---|
| feedback,datasets (mặc định) | ai_base → knowledge → chat → feedback → datasets |
| chat | ai_base → knowledge → chat |
| education | prompts → education |
| education_hints | prompts → education → education_hints |
| study,education_hints | prompts → education → ai_base → knowledge → chat → study → education_hints |
| chat,education | ai_base → knowledge → chat → prompts → education |
| Chuỗi rỗng | Chỉ nền tảng, xác thực và kiểm tra sức khỏe |

Chat dùng knowledge để xác minh quyền với các nguồn trong lịch sử kể cả khi lượt mới tắt RAG. Để tắt một addon, bỏ cả các addon cần nó. Chờ hàng đợi trống trước khi tắt handler. Tác vụ còn lại có thể thất bại với unsupported_generic_job. Dữ liệu vẫn tồn tại, nhưng việc dọn định kỳ của addon đã tắt cũng dừng.

## Thêm nghiệp vụ

1. Tạo `custom_addons/school_review/__manifest__.py` với nội dung `{"name":"School review","version":"1.0","depends":["prompts"]}`. Thêm chat vào depends nếu tính năng cần API chat hoạt động.
2. Tạo `__init__.py` theo [education](custom_addons/education/__init__.py). Đặt route dưới `/api/v1/school_review/`. Lấy người gọi bằng Depends(context) và gọi require với role cùng workspace trước khi đọc dữ liệu. Với SQL luôn lọc tenant và kiểm tra chủ sở hữu hoặc quyền tài liệu.
3. Đăng ký dịch vụ bằng `registry.provide("school_review.render", fn)`. Bên dùng khai báo depends rồi lấy hàm qua `registry.service("school_review.render")` trong register. Trùng tên dịch vụ hoặc loại job sẽ chặn khởi động. Dùng tên route riêng và kiểm thử để tránh đè đường dẫn.
4. Đặt `AI_ADDONS=chat,school_review`. Chạy `python -m ceca_center.modules` để xem thứ tự. Lệnh này chỉ kiểm tra manifest. Chạy test ứng dụng để phát hiện import lỗi và lỗi đăng ký.
5. Khi dùng mẫu education, gọi GET `/api/v1/education/revision?workspace_id=default&topic=fractions` với Bearer key có service_user. Kết quả là trường question. Gửi question vào POST `/api/v1/chat` để nhận câu trả lời. Mẫu không tự gọi model.

### Vòng đời

Khi tạo app, ai_selection trong PostgreSQL được ưu tiên nếu CLI đã lưu cấu hình. Nếu chưa có, app đọc AI_ADDONS. Bảng ai_modules lưu tên, version, enabled và changed_at của lần đồng bộ thành công gần nhất. Mỗi lần tạo app đều đồng bộ, kể cả khi worker bị tắt. Tránh tạo hai app với cấu hình khác nhau trên cùng schema đang phục vụ khách.

| Tình huống | Thao tác khi khởi động |
|---|---|
| Chưa có trong ai_modules | pre_init_hook → register → post_init_hook |
| Cùng phiên bản hoặc bật lại | register, giữ dữ liệu |
| Tăng phiên bản | pre → register → post, sau khi tất cả addon đăng ký xong mới chạy end |
| Hạ phiên bản | Dừng và rollback |
| Bỏ khỏi danh sách sau khi giải phụ thuộc | enabled=false, giữ schema và version |

Hook cài đặt là tên hàm trong manifest, ví dụ `"post_init_hook": "seed_defaults"`. Export hàm `seed_defaults(db)` từ __init__.py của addon. Với database từ bản chưa có ai_modules, mọi addon đều được coi là cài lần đầu. Hook phải xử lý được bảng hoặc dữ liệu đã tồn tại.

### Nâng cấp từ 1.0 lên 1.2

1. Backup, dừng API cũ và bảo đảm không còn job cần addon sắp tắt. Đổi version trong manifest thành chuỗi "1.2". Dùng 2–5 thành phần số, giữ cách ghi nhất quán.
2. Cập nhật đường cài mới trong register để tạo schema mới nhất. Cài mới bỏ qua mọi script nâng cấp.
3. Đặt script trong `migrations/1.2/pre-10-column.py` dưới thư mục addon. Ví dụ cho bảng school_review đã tồn tại ở bản 1.0.

```python
def migrate(db, old_version):
    db.execute("ALTER TABLE school_review ADD COLUMN IF NOT EXISTS grade TEXT")
```

4. Dùng post-*.py khi cần dữ liệu sau đăng ký và end-*.py khi phụ thuộc addon khác. Mỗi giai đoạn chạy các thư mục version lớn hơn bản đang lưu và tối đa bằng bản đích, theo thứ tự số rồi tên file. old_version luôn là bản trước khi bắt đầu nâng cấp. Chạy thử cả cài trắng lẫn nâng từ bản cũ.
5. Chạy `docker compose run --rm api python -m ceca_center.modules plan` với image mới để kiểm tra thứ tự. Lệnh này không chạy migration. Khi API mới khởi động, kiểm tra `docker compose exec api python -m ceca_center.modules status` rồi kiểm tra /health/ready và API nghiệp vụ.

Đồng bộ addon dùng khóa giao dịch 19761202. Lỗi trong register, hook hay migration hủy thay đổi PostgreSQL của đợt đồng bộ. Schema nền của Store và Identity được tạo trước đó. Lifespan và worker chạy sau commit, lỗi ở đây không hoàn tác migration. Không commit thủ công, ghi file hay gọi dịch vụ ngoài trong migration. Nếu nâng cấp đã commit, cần khôi phục backup tương ứng hoặc viết bản sửa cao hơn.

### Mở rộng hành vi

[Odoo model_classes.py](https://github.com/odoo/odoo/blob/19.0/odoo/orm/model_classes.py) ghép các lớp qua _inherit. CECA Center áp dụng ý tưởng gọi tiếp hành vi cũ trên từng hàm dịch vụ. Xem [education](custom_addons/education/__init__.py) và [education_hints](custom_addons/education_hints/__init__.py).

```python
def register(app, registry):
    def add_hint(previous, topic):
        return previous(topic) + " Thêm một gợi ý cho mỗi câu hỏi."

    registry.extend("education.revision", add_hint)
```

Khai báo depends trực tiếp vào addon sở hữu dịch vụ. Nếu A rồi B cùng mở rộng, lời gọi đi qua B → A → hàm gốc. Đặt phụ thuộc vào A nếu B cần thứ tự này. Giữ chữ ký, kiểu trả về và cách await của hàm cũ. Với thao tác ghi, tránh gọi previous nhiều lần. Dùng registry.service để route đăng ký trước vẫn thấy extension nạp sau. Xem app.state.addons.extensions để truy nguồn. Mọi tenant dùng chung chuỗi này nên luôn kiểm tra quyền ở API.

`register(app, registry)` chạy đồng bộ một lần khi tạo app. Chỉ đăng ký và khởi tạo cấu trúc. Nếu cần mở kết nối riêng, khai báo ở cấp module như sau.

```python
from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app):
    async with open_client() as client:  # hàm do addon cung cấp
        app.state.school_client = client
        yield
```

Lifespan mở theo thứ tự phụ thuộc. Worker bắt đầu sau cùng và dừng trước khi đóng các lifespan theo thứ tự ngược. Nếu một addon mở lỗi, các lifespan đã mở vẫn được đóng. Bộ nhớ cấp module Python có thể được dùng lại giữa nhiều app, tránh lưu danh tính hoặc dữ liệu khách tại đó.

### Tác vụ và dữ liệu

Xem handler ingest trong [knowledge](ceca_center/addons/knowledge/__init__.py). Dùng `registry.job(kind, handler, cleanup)`. Handler đồng bộ nhận job, payload, ctx và trả dict có thể chuyển thành JSON. Cleanup nhận job kể cả khi lỗi. Worker kiểm tra lại tenant, người gọi, công ty và role cơ bản. Handler tự kiểm tra quyền đặc thù. Đừng tự động gọi lại thao tác ghi bên ngoài khi chưa rõ kết quả lần trước.

Dùng `with app.state.store.connect() as db` cho giao dịch ngắn, truyền giá trị riêng qua %s. Thoát bình thường sẽ commit, có exception sẽ rollback. Trong lifespan generic, pool mở theo nhu cầu, tối đa AI_DB_POOL_SIZE kết nối mỗi app (mặc định 8, phạm vi 1–64). Chờ tối đa 5 giây để mượn kết nối. Trước lifespan và ở CLI, Store kết nối trực tiếp. Tránh giữ kết nối lúc chờ AI. Khóa giao dịch 19761201 tuần tự hóa một số thao tác ghi. Tìm kiếm dùng tsvector simple và GIN.

Theo ý tưởng savepoint trong [sql_db.py](https://github.com/odoo/odoo/blob/19.0/odoo/sql_db.py), dùng `with store.atomic() as db` để gom nhiều hàm đồng bộ trên cùng thread vào một giao dịch. Các lệnh store.connect bên trong dùng chung kết nối. atomic lồng tạo savepoint. Bắt lỗi bên ngoài khối con để tiếp tục khối cha. Không await hoặc chuyển thread trong atomic. Từ route async hãy chuyển toàn bộ hàm đồng bộ sang run_in_threadpool một lần.

## Cài mới trên VPS

Theo [README](README.md#deployment-and-checks) để tạo .env và runtime.env. Giữ quyền file 0600. Điền tên miền, allowed hosts, provider URL và model, chọn AI_ADDONS. Compose cấp mật khẩu cho db và API. Database không mở cổng ra host. Nếu chạy Python trực tiếp, đặt AI_DATABASE_URL và dùng tài khoản riêng có quyền tạo bảng. Profile Odoo dùng Codex cần cơ chế đăng nhập PostgreSQL cho tiến trình MCP như .pgpass quyền 0600.

```bash
docker compose config --quiet
docker compose up -d --build
docker compose exec api python -m ceca_center.modules
curl -fsS http://127.0.0.1:8002/health/ready
```

Đặt HTTPS reverse proxy phía trước cổng loopback, tắt buffering cho SSE. Ready chỉ kiểm tra cấu hình provider. Thử một câu hỏi thật trước khi mở dịch vụ. Khi sửa addon cần build lại image. Đổi .env không đổi mật khẩu của database đã khởi tạo.

## Dữ liệu và khôi phục

Đây là bản cài PostgreSQL mới. Không tự chuyển file SQLite. Nếu đang có khách thật, giữ phiên bản cũ, dừng ghi và sao lưu cả thư mục dữ liệu trước khi thử ở môi trường riêng. Cần kế hoạch nhập và đối soát riêng trước khi chuyển khách sang bản này.

Trước nâng cấp, dừng API, sao lưu volume ai-center-data (khóa, corpus, upload, audit), file cấu hình và tạo dump bằng `docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > backup.dump` trên Linux. Giữ bản sao mã nguồn và addon tương ứng. Kiểm tra phục hồi bằng pg_restore vào database trống riêng cùng bản sao volume với đúng đường dẫn. Kiểm tra quyền, lịch sử chat và tài liệu trước khi chuyển lưu lượng. Nếu dùng Qdrant cần sao lưu hoặc dựng lại chỉ mục tương ứng. Không dùng down -v để nâng cấp.
