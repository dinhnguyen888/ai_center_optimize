---
name: ceca-center-addon
description: Phát triển và kiểm thử CECA Center, gồm CLI ceca, TUI Textual, menu addon, custom_addons, scaffold, _inherit, ORM, ACL, cấu hình, secret theo workspace, PostgreSQL, lifecycle, agent, tool, prompt, RAG, provider và workflow External.
---

# Phát triển CECA Center

## P8 · Agent tự định tuyến và tool chỉ đọc

- Đọc [P8](../../../P8.md), [ví dụ kho](../../../custom_addons/inventory_reference/agent.py) và tests/test_native_tools.py. Nghiệp vụ thuộc addon khách hàng. Khai báo phụ thuộc chat và ai_base. Cấu hình model, URL, chính sách và AI_TOOL_TIMEOUT_SECONDS trong ceca.conf.
- Đăng ký model, tool đọc đồng bộ với schema có mô tả, prompt rồi register_agent. Dùng ReadAgent với matches thuần, validate_call đối chiếu từng đối số với câu hỏi và render từ kết quả ORM. Giữ nguyên AgentInput, prepare, memory=False, rag=False. Không cho model chọn quyền, workspace, tên hàm Python, URL hay tự xác nhận thao tác ghi.
- Chỉ dùng chat.answer cho câu hỏi trực tiếp khi cho phép tự định tuyến. Kiểm tra trường hợp không khớp, hai agent khớp, thiếu quyền, đổi tenant, mất quyền trước khi đọc và khi xem lịch sử, schema sai, replay, timeout, hạn mức. Không thử lại tool sau khi đã chạy. Kiểm tra kiến trúc và chạy bài live với AI_TEST_DATABASE_URL, AI_TEST_CHAT_URL, AI_TEST_CHAT_MODEL. Báo rõ ca nào dùng provider giả.

## P7.4–P7.6 · VPS và giới hạn provider

- Đọc [INSTANCES.md](../../../INSTANCES.md) và xác định CECA_CONFIG, CECA_INSTANCE_ID, cổng, database, thư mục dữ liệu, registry, khóa chính và collection. `ceca instance check` đọc trực tiếp các file, bỏ qua biến shell. Truyền `--peer` cho từng instance lân cận khi chạy dịch vụ hoặc bảo trì. Không in secret hoặc DSN.
- Phân biệt lệnh native `ceca instance ...` với nhóm Compose. Backup, upgrade và rollback yêu cầu đúng instance đã dừng, không tự tắt dịch vụ của khách hàng khác. Dùng đích mới ngoài data. Chỉ restore snapshot tin cậy đã verify. Giữ wheel, addon, cấu hình và khóa chính tương ứng. Kiểm tra bản được giữ lại, quyền và reindex vector sau rollback. Không xóa bản cũ nếu chưa có yêu cầu.
- Kiểm tra AI_ALLOWED_PROVIDERS, AI_ALLOWED_CHAT_URLS, AI_ALLOWED_CHAT_MODELS và AI_ALLOWED_EMBEDDING_URLS. Không thêm fallback ngoài danh sách hay nới chính sách để test qua. Kiểm cả gọi thẳng, agent, alias chat.default, model workspace và embedding. Provider mới phải dùng cùng hợp đồng kiểm tra trước khi gửi dữ liệu.
- Chạy tests/test_instances.py và tests/test_provider_policy.py. Chỉ đặt AI_TEST_MAINTENANCE_URL trên cluster thử có quyền tạo, đổi tên và xóa database thử. Bài test_named_provider_policy_applies_after_model_resolution cần AI_TEST_DATABASE_URL và dùng SSE cục bộ mô phỏng. Phân biệt kết quả của adapter với thử model thật.

## P7 · Dự án khách hàng và tương thích

