---
name: ceca-center-addon
description: Phát triển và kiểm thử CECA Center, gồm CLI ceca, TUI Textual, menu addon, custom_addons, scaffold, _inherit, ORM, ACL, cấu hình, secret theo workspace, PostgreSQL, lifecycle, agent, tool, prompt, RAG, provider và workflow External.
---

# Phát triển CECA Center

## CECA CLI, Textual và tích hợp ngoài

Đọc [TERMINAL.md](../../../TERMINAL.md) trước khi sửa CLI, menu, provider hoặc workflow. Cài extra tui trong môi trường test. Giữ CLI thuần và backend hoạt động khi thiếu Textual.

1. Thêm lệnh qua ceca_center.cli và tái sử dụng service hiện có. Kiểm tra ceca addons list --json từ bản cài ngoài checkout. Giữ stdout cho dữ liệu, stderr cho lỗi. Không nhận key bí mật qua argv.
2. Dùng tui.py trong addon, hook register_tui(ui), ID có namespace, khai báo depends, parent và roles. Xem [study](../../../custom_addons/study/tui.py). Không nhúng nghiệp vụ vào widget. Kiểm tra quyền ở cả action lẫn ORM và thử thu hồi quyền trong phiên. Test bằng Console.run_test với bàn phím, Unicode và addon đã tắt.
3. Tham số thường dùng registry.config. Bí mật dùng registry.secrets với CECA_MASTER_KEY_FILE riêng, tuyệt đối không đưa plaintext vào config, log, dữ liệu run hay prompt. Test cách ly tenant và workspace, fallback, lỗi khóa chính, giá trị model và header thực tế qua HTTP giả lập.
4. Gọi agent hoặc dịch vụ ngoài bằng External sau khi đăng ký dependency. Chọn trường inputs tối thiểu, kiểm quyền bản ghi, giữ URL phía server và chuyển operation_id đến đích. Dùng request ID ổn định khi start. Nếu uncertain, chỉ reconcile sau khi đối soát, không tự phát lại. Test trùng request, sai revision, mất phản hồi, gián đoạn và giới hạn kích thước kết quả.

## Workflow, worker và thống kê qua CLI

Đọc [OPERATIONS.md](../../../OPERATIONS.md) và [study_review](../../../custom_addons/study_review/__init__.py). Ưu tiên CLI cho tác vụ vận hành. Chỉ thêm tính năng ORM khi có nhu cầu dữ liệu cụ thể.

1. Đặt Flow ở addon nghiệp vụ, khai báo depends workflow và các model cần dùng. Cố định version, schema, role, nhánh kết thúc và bước duyệt. Chuẩn bị phương án xử lý các run cũ trước khi đổi version. Không cho model tự duyệt.
2. Mỗi bước chạy ngắn, đồng bộ, dùng env của chủ run. Chỉ ghi cùng transaction PostgreSQL. Dữ liệu bước sẽ được lưu và hiển thị cho người duyệt. Không lưu bí mật, không gọi mạng, không tự commit. Timeout không dừng được Python đang treo.
3. Test nhánh bỏ qua, duyệt sai chủ thể, revision cũ, retry, rollback, mất lease, thu hồi quyền và tách tenant. Chạy thử bằng hai key khác subject với python -m ceca_center.ops worker trên DB riêng, không chạy cùng API.
4. Khi đổi provider, thử SSE có và thiếu usage, lỗi giữa luồng và phân quyền báo cáo. Giữ giá trị chưa biết là null. Không lưu nội dung prompt hoặc lỗi thô. Kiểm tra metrics theo workspace và agent, không tính lại lịch sử.

## Khi thêm provider, agent hoặc tool

Đọc [AI_FRAMEWORK.md](../../../AI_FRAMEWORK.md) và [tutor](../../../custom_addons/tutor/__init__.py) trước khi sửa. Theo thứ tự sau.

