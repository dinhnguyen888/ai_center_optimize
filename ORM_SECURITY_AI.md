# ORM, quyền truy cập và khả năng AI

Từ P5, SQLAlchemy 2.0 thực hiện CRUD và ánh xạ model. API addon, quyền và lifecycle vẫn thuộc CECA. Xem [giao dịch, Alembic và RAG](P5.md).

## Metadata và cache giao dịch · P3.5.2

Gọi `env["study.topic"].fields_get()` hoặc `fields_get(["exercises"], ["type", "relation"])` từ Python. Kết quả là dict mới theo tên trường. Thuộc tính gồm type, required, readonly và khi phù hợp có relation hoặc depends. Trường thường dùng tên kiểu Python. readonly mô tả cách ghi trường, không bảo đảm người dùng có quyền ghi.

ORM kiểm ACL read và nhóm trường ở mỗi lần gọi. Ẩn computed nếu thiếu quyền trên đầu vào. Ẩn quan hệ nếu thiếu ACL đọc model đích hoặc cột nghịch đảo One2many. Không xuất hàm Python, quy tắc, cấu trúc bảng hoặc giá trị bản ghi. Không cache metadata theo tên model dùng chung nhiều người.

Cache computed gắn với env. Store theo dõi cache khi ORM được dùng trong atomic. Kết thúc giao dịch hoặc savepoint, cả khi thành công lẫn rollback, Store xóa các cache đã tham gia trên thread đó. Đổi lại một số giá trị phải tính lại sau savepoint thành công. Không có đồng bộ cache giữa các tiến trình. Không await trong atomic.

## Quy tắc từng bản ghi · P3.5.4

Ví dụ khai báo ở model gốc có trường chuỗi state và số nguyên amount:

```python
from ceca_center.orm import Domain, Rule

_rules = (
    Rule(Domain("state", "!=", "archived")),
    Rule(Domain("amount", "<=", 500), operations=("write",), roles=("staff",)),
    Rule(Domain("amount", "<=", 5000), operations=("write",), roles=("manager",)),
)
```

Quy tắc mặc định áp dụng read, create, write, unlink. Không có roles nghĩa là bắt buộc cho tất cả. Các quy tắc chung kết hợp AND. Các quy tắc nhóm khớp vai trò và thao tác kết hợp OR. Người có cả hai nhóm trong ví dụ được sửa đến 5000 nếu ACL và phạm vi cho phép. **Không có nhóm khớp thì không thêm giới hạn nhóm.** Muốn chỉ hai nhóm được sửa phải giới hạn write trong _acl. Không có Rule nào mở rộng tenant, workspace hoặc quyền sở hữu.

Chỉ dùng Domain tĩnh với id và trường lưu trữ vô hướng. Khai báo tuple, không truyền SQL. Lỗi trường, kiểu hoặc toán tử làm dừng nạp model. Bộ lọc áp dụng trước LIMIT. Ghi kiểm tra trước và sau thay đổi, tạo kiểm tra sau INSERT trong cùng giao dịch. Chuyển sang trạng thái bị cấm sẽ rollback với 403. Bản ghi ngoài phạm vi trả 404. set_links kiểm tra quyền write của nguồn và read của đích. SQL thủ công không tự áp dụng Rule.