- Đọc [P7](../../../P7.md) và HANDOFF. Xác định đúng repo khách hàng, CECA_CONFIG và `ceca --version`. Chỉ chạy `ceca project init <tên> --dest <thư mục cha>` cho dự án mới. Không chép repo khách hàng vào core. Giữ file ceca.conf riêng ngoài Git.
- AI_ADDONS_PATH nhận các thư mục cha cách nhau bằng dấu phẩy, đường dẫn tương đối tính từ file cấu hình. Không nạp hai khách hàng vào một instance. Tên addon và setting phải duy nhất. Nhiều thư mục thì scaffold với --dest tường minh. Dùng import tương đối và registry.service cho phụ thuộc trực tiếp. Không tự sửa sys.path.
- Đối chiếu CECA_CORE_VERSION, pin trong pyproject, core_min/core_max_exclusive và depends_min/depends_max_exclusive. Chạy `ceca config check --json` và `ceca addons plan` trước khi khởi động. Kiểm tra `ceca addons status` để phân biệt lựa chọn PostgreSQL với cấu hình. Không tự ý đổi lựa chọn hoặc hạ phiên bản database.
- Khi sửa loader, chạy tests/test_projects.py trên PostgreSQL thử riêng. Kiểm tra addon cùng tên khác dự án, trùng tên cùng instance, settings, migration, downgrade và kiểm tra offline không import addon. Cài wheel vào môi trường sạch ngoài checkout để kiểm tra CLI và dự án sinh ra.

## P6.2–P6.4 · RAG, quyền và đánh giá

Với nhiều nguồn, dùng cả `cited_titles` và `cited_claims` để phát hiện trường hợp đủ số nguồn nhưng gán ngược dữ kiện. Không sửa thứ tự truy xuất để che lỗi của model.

- Đọc [P6](../../../P6.md) và [quy ước đánh giá](../../../AGENT_OPERATIONS.md). Ưu tiên xác minh tài liệu thực sự tìm được và quyền trước khi thay prompt. Chạy `python -m unittest discover -s tests -p test_evaluation.py -v` cho bộ chấm, sau đó chạy các bài `test_live_chat` với đủ năm biến thử của P6.1 khi được yêu cầu dùng LLM thật.
- Tài liệu do người dùng cung cấp chỉ xuất hiện ở vai trò user. Kiểm tra dữ liệu gửi đến provider, kể cả khi hai tenant trùng subject và workspace. Không đưa dữ liệu RAG vào system để tương thích bài thử cũ. Kiểm tra nguồn kế thừa trên lượt không bật RAG, từng delta, phát lại, lịch sử và trạng thái sau thu hồi. Đọc cả tên sự kiện SSE và dữ liệu, kể cả HTTP 200.
- Giữ `AI_QDRANT_MIN_SCORE_PERCENT` trong cấu hình triển khai. -100 tắt ngưỡng, 55 chỉ dùng cho fixture. Ngưỡng không lọc nhánh từ khóa. Không sửa ngưỡng theo một câu hỏi rồi áp dụng cho mọi khách hàng.
- Addon tùy chọn `rag_benchmark` đăng ký `rag.grounding` với CLI eval. Dùng workspace riêng có dữ liệu mẫu, chạy hai lần cùng tài khoản, so sánh từng tiêu chí cùng model, embedding và prompt. Tách số bài unittest qua khỏi số case LLM đạt. Báo cả trường hợp trượt và skip. Không ghi nội dung hay secret vào báo cáo. Đề riêng của khách hàng đặt trong custom_addons.

## P6.1 · Kiểm thử chat với LLM thật

- Đọc [P6.md](../../../P6.md). Chạy `ceca config check --json` cho cấu hình cần kiểm tra. Lệnh này không gọi model. Khi được yêu cầu kiểm thử thật, dùng dữ liệu tổng hợp, PostgreSQL và Qdrant riêng, endpoint embedding và chat đã được phép sử dụng.
- Đặt đủ `AI_TEST_DATABASE_URL`, `AI_TEST_QDRANT_URL`, `AI_TEST_BGE_M3_URL`, `AI_TEST_CHAT_URL`, `AI_TEST_CHAT_MODEL`. Kiểm tra dòng `test_live_chat_rag_citation_replay_and_revocation` trong kết quả verbose. Nếu bị skip, báo rõ biến còn thiếu. Không dùng khóa của môi trường vận hành để lấp chỗ trống.
- Giữ bài thử đi qua API, worker, kiểm quyền, truy xuất vector và provider thật. Kiểm tra truy vấn từ khóa rỗng, chỉ một lần sinh, nguồn trong SSE và lịch sử khớp nhau. Sau thu hồi, lịch sử và phát lại trả 403, câu hỏi mới thiếu bằng chứng trả 422. Nếu lỗi, tách lỗi dịch vụ, lỗi truy xuất và lỗi LLM trích dẫn. Không sửa câu trả lời trong test để cho qua.

## P5 · Cấu hình, ORM và RAG

