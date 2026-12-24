# CECA Center · Phát triển và vận hành addon

[Provider, agent, tool và nâng cấp từ ai_center](AI_FRAMEWORK.md)

[CLI, workflow, job và báo cáo chi phí AI](OPERATIONS.md)

[CECA CLI và TUI · menu addon, cấu hình, API key và workflow gọi AI](TERMINAL.md)

Khi tạo model, phân quyền, agent, tool hoặc workflow, đọc [ORM, security và AI](ORM_SECURITY_AI.md). Mẫu đầy đủ nằm ở [study](custom_addons/study/__init__.py).

Áp dụng cho `AI_PROFILE=generic`. Mỗi bản cài chạy một tiến trình API, một worker nền trong tiến trình và một database PostgreSQL riêng. Các tenant của cùng bản cài dùng chung danh sách addon. Muốn hai khách chạy code khác nhau, tách hai bản cài và hai kho dữ liệu. Chỉ chạy addon Python đã được rà soát vì chúng có toàn quyền của tiến trình.

## Chuẩn thư mục và SQL

Xem [P5](P5.md) để cấu hình dịch vụ qua `ceca.conf`. File `__settings__.py` khai báo kiểu và giới hạn cho lập trình viên tạo addon. Người triển khai không cần sửa file này. Model tiếp tục dùng `ceca_center.orm` với SQLAlchemy 2.0 bên dưới.

CECA chạy trong một ứng dụng Python. Core nạp addon, tạo môi trường theo từng yêu cầu và quản lý giao dịch PostgreSQL. Addon dùng chung nằm trong `ceca_center/addons/`. Mỗi đặc thù doanh nghiệp nằm trong `custom_addons/` và khai báo phụ thuộc trực tiếp ở manifest.

Từ P6.2–P6.4, [rag_benchmark](custom_addons/rag_benchmark/__init__.py) minh họa đăng ký bộ đánh giá qua `registry.ai.evaluations.add`. Addon này chỉ bật khi cần, không tự nạp dữ liệu. [Hướng dẫn P6](P6.md) mô tả ngưỡng Qdrant, nguồn kế thừa và kiểm tra quyền trong luồng chat.

Chạy `ceca scaffold school` để tạo ba file đầu. Chỉ thêm phần còn lại khi có chức năng tương ứng. Xem [P7](P7.md) để nạp repo ngoài qua AI_ADDONS_PATH, tạo dự án mới và khai báo core_min, core_max_exclusive, depends_min và depends_max_exclusive.

```text
custom_addons/school/
    __manifest__.py     tên, phiên bản, depends
    __init__.py         đăng ký model, dịch vụ và giao diện
    models.py           model ORM, ACL, quy tắc bản ghi
    schemas.py          dữ liệu đầu vào và đầu ra
    service.py          nghiệp vụ dùng chung cho API, CLI, TUI và agent
    routes.py           chuyển HTTP thành lời gọi nghiệp vụ
    tui.py              menu và thao tác terminal
    __settings__.py     khai báo cấu hình riêng của addon
    persistence.py      truy vấn PostgreSQL đặc thù
    migrations/         thay đổi dữ liệu và schema theo phiên bản
```

Khi số truy vấn tăng, thay `persistence.py` bằng một package chia theo nghiệp vụ như [knowledge](ceca_center/addons/knowledge/persistence/). Tránh tạo cả hai cùng tên. Các addon nhỏ hiện có có thể giữ khai báo Python trong file đăng ký. Khi mở rộng, tách phần có trách nhiệm riêng.

| Nhu cầu | Điểm đặt code |
|---|---|
| CRUD thông thường | Khai báo qua `ceca_center.orm`, gọi `registry.env(ctx, workspace)[model]` để giữ quyền theo request. |
| Hiển thị dữ liệu bảng cũ | Dùng `_view` trong `models.py` hoặc `models/`. Xem [knowledge.document](ceca_center/addons/knowledge/models.py) để kết hợp tenant, workspace và grant. |
| Khóa hàng, chống ghi trùng, tìm kiếm toàn văn, báo cáo tổng hợp | Viết hàm có tên nghiệp vụ trong persistence của addon sở hữu dữ liệu. Truyền tham số riêng cho driver. Kiểm tra vai trò và phạm vi dữ liệu vì SQL trực tiếp không tự áp dụng ACL ORM. |
| Khởi tạo bảng hoặc thay đổi cấu trúc | Dùng `schema.py`, persistence hoặc migration theo phiên bản. Tách schema dữ liệu khỏi `schemas.py` của Pydantic. |
| Hàng đợi, audit, phiên đăng nhập, vòng đời addon | Dùng Store, Identity, lifecycle và các API core hiện có. Không đưa bảng nghiệp vụ của addon vào core. |