Đối chiếu Odoo 19 [fields_get](https://github.com/odoo/odoo/blob/19.0/odoo/orm/models.py), [Environment](https://github.com/odoo/odoo/blob/19.0/odoo/orm/environments.py) và [ir.rule](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_rule.py). CECA dùng quy tắc trong code addon, chưa có biểu thức động quản lý trong DB.

## Ràng buộc dữ liệu trong ORM

Khai báo trên model bảng gốc. Ví dụ với hai cột số bắt buộc:

```python
_constraints = {
    "invalid_range": (("minimum", "maximum"), lambda low, high: low <= high),
}
```

Khi create, ORM chạy tất cả quy tắc. Khi write, chỉ chạy quy tắc có trường vừa ghi. PostgreSQL RETURNING lấy các giá trị sau ghi, kể cả cột không có trong bản cập nhật. Hàm đồng bộ nhận đối số đúng thứ tự khai báo, phải trả True, xử lý None nếu cột nullable và không có tác dụng phụ. Vi phạm trả 422 cùng mã cố định và rollback thao tác trong savepoint. Không đưa dữ liệu riêng vào mã lỗi.

Không áp dụng cho view, SQL trực tiếp hoặc dữ liệu cũ chưa sửa. Dùng constraint PostgreSQL cho tính duy nhất và toàn vẹn giữa các bản ghi khi có ghi đồng thời. Xem [study.exercise](custom_addons/study/__init__.py).

[Provider, agent, tool và nâng cấp từ ai_center](AI_FRAMEWORK.md)

[CLI, workflow, job và báo cáo chi phí AI](OPERATIONS.md)

[CECA CLI và TUI · menu addon, cấu hình, API key và workflow gọi AI](TERMINAL.md)

Áp dụng cho profile generic. Đọc cùng [hướng dẫn addon](ADDONS.md) và [mã mẫu study](custom_addons/study/__init__.py). Cấu hình thử `AI_ADDONS=study,education_hints`. Nếu muốn giữ cả các tính năng mặc định, dùng `AI_ADDONS=feedback,datasets,study,education_hints`.

## Đối chiếu Odoo 19

| Source Odoo 19 | Cách triển khai trong CECA Center |
|---|---|
| [environments.py](https://github.com/odoo/odoo/blob/19.0/odoo/orm/environments.py) | env gắn với danh tính đã xác thực và workspace, tra cứu model theo tên |
| [fields.py](https://github.com/odoo/odoo/blob/19.0/odoo/orm/fields.py) | Field khai báo kiểu, bắt buộc nhập và nhóm có quyền |
| [models.py](https://github.com/odoo/odoo/blob/19.0/odoo/orm/models.py) | create, read, search, write, unlink có kiểm tra quyền |
| [ir_model.py](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_model.py) | Quyền thao tác được cộng từ các role |
| [ir_rule.py](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_rule.py) | Phạm vi tenant và workspace luôn bắt buộc, mặc định chỉ thấy bản ghi của chính mình |

ORM áp dụng cho addon mới và một phần dữ liệu cũ qua PostgreSQL view. Chưa có sudo, prefetch tự động hay toàn bộ cú pháp domain Odoo. Addon Python chạy cùng tiến trình nên chỉ cài mã tin cậy. Quyền của ORM không chặn SQL trực tiếp.

## Khai báo dữ liệu

Khi mở rộng model đã đăng ký, xem [hướng dẫn _inherit](ADDONS.md#kế-thừa-model). ORM công khai ở ceca_center/orm.py, phần thực thi ở ceca_center/core/orm.py và ceca_center/core/relations.py.

Ví dụ trong custom_addons/library. Tên kỹ thuật trước dấu chấm phải trùng thư mục addon.

```python
from ceca_center.orm import Field, Model

class Book(Model):
    _name = "library.book"
    _acl = {"service_user": {"create", "read", "write", "unlink"},
            "document_admin": {"read"}}
    _workspace_rules = {"document_admin": {"read"}}
    title = Field(required=True)
    pages = Field(int)
    available = Field(bool)
    note = Field(groups=("document_admin",))

def register(app, registry):
    registry.model(Book)
```

Tên model dùng chữ thường ASCII, dấu chấm để tách phần, không dùng hai dấu gạch dưới liên tiếp. Bảng tương ứng là addon_library__book. Các kiểu str, int, bool, float tạo cột TEXT, BIGINT, BOOLEAN, DOUBLE PRECISION. Field phải khai báo trực tiếp trên lớp. required chặn NULL, còn giới hạn độ dài và quy tắc nghiệp vụ thuộc schema đầu vào. Cột mới trên bảng cũ cần migration riêng như [quy trình nâng cấp](ADDONS.md#vòng-đời).

## Sử dụng trong route đồng bộ

Lấy ctx từ Depends(context) hoặc authenticated. Không nhận ctx từ request body. Dùng workspace đã chọn để tạo env cho từng yêu cầu.

```python
env = registry.env(ctx, workspace)
books = env["library.book"]
with env.store.atomic():
    key = books.create({"title": "日本語", "available": True})
    books.write(key, {"pages": 50})
    book = books.read(key)
items = books.search({"available": True}, limit=20)
```

create trả ID chuỗi UUID. read trả dict. search nhận bộ lọc bằng nhau kết hợp AND, mặc định 50 và tối đa 100 dòng theo ID. write và unlink trả True khi thành công. Thao tác đơn lẻ tự commit. Khi cần gộp nhiều thao tác, tạo atomic trong một hàm đồng bộ. Với route async, đưa hàm đó vào run_in_threadpool.

## Quan hệ, recordset và cache

Tham khảo [fields_relational.py](https://github.com/odoo/odoo/blob/19.0/odoo/orm/fields_relational.py) và [domains.py](https://github.com/odoo/odoo/blob/19.0/odoo/orm/domains.py). Ví dụ chạy trong một hàm đồng bộ với addon study đã bật.

```python
from ceca_center.orm import Domain

topics = env["study.topic"]
tasks = env["study.exercise"]
with env.store.atomic():
    topic = topics.create({"title": "日本語"})
    tag = env["study.tag"].create({"label": "Ôn tập"})
    topics.set_links(topic, "tags", [tag])
    task = tasks.create({"topic_id": topic, "question": "こんにちは", "minutes": 3})

exercises = topics.related(topic, "exercises")
assert exercises.mapped("seconds") == [180]
exercises.filtered(lambda row: row["minutes"] < 5).write({"minutes": 5})
domain = (Domain("minutes", ">=", 5) | Domain("question", "ilike", "%語%")) & ~Domain("id", "in", [])
rows = tasks.search(domain, order="minutes", descending=True)
```

- Many2one lưu khóa ngoại. Đọc và ghi cần quyền với bản ghi đích. Xóa bản ghi đang được tham chiếu trả 409. One2many dùng tên trường nghịch đảo. Many2many dùng bảng liên kết có khóa ngoại, set_links thay toàn bộ danh sách trong một giao dịch.
- Khai báo cả hai model bằng registry.model. Sau khi các addon đã đăng ký, finalize kiểm tra quan hệ trước migration end. Phiên bản này chỉ hỗ trợ quan hệ giữa bảng thật. Khi thêm Many2one vào bảng có sẵn, tạo cột TEXT và xử lý dữ liệu cũ bằng migration trước.
- browse(ids) tạo recordset tối đa 100 ID. read và mapped kiểm tra lại quyền. write và unlink theo lô rollback nếu một dòng lỗi. related trả tối đa 100 dòng. Với tập con lớn, truy vấn model con bằng pages và điều kiện khóa ngoại.
- search chấp nhận dict, danh sách bộ ba kết hợp AND hoặc biểu thức Domain với &, |, ~. Các toán tử hỗ trợ gồm =, !=, <, <=, >, >=, in, ilike. Dùng % cho ký tự đại diện. Giới hạn in là 100 phần tử. Điều kiện tenant, workspace và owner luôn nằm ngoài biểu thức người dùng.
- Computed nhận tuple tên trường lưu thật và hàm thuần. Chỉ tính nếu được phép xem mọi trường đầu vào. Cache nằm trong env theo ID và giá trị phụ thuộc. create, write, unlink, set_links và env.invalidate_all() xóa cache. Không cache quyền hoặc kết quả truy vấn. Chưa hỗ trợ tìm kiếm hay lưu cột computed.

## Phạm vi đã chuyển đổi

| Model | Hoạt động qua ORM | Phần chuyên biệt còn dùng SQL |
|---|---|---|
| chat.conversation | Tạo, liệt kê, xóa qua view cập nhật được | Khóa, kiểm tra hạn, lượt chat, history, lease |
| knowledge.document | Liệt kê theo grant và phiên bản đang dùng | Ingest, provenance, thu hồi và tìm kiếm toàn văn |
| feedback.export | Đọc phản hồi có consent, kiểm tra nguồn và che thông tin | Ghi feedback bằng upsert |
| datasets.sample | Chọn mẫu cho Excel ở generic | Snapshot, kiểm tra nguồn, import và release |

Các view giữ nguyên dữ liệu gốc. Chỉ cho phép ghi qua view khi đã kiểm tra đầy đủ các quy tắc như giới hạn hội thoại, khóa và audit. Không đổi tên cột view bằng CREATE OR REPLACE VIEW khi nâng cấp. Thử trên bản sao dữ liệu trước.

## Cấu hình theo addon

Áp dụng ý tưởng get_param và set_param từ [ir_config_parameter.py](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_config_parameter.py). Trong register gọi `registry.config.declare("study.include_rag", False, role="document_admin")`. Mặc định hỗ trợ bool, int và str, có thể truyền validate. Dùng get_param(env, key) và set_param(env, key, value) trong hàm đồng bộ. Đặt None để trả về mặc định.

Thứ tự ưu tiên là biến môi trường AI_PARAM_STUDY__INCLUDE_RAG, bảng ai_parameters theo tenant và workspace, rồi mặc định. Biến môi trường áp dụng toàn bản cài, boolean dùng true hoặc false. Khi có override, API ghi trả 409. Với study, document_admin gọi PUT /api/v1/study/default/settings/rag?enabled=true. Khi bật, cần tài liệu có quyền truy cập. Audit lưu tên tham số, không ghi giá trị. Mọi thành viên workspace có thể đọc tham số qua code addon, tuyệt đối không khai báo secret ở đây.

Chat nhận AI_CHAT_PROVIDER_URL, AI_CHAT_PROVIDER_MODEL, AI_CHAT_PROVIDER_API_KEY. Knowledge nhận AI_KNOWLEDGE_PROVIDER_URL và AI_KNOWLEDGE_PROVIDER_API_KEY, model embedding vẫn dùng AI_EMBEDDING_MODEL. Nếu không đặt override thì dùng AI_PROVIDER_* chung. Khi URL khác, khóa chung không được kế thừa. Đổi cấu hình máy chủ cần tạo lại app. Không gửi API key qua endpoint tham số hoặc lưu vào Git.

## Quy tắc bảo mật

1. Mỗi lần gọi ORM hoặc capability, server tra lại credential và đối chiếu tenant, subject và quyền workspace. Không giữ env giữa các request.
2. Thiếu quyền thao tác trong _acl trả 403. Mỗi role tự cấp quyền. Một role chỉ mở rộng phạm vi bằng _workspace_rules cho thao tác chính role đó đã được phép.
3. Mặc định giới hạn theo chủ sở hữu. Quyền đọc toàn workspace không cấp quyền sửa hoặc xóa bản ghi người khác. ID ngoài phạm vi trả 404, search bỏ qua bản ghi đó. Phạm vi nằm trong câu SQL kể cả UPDATE và DELETE.
4. id, tenant_id, workspace_id, owner_id do server đặt. Client không được ghi đè. Group của field được kiểm tra khi đọc, ghi và lọc. Trường bị ẩn không xuất hiện trong kết quả. Không tự truyền nội dung đặc quyền sang prompt.
5. Trong mẫu study, document_admin có thể đọc mọi chủ đề và ghi chú cùng workspace. Chỉ cấp role này nếu nghiệp vụ cho phép. Tạo role riêng khi chính sách khách hàng khác mẫu.

## Khai báo và gọi AI

Trong register, dùng `registry.ai.add(kind, name, Schema, handler, role="service_user")`. Cặp kind và name là duy nhất trong app. Schema là lớp Pydantic. Handler nhận env và dữ liệu đã kiểm tra. Hàm đồng bộ chạy trong thread pool. Hàm async được await. Đầu vào được kiểm tra strict, từ chối trường thừa. Đầu ra do handler chịu trách nhiệm.

| Loại | Ví dụ hoạt động | Kết quả |
|---|---|---|
| tool | study.title | Tiêu đề được phép đọc |
| prompt | study.prompt | Câu hỏi từ dịch vụ education.revision |
| workflow | study.practice | Ghép tool → prompt → agent |
| agent | chat.answer | Tạo hội thoại, chạy luồng chat thông thường và trả JSON |
| rag | knowledge.search | Tìm kiếm mặc định, kết hợp Qdrant và PostgreSQL theo quyền |
| rag | knowledge.lexical | Tìm kiếm văn bản có kiểm tra quyền |
| provider | chat.default | Trả bộ lặp token bất đồng bộ cho ChatGraph |

```python
answer = await registry.ai.call(env, "agent", "chat.answer",
                                {"question": "Quy trình xuất bản?", "rag": True})
```

Tên capability do code phía server chọn. Không tạo endpoint nhận cặp kind/name tùy ý hoặc thực thi trực tiếp theo nội dung model. Handler tool chịu trách nhiệm kiểm tra quyền đối tượng. Với tool ghi dữ liệu cần kiểm soát gọi trùng, xác nhận nghiệp vụ và audit. Với chat nên gọi agent để giữ giới hạn, lịch sử, quyền nguồn và xử lý lỗi. Provider chỉ tạo token, không tự thực hiện các bước bảo vệ của ChatGraph. RAG qua graph có thể bổ sung Qdrant và kiểm tra lại quyền khi stream. Khai báo provider mới không tự thay provider mặc định.

## Thử nghiệm

Dùng Bearer key có service_user trong workspace default và model được cấu hình. Sau khi rebuild và khởi động API, gọi lần lượt các API sau.

| HTTP | Đường dẫn | Body |
|---|---|---|
| POST | /api/v1/study/default/topics | `{"title":"日本語"}` |
| GET | /api/v1/study/default/topics | Để trống |
| POST | /api/v1/study/default/topics/{id}/practice | Để trống, thay {id} bằng ID vừa tạo |

Mỗi lần gọi practice thành công tạo một hội thoại mới và có thể phát sinh chi phí model. Không tự retry khi chưa biết kết quả. Để kiểm tra offline dùng tests/test_runtime.py với FakeProvider. Các test study kiểm tra chủ sở hữu, khác tenant, role thiếu quyền, lọc trường ẩn, thu hồi credential, trường thừa và luồng trả lời.