1. Khai báo depends cho chat, ai_base, model nghiệp vụ và provider cố định. Dùng biến riêng từng hãng. Test HTTP giả lập kiểm tra URL, model, key và luồng SSE.
2. Đăng ký prompt và tool trước register_agent. Giới hạn prepare ở tool đọc đã khai báo. Dùng tên agent cố định trong route xác thực. Test hội thoại nhiều lượt, đổi agent và sai workspace.
3. Với tool ghi, dùng schema chặt, role, ORM và write=True. Tăng version khi thay đổi nghiệp vụ. Tách preview và xác nhận sau thao tác của người dùng. Không cho model xác nhận. Chỉ ghi PostgreSQL cùng transaction. Test đổi payload, đổi actor, hết hạn, thu hồi quyền và dùng lại mã.
4. Chạy bộ test với PostgreSQL riêng. Ghi rõ lần nào dùng model thật, lần nào dùng mock. Khi nâng cấp kiểm tra tên project Compose, CECA_DB_NAME và volume trước khi khởi động.

Đọc [ADDONS.md](../../../ADDONS.md) và manifest của chức năng gần nhất. Kiểm tra git status trước khi sửa. Với yêu cầu viết module cài vào ERP, chuyển sang hướng dẫn Odoo ở [ODOO.md](../../../ODOO.md).

## Quyết định phạm vi