Ví dụ nạp tài liệu đi từ [routes.py](ceca_center/addons/knowledge/routes.py) qua [service.py](ceca_center/addons/knowledge/service.py). Hàm `enqueue` mở `store.atomic()`. Queue giữ upload và ghi audit, sau đó addon lưu nguồn với cùng kết nối. Lỗi ở bước cuối phải rollback cả ba. Phần gọi mạng và đọc ghi file nằm ngoài giao dịch này. Chat lấy thông tin nguồn qua model tài liệu có kiểm tra quyền. Không đọc trực tiếp bảng của addon khác từ route hoặc agent.

### Kiểm tra trước khi bàn giao

```sh
python -m ceca_center.core.architecture
python -m unittest discover -s tests -p 'test_sql_boundaries.py'
# Linux, AI_TEST_DATABASE_URL trỏ tới PostgreSQL thử nghiệm riêng
python -m unittest discover -s tests -p 'test_knowledge_scope.py'
```

Bộ kiểm tra AST báo file và dòng khi phát hiện import sai phụ thuộc, lời gọi execute hoặc chuỗi SQL thông dụng sai chỗ. Nó không thể chứng minh quyền truy cập hay phát hiện mọi đoạn SQL ghép động. Test tích hợp tự tạo schema riêng và bỏ qua khi thiếu biến môi trường. Luôn kiểm tra cả người dùng khác, workspace khác và thu hồi quyền.

## Bản đồ mã nguồn

| Cần thay đổi | Điểm bắt đầu |
|---|---|
| Nghiệp vụ khách hàng | `custom_addons/<tên>/`, lấy `education` làm mẫu |
| Chức năng dùng chung | `ceca_center/addons/` |
| Đọc cấu hình và chọn profile | `ceca_center/settings.py`, `main.py` |
| Nạp addon và quản lý tài nguyên | `modules.py`, `core/lifecycle.py`, `core/app.py` |
| Xác thực, quyền, giới hạn | `runtime/boundary.py`, `routes/dependencies.py`, `auth.py` |
| Gọi model, kiểm tra trích dẫn, lưu lượt chat | `addons/chat/graph.py`, `addons/ai_base/provider.py`, `addons/chat/conversations.py` |
| PostgreSQL, hàng đợi và audit | `models/store.py`, `models/migrations.py`, `core/orchestration/` |
| Quan hệ, recordset, domain và computed | `core/orm.py`, `core/relations.py`, `custom_addons/study/` ở gốc repo |
| Cấu hình workspace và provider | `core/parameters.py`, `ceca.conf.example` |

Các đường dẫn con trong bảng tính từ `ceca_center/`. CECA chỉ chạy profile `generic`. Đặt nghiệp vụ khách hàng trong `custom_addons/`.

## Phạm vi addon

| Chức năng | Mã nguồn và phụ thuộc |
|---|---|
| Hàng đợi, audit và luồng sự kiện | `core/orchestration/` chạy handler do addon đăng ký. Core không import addon cụ thể. |
| Tài liệu, upload, embedding, tìm kiếm và Qdrant | `addons/knowledge/` quản lý tài liệu và quyền. `addons/embedding/` tạo vector. `addons/vector_qdrant/` quản lý collection và truy vấn. Chat và datasets khai báo phụ thuộc knowledge. |
| Duyệt Excel, kiểm tra quyết định và phát hành dataset | `addons/datasets/routes.py`, `review.py`, `decision.py`, `tool_schemas.py` và `templates/`. Hàm cleanup dọn cả mẫu hết hạn. |
| Che khóa, mật khẩu và email | `core/redaction.py` dùng chung cho feedback và datasets. Feedback hoạt động độc lập với datasets. |
| Gọi model | `addons/ai_base/` và `addons/provider_*/`. Cấu hình Ollama qua provider_ollama và AI_OLLAMA_URL. |

### Nâng cấp từ cây services cũ