Khi người dùng yêu cầu kiểm tra cấu hình ngoại tuyến, dùng `ceca config check --json` trên Linux/WSL. Phân biệt `configured_plan` theo file và môi trường với các addon đã bật trong PostgreSQL. Không diễn giải `ok=true` thành xác nhận kết nối hoặc suy luận thành công.

Đọc [bàn giao](../../../HANDOFF.md) và [hướng dẫn P5](../../../P5.md) trước khi làm tiếp. Nếu người dùng chỉ muốn tài liệu, giữ nguyên tiến trình, database và môi trường, không tự chạy kiểm thử.

- Thay giá trị triển khai ở `ceca.conf` hoặc đường dẫn do `CECA_CONFIG` chọn. Biến môi trường được ưu tiên. Giữ `ceca.conf.example` sạch, không ghi đè file riêng. Khi thêm tùy chọn, khai báo kiểu và kiểm tra trong addon, cập nhật mẫu và tài liệu.
- Dùng `ceca_center.orm` qua env. SQLAlchemy 2.0 chia sẻ kết nối với psycopg trong Store. Không tạo engine hay commit riêng trong addon. Giữ migration theo phiên bản của CECA. Chưa có Alembic.
- Phụ thuộc trực tiếp vào addon cung cấp dịch vụ. Dùng `embedding.encode` và `vector_qdrant.collection` cho nhu cầu vector độc lập. Với RAG tài liệu dùng `knowledge.search`. Không tự truy vấn Qdrant để bỏ qua quyền. Kiểm tra lại tenant, workspace, grant và phiên bản trong PostgreSQL.
- Khi đổi model, số chiều hoặc endpoint, kiểm tra collection mới và reindex từng workspace được phép. Giữ dữ liệu gốc và collection cũ đến khi có quyết định dọn. Phân biệt việc đã xếp hàng với việc worker đã đồng bộ xong.
- Khi được yêu cầu kiểm thử, dùng PostgreSQL và Qdrant riêng. Báo rõ test bị skip và việc dùng embedding giả lập. Để thử BGE-M3 thật, đặt thêm AI_TEST_BGE_M3_URL trỏ đến dịch vụ thử tương thích OpenAI, kiểm tra bài đa ngôn ngữ không bị skip. Không suy ra chất lượng tổng thể từ một câu hỏi hoặc test vector giả lập.

## Chuẩn addon và SQL