- Core nằm ở ceca_center/core. Không import addon cụ thể vào core. AI catalog và provider nằm ở addons/ai_base. Addon dùng registry.ai phải phụ thuộc ai_base hoặc addon đã nạp nó. Kiểm tra bản cài trống không khởi tạo schema AI. Dùng import công khai từ ceca_center.orm.
- Xem [CLI và kế thừa](../../../ADDONS.md#cli). Dùng list và plan để đọc source. plan chỉ xem AI_ADDONS, status cho biết database có đang chọn addon thay cho biến môi trường hay không. Không chạy install, uninstall, upgrade hoặc use-env trên database thật khi chỉ đang review. Dùng scaffold trong checkout, không trong container dùng một lần.
- Mở rộng model có sẵn bằng _inherit và registry.model theo [study_grade](../../../custom_addons/study_grade/__init__.py). Khai báo phụ thuộc trực tiếp vào chủ model. Thêm field nullable, dùng self.records để giữ ACL và super() để nối hành vi. Gọi qua env[model].methods. Không mở tự động RPC theo tên do client cung cấp. Kiểm tra test_cli_and_inherit_restart và test_empty_install_has_no_ai_schema. Xác minh field biến mất khi gỡ và dữ liệu trở lại sau khi cài lại.

- Nghiệp vụ khách hàng thuộc custom_addons. Chỉ đưa tính năng dùng lại giữa nhiều domain vào ceca_center/addons. Khi cần thay đổi core, mô tả hành vi chung mà addon hiện chưa đăng ký được và thêm test cho hành vi đó.
- Kiểm tra Settings.addons, resolve trong ceca_center/core/registry.py và synchronize trong ceca_center/core/lifecycle.py. Chạy plan trước. Tạo app thật sẽ ghi trạng thái enabled và có thể nâng schema, kể cả khi worker_enabled=False. Chỉ dùng database thử nghiệm khi kiểm chứng.
- Trong register, lấy hàm qua registry.service(key) để thấy extension nạp sau. Khai báo depends trực tiếp vào chủ dịch vụ. Dùng registry.extend(key, wrapper) theo cặp education và education_hints. Wrapper nhận previous đầu tiên. Thử cả bật và tắt extension, giữ nguyên hàm dùng chung của domain khác. Kiểm tra thứ tự bằng registry.extensions. Không thay trực tiếp registry.services hoặc monkey patch.
- Giữ package cha không import addon con. Đọc mẫu education cho prompt, knowledge cho tài liệu và job, feedback cho dữ liệu cần consent. Dùng register để gắn route và dịch vụ. Dùng lifespan để quản lý kết nối. Kiểm tra tên đường dẫn và HTTP method với các addon hiện có.

## Khi thay đổi dữ liệu hay quyền

Đọc [ORM_SECURITY_AI.md](../../../ORM_SECURITY_AI.md), [orm.py](../../../ceca_center/orm.py) và [study](../../../custom_addons/study/__init__.py). Với model addon mới, đặt _name theo tên thư mục, khai báo Field trực tiếp và gọi registry.model trong register. Tách _acl theo thao tác và _workspace_rules theo nhu cầu xem bản ghi người khác. Không suy diễn quyền sửa từ quyền đọc toàn workspace. Không dùng SQL trực tiếp để né record rule. Chỉ đọc dữ liệu qua env tạo từ context đã xác thực. Bảng cũ cần migration khi thêm field.

Test cùng tenant khác chủ, khác tenant trùng workspace, workspace không được cấp, thu hồi quyền sau khi tạo env, ghi đè owner_id, lọc field ẩn và ghi/xóa ID ngoài phạm vi. Xem test_record_rules_fields_and_revocation.

1. Lấy context từ ceca_center.routes.dependencies. Kiểm tra role và workspace tại API và tại handler. Không nhận tenant, role hoặc chủ sở hữu từ nội dung model. Tách dữ liệu prompt khỏi quyền sử dụng tool.
2. Đặt bảng theo tên addon. PostgreSQL dùng %s, ON CONFLICT với khóa duy nhất và RETURNING khi cần ID. Dùng DOUBLE PRECISION cho Unix timestamp. Nếu thay schema cũ, viết và thử bước nâng cấp tường minh trên bản sao. CREATE TABLE IF NOT EXISTS không cập nhật cột.
3. Dùng store.atomic() cho nhiều thay đổi cần commit cùng nhau. atomic lồng là savepoint, store.connect trong atomic dùng chung kết nối. Không await trong atomic vì liên kết theo thread. Dùng pool có sẵn, tránh giữ kết nối khi chờ model. Kiểm tra request trùng và trường hợp ghi đã thành công nhưng mất phản hồi. Không ghi prompt, token hoặc chuỗi kết nối vào log. Đừng đưa secret vào codex_context.
4. Khi sửa chat hoặc RAG, giữ kiểm tra quyền trong lúc stream, chặn truy cập lịch sử có tài liệu đã thu hồi và hủy lượt trả lời dở dang. Khi sửa feedback, kiểm tra cả thu hồi consent.

## Khi thêm quan hệ hoặc chuyển bảng cũ

- Đọc [relations.py](../../../ceca_center/core/relations.py) và [study](../../../custom_addons/study/__init__.py). Khai báo Many2one phía model con và One2many với đúng inverse. Many2many dùng set_links để thay danh sách. Kiểm tra chéo tenant và rollback nếu đích bị cấm. Đừng lấy danh sách related làm toàn bộ dữ liệu nếu vượt 100 dòng.
- Dùng Domain với &, |, ~ và toán tử trong ORM_SECURITY_AI.md. Không nối SQL từ input. Kiểm tra nhánh OR không làm lộ dữ liệu, recordset ghi lỗi giữa chừng rollback và computed chỉ nhận trường được phép. Cache chỉ dành cho hàm thuần, không lưu quyền.
- Khi chuyển bảng đã có, xem chat.conversation, knowledge.document, feedback.export và datasets.sample. So sánh đầu ra cũ, hạn lưu, quyền, consent, audit và thứ tự phân trang. Tránh tạo bảng song song. Mặc định _view chỉ đọc. Nếu cần ghi, kiểm tra khóa và quy tắc nghiệp vụ trong cùng transaction. Đừng bỏ điều kiện kiểm tra trích dẫn khi đổi truy vấn.

## Cấu hình

- Xem [parameters.py](../../../ceca_center/core/parameters.py). Khai báo key theo addon, giá trị mặc định, role ghi và validate. Kiểm tra cách ly tenant/workspace, override từ môi trường, giá trị sai kiểu, reset và audit. Không lưu khóa hay credential vào ai_parameters.
- Khi thêm provider dùng provider_settings với tên addon cố định từ server. Thử thay URL và xác nhận không gửi khóa mặc định sang host mới. Cập nhật runtime.env.example bằng placeholder.
- Chạy test_advanced_orm, test_workspace_config, test_dataset_orm_export và toàn bộ suite trước bàn giao.

## Khi thêm AI

- Đọc [capabilities.py](../../../ceca_center/addons/ai_base/capabilities.py). Đăng ký bằng registry.ai.add với schema Pydantic và role. Handler nhận env và args. Dùng await registry.ai.call với tên do server chọn. Không lấy tenant, actor, workspace hoặc quyền từ model. Khai báo depends vào addon cung cấp capability.
- Với nghiệp vụ sinh câu trả lời, ưu tiên chat.answer để dùng luồng chat chuẩn. chat.default là provider nội bộ trả async iterator. Không giữ giao dịch trong lúc gọi AI. Kiểm tra lại quyền đối tượng khi chạy tool và quyền nguồn khi stream.
- Chạy test_study_workflow_and_isolation và test_capability_denies_bad_role_and_untrusted_arguments. Dùng FakeProvider, kiểm tra provider chưa được gọi khi bị từ chối. Luôn kiểm thử addon đứng riêng và khi có extension.

## Khi nâng version

- Đọc mục Vòng đời trong ADDONS.md. Cập nhật cả schema cài mới lẫn migrations/<version>/{pre,post,end}-*.py với migrate(db, old_version). Hook pre_init_hook và post_init_hook chỉ chạy lần cài đầu. Xử lý cả trường hợp bảng đã tồn tại trước ai_modules.
- Kiểm thử theo tests/test_lifecycle.py trên schema riêng. Bao gồm cài trắng, nâng qua nhiều phiên bản, chạy lại, tắt và bật lại, lỗi end và từ chối downgrade. Xác nhận cả DDL và version đều rollback. Không tự commit hay thực hiện tác động ngoài database trong hook.
- Sau commit, lỗi lifespan không hoàn tác schema. Không sửa ai_modules để ép hạ version. Nêu rõ phương án khôi phục trước khi triển khai thật.

## Kiểm chứng

Dùng Linux hoặc WSL, Python 3.11+, cài dependencies từ ceca_center/requirements.txt. Dùng database test riêng do người chạy test sở hữu. Biến AI_TEST_DATABASE_URL phải trỏ đến database cho phép tạo schema. tests/pg_fixture.py tạo và dọn schema riêng từng test.

```bash
AI_ADDONS=education python -m ceca_center.modules
python -m unittest discover -s tests -v
git diff --check
```

- Viết test bật riêng addon, tắt addon trả 404 với client đã xác thực, sai workspace trả 403, không đăng nhập trả 401. Thêm trường hợp cùng workspace nhưng khác tenant nếu lưu dữ liệu. Dùng FakeProvider trong tests/test_runtime.py cho luồng chat.
- Test lifecycle bằng TestClient trong with. Nếu thêm job, kiểm tra quyền bị thu hồi sau khi xếp hàng, handler lỗi và cleanup. Khi sửa loader, kiểm tra thiếu dependency, vòng lặp và đóng tài nguyên ngược thứ tự.
- Khi thay Docker, chạy docker compose config --quiet với .env và runtime.env thử nghiệm. Không in secret. Ghi rõ đã xác minh cấu hình, build hay thực sự chạy container.
- Cập nhật ADDONS.md khi đổi hợp đồng addon. Báo lại danh sách addon cần bật, lệnh triển khai, ảnh hưởng dữ liệu, kết quả test và giới hạn chưa xác minh.