- Cập nhật script nhập Markdown sang `python -m ceca_center.addons.knowledge.import_knowledge`. Các tham số giữ nguyên.
- Đã bỏ adapter suy luận Qwen cũ. Chọn provider và model theo [AI Framework](AI_FRAMEWORK.md). Không dùng AI_MODEL_DIGEST, AI_PROMPT_BUDGET hay AI_ROUTER_MODEL để cấu hình provider.
- AI_PROMPTS_DIR vẫn có thể chỉ tới thư mục chứa common.txt và qwen.txt. Mặc định dùng templates của datasets. Contract hash bảo vệ prompt, schema quyết định và công cụ trong các bản xuất review.
- Không cần di chuyển bảng. Không bật datasets chỉ để dùng feedback. Kiểm tra độc lập bằng `python -m unittest discover -s tests -p test_addon_boundaries.py`.

## Đối chiếu mã nguồn Odoo 19

- [module.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/module.py) đọc manifest bằng literal Python. CECA Center lấy tên kỹ thuật từ thư mục, đọc UTF-8 bằng `ast.literal_eval`. Đừng gọi hàm hoặc import trong manifest.
- [module_graph.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/module_graph.py) tổ chức quan hệ phụ thuộc. CECA Center duyệt theo thứ tự cấu hình và danh sách depends, nạp mỗi addon một lần. Tên trùng giữa hai thư mục, thiếu phụ thuộc, vòng lặp và addon được chọn có installable=False đều chặn khởi động.
- [loading.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/loading.py) và [migration.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/migration.py) là cơ sở cho các hook cài lần đầu và ba giai đoạn nâng cấp trong [lifecycle.py](ceca_center/core/lifecycle.py).
- [registry.py](https://github.com/odoo/odoo/blob/19.0/odoo/orm/registry.py) quản lý model theo database. Ở đây mỗi app có `app.state.addons` quản lý dịch vụ, tác vụ và vòng đời. `app.state.registry` vẫn dành cho danh tính.

## CLI

### Kiểm tra phiên bản và lịch sử migration · P3.5.3

Trong __manifest__.py có thể khai báo `"depends": ["chat"], "depends_min": {"chat": "1.3"}`. Mỗi khóa depends_min phải là phụ thuộc trực tiếp. Resolver so sánh phiên bản source theo số, ví dụ 1.10 cao hơn 1.9. Không tự tải hoặc cập nhật code. Chạy `ceca addons plan` để kiểm tra cấu hình môi trường và `ceca addons status` để xem lựa chọn thực tế trong DB.

Khi đồng bộ, CECA chuẩn bị danh sách script và kiểm cú pháp Python của các migration cần chạy cho toàn bộ plan trước khi gọi hook hoặc chạy script đầu tiên. Sau đó chạy pre và post theo thứ tự phụ thuộc, finalize quan hệ rồi chạy end. Không thực hiện I/O bên ngoài ở cấp import hoặc trong migration vì PostgreSQL không thể rollback các thao tác đó.

`ceca addons history --json` đọc tối đa 100 dòng mới nhất theo thứ tự ID giảm dần từ ai_migration_history. Mỗi dòng gồm addon, phiên bản trước nâng cấp, thư mục version của script, tên file và thời gian chạy. Lịch sử commit cùng thay đổi schema và phiên bản. Nếu end lỗi, các bản ghi của lần nâng cấp đó cũng rollback. Không phục dựng các lần chạy trước khi có bảng này. Không dùng lịch sử để đánh giá các lần nâng cấp thất bại.

Tham khảo [loading.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/loading.py) và [migration.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/migration.py) của Odoo 19. depends_min và history là phần riêng của CECA.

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

Theo [README](README.md#deployment-and-checks) để tạo .env và ceca.conf. Giữ quyền file 0600. Điền tên miền, allowed hosts, provider URL và model, chọn AI_ADDONS. Compose cấp mật khẩu cho db và API. Database không mở cổng ra host. Nếu chạy Python trực tiếp, đặt AI_DATABASE_URL và dùng tài khoản riêng có quyền tạo bảng.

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

## Kiểm tra phụ thuộc tĩnh

Chạy `python -m ceca_center.core.architecture` để kiểm tra import tuyệt đối và tương đối giữa addon so với depends trực tiếp; core không được import addon. Công cụ chỉ đọc AST và manifest, không thực thi addon. Import động và tra cứu dịch vụ lúc chạy vẫn cần kiểm thử registry và tiến trình sạch.

## Cấu hình triển khai do addon khai báo · P4.1

`settings.py` chỉ khai báo hạ tầng trong `CoreSettings`. Manifest addon khai báo
`"settings": "__settings__.py"`; file này là literal Python, đọc bằng `ast.literal_eval`,
không được import, gọi hàm hoặc chứa mã thực thi. Bộ ghép ở `core/settings.py` đọc
các khai báo của cả addon chuẩn và `custom_addons` mà không import package addon.

```python
{'fields': {
    'school_title': {'type': 'str', 'default': 'Ôn tập 日本語'},
    'school_limit': {'type': 'int', 'default': 20, 'min': 1, 'max': 100},
    'school_api_key': {'type': 'str', 'default': '', 'secret': True},
}}
```

Các kiểu gồm `str`, `int`, `bool`, `path`. Path có `relative=True` được tính từ thư mục
addon; datasets dùng cách này cho templates trong wheel. `url='origin'` yêu cầu HTTPS
hoặc loopback HTTP, `url='service'` cho phép HTTP nội bộ. Cả hai cấm userinfo, query và
fragment. `paired` là danh sách cặp tên trường phải cùng được đặt hoặc cùng để trống;
P5 kiểm tra cấu hình Qdrant và embedding trong `ceca_center/config.py`. Tên trường phải duy nhất trên toàn bản
cài, không được đè core; addon mới nên dùng tiền tố tên addon. Metadata dataclass ghi
addon sở hữu mỗi trường.

Giữ nguyên `Settings(...)`, `dataclasses.replace`, các giá trị mặc định và tên biến
`AI_<TÊN_TRƯỜNG>` hiện có. `secret=True` ẩn giá trị khỏi repr. Đây là cấu hình triển khai
đọc khi tiến trình khởi động, khác với `registry.config` theo tenant/workspace và
`registry.secrets`. Catalog đọc và kiểm tra khai báo của mọi addon có trên đĩa, kể cả
addon chưa bật; AI_ADDONS vẫn chỉ quyết định nạp mã và schema. Thêm hoặc sửa khai báo
cần khởi động lại. Không ghi giá trị secret thật trong khai báo.

Quyền sở hữu: ai_base giữ provider chung; knowledge giữ upload và retrieval, embedding giữ model và số chiều, vector_qdrant giữ kết nối Qdrant,
chat giữ hạn hội thoại và rate limit; feedback giữ consent collection và retention;
datasets giữ đường dẫn templates. Các trường tương thích `max_pages` và `regex_rules`
vẫn được chấp nhận, không khôi phục xử lý PDF hay công cụ regex cũ.

Tham chiếu đã đọc: [res_config.py của Odoo 19](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/res_config.py)
về field cấu hình do module mở rộng, và [module.py](https://github.com/odoo/odoo/blob/19.0/odoo/modules/module.py)
về manifest literal. Cơ chế ghép dataclass là hợp đồng riêng của CECA.

## Persistence thuộc addon · P4.2

Store chỉ giữ kết nối, giao dịch, queue, receipt và audit. Knowledge sở hữu bảng uploads,
request_sources và knowledge_provenance; khởi động core rỗng không tạo các bảng này.
`knowledge.service.enqueue` gộp admission, reservation, audit
và provenance trong `store.atomic()`. Dùng lại bảng cũ, không sao chép hoặc đổi tên dữ liệu.
Ở P4, Knowledge tăng lên 1.3; register xử lý cả cài trắng lẫn bảng đã tồn tại.

`registry.job(..., admit=callback, receipt_fields=(...))` cho addon kiểm tra và giữ tài
nguyên trong giao dịch queue. Callback đồng bộ nhận `(db, ctx, payload)`, chỉ dùng `db`
được truyền, không commit hoặc làm I/O ngoài DB. Hook chạy sau kiểm tra request trùng
và quota, trước INSERT queue; replay không chạy hook lần hai. `receipt_fields` chỉ giữ
metadata cần thiết sau finish/recover, không khai báo prompt hoặc credential. Ingest giữ
upload_id để cleanup sau restart. Worker, queue và Store không biết schema upload.

`Uploads.reserve` gọi `persistence/uploads.py` để dùng `FOR UPDATE` trên bảng cũ:
kiểm role document_admin, workspace, tenant, chủ sở hữu, trạng thái và hạn dùng trước
khi đổi validated → reserved. ORM hiện vẫn đọc knowledge.document theo grant; không
đổi view này thành bảng song song hoặc dùng SQL để bỏ qua chính sách bản ghi.