Đọc [chuẩn thư mục và SQL](../../../ADDONS.md#chuẩn-thư-mục-và-sql) trước khi thêm chức năng.

1. Tạo addon khách hàng bằng `ceca scaffold <name>`. Giữ manifest, đăng ký và models riêng. Chỉ tạo schemas, routes, service, tui hoặc persistence khi thực sự cần.
2. Lấy ctx đã xác thực ở server, xác minh workspace theo request. Dùng `ceca_center.orm` cho CRUD. Truy cập model qua env hiện tại. Xem `knowledge/models.py` cho view theo quyền. Không dùng tên model hoặc tool do client chọn tùy ý.
3. Tránh nhúng SQL trong handler, graph, CLI, TUI và `__init__.py`. Truy vấn đặc thù thuộc `persistence.py` hoặc `persistence/` của chủ dữ liệu. Giữ tham số tách khỏi SQL, kiểm tra quyền và phạm vi, nối tiếp giao dịch của caller. Xem `knowledge/service.py` và `knowledge/persistence/provenance.py`. Không tạo một repository cho mỗi model.
4. Chạy `python -m ceca_center.core.architecture` rồi `python -m unittest discover -s tests` trên Linux với AI_TEST_DATABASE_URL riêng. Kiểm tra kết quả skip. Thử workspace khác default, quyền bị thu hồi, gửi lại cùng request và rollback. Không nới danh sách ngoại lệ chỉ để vượt kiểm tra.

## VPS và phục hồi P3.6

Không chạy Docker hoặc kiểm thử container trên máy phát triển của người dùng. Các bước Docker dưới đây dành cho staging.

Đọc [VPS.md](../../../VPS.md), [Open WebUI](../../../OPEN_WEBUI.md) và [CLI host](../../../ceca_center/deployment.py). Xác định project, COMPOSE_FILE, đường dẫn dữ liệu và đích backup trước khi thay đổi. Không in docker compose config có bí mật. Dùng config --quiet. Không mount socket Docker vào API. Chỉ dùng image WebUI chính thức v0.14.3-slim đúng digest và volume riêng cho tag này. Không mở Internet, không nhập DB từ phiên bản mới hơn.

Chạy python tests/compose_smoke.py trên Docker thử nghiệm để cài mới và phục hồi sang project trống. Kiểm cả bản ghi PostgreSQL và file Unicode. Chỉ xóa volume do script thử nghiệm vừa tạo. Không restore tại chỗ, không chạy migration trên bản thật để thử. Báo riêng tình trạng live, ready và xác minh provider thật. Sao lưu riêng secret, cấu hình, WebUI và dịch vụ ngoài.

## Điều phối, ngân sách và đánh giá

Đọc [AGENT_OPERATIONS.md](../../../AGENT_OPERATIONS.md) và [study_review](../../../custom_addons/study_review/__init__.py) trước khi thay đổi agent, routing hoặc evaluation.

1. Đăng ký agent trước flow. Đặt tên agent cố định bên server, khai báo inputs tối thiểu, map_inputs thuần và result_schema Pydantic. Giới hạn max_steps, max_tokens và max_microusd. Test restart, thu hồi quyền giữa bước và kết quả sai schema. Không tự gửi lại thao tác uncertain.
2. Dùng ChatGraph để giữ kiểm tra quyền, metrics và ngân sách. Chỉ bật provider dự phòng được phép nhận dữ liệu. Không fallback khi có delta, timeout đọc, lỗi HTTP hoặc mơ hồ về trạng thái gửi. Thử hai lượt giữ chỗ đồng thời, usage thiếu, giá thiếu và tenant khác nhau. Mỗi cột tổng hợp SQL cần alias riêng vì Store dùng dict.
3. Khai báo Case trong addon. Tách vai trò ai_evaluator, dùng dữ liệu tổng hợp với provider giả lập trong CI. Kiểm tra run, history và compare, không ghi dữ liệu nhạy cảm vào báo cáo. Muốn chạy model thật phải xác minh workspace, quyền và ngân sách.

## Core P3.5.2–P3.5.4

- Đọc [metadata và Rule](../../../ORM_SECURITY_AI.md) và [lifecycle](../../../ADDONS.md#cli). Dùng fields_get theo env hiện hành. Không dùng declarations hoặc registry.models để trả schema cho client. Test ẩn trường, phụ thuộc computed và quan hệ theo quyền.
- Dùng Rule và Domain từ ceca_center.orm trên model gốc. Quy tắc chung AND, nhóm phù hợp OR. Không có nhóm khớp thì chỉ còn quy tắc chung và phạm vi mặc định. Giới hạn quyền cấp model bằng _acl. Test cả trước và sau write, create rollback, unlink, liên kết và truy vấn có OR.
- Khi thay đổi cache, test atomic lồng và rollback, không cache quyền. Khi đổi lifecycle, test phụ thuộc tối thiểu, preflight toàn plan, pre/post/end, rollback lịch sử và khởi động lại. Dùng ceca addons history --json để kiểm tra script đã commit. Không tự chạy upgrade trên dữ liệu khách.

Khi cần kiểm tra dữ liệu cùng bản ghi, xem mục Ràng buộc dữ liệu trong [ORM](../../../ORM_SECURITY_AI.md). Khai báo _constraints trên model gốc bằng hàm thuần đồng bộ. Test create, write một phần, rollback trong atomic lồng và bản ghi ngoài quyền. Không thay thế unique index bằng truy vấn kiểm tra trước khi ghi.

## CECA CLI, Textual và tích hợp ngoài

Với bảng tương tác, dùng [RecordList và ConfirmForm](../../../ceca_center/tui_views.py) theo [TERMINAL.md](../../../TERMINAL.md). Không tải toàn bộ bản ghi rồi phân trang phía giao diện. Dùng load(term, state, limit, offset) với thứ tự ổn định, kiểm quyền mỗi lần tải và mỗi lần lưu. Chạy test_terminal_lists với extra tui để kiểm tra màn hình 48×18, phím tắt, hủy form, 日本語 và thu hồi quyền.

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

Đọc [ADDONS.md](../../../ADDONS.md) và manifest của chức năng gần nhất. Kiểm tra git status trước khi sửa. CECA chỉ hỗ trợ `AI_PROFILE=generic`. Odoo 19 là nguồn tham khảo kiến trúc. ODOO.md là tài liệu lưu trữ. Không khôi phục profile ERP, MCP cũ hoặc endpoint /api/v1/ai/invoke khi thêm tính năng. Dùng manifest trong custom_addons, lấy danh tính từ request.state.context và kiểm tra quyền ở server. Chạy tests/test_generic_profile.py để kiểm tra các giới hạn này.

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
- Khi thêm provider dùng provider_settings với tên addon cố định từ server. Thử thay URL và xác nhận không gửi khóa mặc định sang host mới. Cập nhật ceca.conf.example bằng placeholder.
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
- Khi thay Docker, chạy docker compose config --quiet với .env và ceca.conf thử nghiệm. Không in secret. Ghi rõ đã xác minh cấu hình, build hay thực sự chạy container.
- Cập nhật ADDONS.md khi đổi hợp đồng addon. Báo lại danh sách addon cần bật, lệnh triển khai, ảnh hưởng dữ liệu, kết quả test và giới hạn chưa xác minh.

## Kiểm tra ranh giới addon

1. Đọc [bản đồ addon](../../../ADDONS.md#phạm-vi-addon). Tìm nơi đăng ký handler và kiểm tra depends trong __manifest__.py trước khi thêm import. Đặt route, schema, thuật toán và tài nguyên cạnh addon sở hữu. Không tạo lại ceca_center/services.
2. Worker, audit và streaming thuộc core/orchestration. Đăng ký job qua registry. Không import addon từ core. Dùng core.redaction.redact khi chia sẻ dữ liệu có thể chứa bí mật.
3. RAG và nhập Markdown thuộc knowledge. Embedding và Qdrant thuộc hai addon riêng là embedding và vector_qdrant. Review Excel, hợp đồng phát hành và template thuộc datasets. Khi đổi template hoặc schema, kiểm tra mã băm trên bản mới và giữ dữ liệu phát hành trước đó.
4. Chạy `python -m unittest discover -s tests -p test_addon_boundaries.py`. Kiểm tra import trong tiến trình mới vì sys.modules có thể che phụ thuộc thiếu. Thử feedback khi thiếu datasets và kiểm tra các file templates trong wheel. Chạy thêm test_runtime và test_lifecycle với PostgreSQL thử nghiệm riêng trên Linux.

Khi đổi import giữa addon, chạy `python -m ceca_center.core.architecture`. Công cụ AST yêu cầu depends trực tiếp, xử lý import tương đối và chặn core import addon; không thay thế kiểm tra import động và registry.

## Cấu hình và persistence P4

- Cấu hình triển khai thuộc addon: đặt `settings: '__settings__.py'` trong manifest,
  dùng literal fields/type/default/min/max/secret/url và paired theo ADDONS.md. Không
  thêm field nghiệp vụ vào CoreSettings. Tên mới có tiền tố addon, không trùng core
  hoặc addon khác. Giữ tên AI_* cũ khi chuyển cấu hình. Secret phải có secret=True,
  không ghi giá trị thật. Catalog đọc mọi khai báo trên đĩa nhưng không import addon.
- SQL cần khóa bảng cũ thuộc persistence của addon; các model mới dùng ceca_center.orm.
  Xem model ORM trong knowledge và knowledge/persistence/uploads.py. Hook `registry.job(admit=...)`
  nhận db, ctx, payload, chạy cùng transaction enqueue và không chạy lại khi replay.
  Kiểm tenant, workspace, owner, role và thời hạn tại persistence. Không commit hoặc
  làm I/O ngoài DB trong hook. Khai báo receipt_fields tối thiểu để cleanup sau restart.
- Chạy test_sql_boundaries, test_knowledge_scope và suite
  PostgreSQL riêng. Test lỗi provenance rollback queue/audit/reservation, hai lượt
  giữ chỗ đồng thời và core rỗng không tạo bảng knowledge. Kiểm wheel có declarations
  và templates. Không đổi schema hoặc tạo bảng song song chỉ để chuyển chủ sở hữu.
- Trên Windows dùng `.venv/Scripts/python.exe`. Trên WSL dùng môi trường `/tmp` riêng,
  đặt UV_PROJECT_ENVIRONMENT và `uv run --no-project --python /tmp/.../bin/python`.
  Không để uv project-mode từ WSL thay thế .venv Windows; cho phép tải dependency
  thiếu qua mạng khi người dùng đã cho phép. Không chạy Docker trong phiên này.
