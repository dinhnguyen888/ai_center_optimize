# CECA Center · Bàn giao P7.4–P7.6

## Bắt đầu từ đây

Xem [quy trình vận hành từng khách hàng](INSTANCES.md), [khởi tạo dự án](P7.md) và [skill](.agents/skills/ceca-center-addon/SKILL.md). Giữ cấu hình riêng trên máy. Không có migration bắt buộc. Chưa phát hành wheel ra bên ngoài.

- **P7.4** đã thêm CECA_INSTANCE_ID, CECA_HTTP_PORT, `ceca project init --port`, `ceca instance check` và `ceca instance serve --peer`. So sánh file tĩnh chỉ phát hiện tài nguyên được khai báo. Không tự phát hiện alias DNS hoặc instance chưa cung cấp.
- **P7.5** đã thêm backup, verify, upgrade và rollback cho VPS chạy trực tiếp. Thử ABC từ 1.0 lên 1.1 rồi quay lại 1.0. Đã kiểm tra giữ lại bản 1.1, nội dung file, database XYZ, từ chối nhầm khách hàng, snapshot bị sửa và database còn kết nối. PostgreSQL và filesystem không có giao dịch chung. Giữ code, cấu hình và khóa chính riêng. Qdrant cần reindex sau rollback.
- **P7.6** đã thêm danh sách cho phép theo instance. Kiểm tra provider, URL, model sau khi đọc workspace, agent và đường embedding riêng. Khi bật AI_ALLOWED_PROVIDERS, khai báo AI_ALLOWED_EMBEDDING_URLS cho RAG vector hoặc dùng lexical. Chưa có addon Codex. Addon gọi mạng trực tiếp cần kiểm soát egress riêng.
- Cài wheel thử trong WSL, hai tiến trình từ wheel trả ready trên 8111 và 8112. Kiểm tra kiến trúc và pip check qua. 29/34 bài qua trên PostgreSQL 14 và Qdrant 1.21.0 thật, bỏ qua 5 bài cần BGE-M3 hoặc LLM thật. Kiểm tra policy bằng HTTP SSE mô phỏng, model bị chặn không tạo request thứ hai. Bộ lịch sử 04d0be7 qua 64/65 nguyên bản và 65/65 với duy nhất kỳ vọng P6 đã cập nhật trong thư mục tạm. Không chạy Docker. Đã dọn môi trường riêng.

**Đề xuất P8.1** triển khai tool calling chỉ đọc qua registry với schema, kiểm tra quyền từng lần và giới hạn lượt. Sau đó P8.2 định tuyến agent và P8.3 addon mẫu tồn kho. Lỗi gán ngược nguồn của model P6 vẫn cần được đánh giá lại trước khi dùng cho quyết định nghiệp vụ.

## Lịch sử P7.1–P7.3 · Commit 5f0b0fd

Đọc [P7](P7.md) và [skill](.agents/skills/ceca-center-addon/SKILL.md). Core hiện khai báo **0.3.0**. Đây là phiên bản trong mã nguồn và wheel thử nghiệm, chưa tạo tag hay phát hành. Giữ nguyên cấu hình riêng của máy. Khi chạy trực tiếp trên host, kiểm tra lại AI_DATABASE_URL và URL chat.

- **P7.1** đã thêm AI_ADDONS_PATH. Đường dẫn tương đối tính từ file cấu hình. Từ chối tên addon trùng, không dùng thứ tự thư mục để ghi đè. Settings.from_env đọc khai báo bên ngoài. Namespace theo đường dẫn giúp tránh trùng module Python, không cung cấp sandbox.
- **P7.2** đã thêm CECA_CORE_VERSION, core_min, core_max_exclusive, depends_max_exclusive và báo cáo phiên bản ngoại tuyến. Giữ depends_min và cơ chế migration hiện tại. Không có migration bắt buộc cho bản này.
- **P7.3** đã có `ceca project init abc` và `ceca scaffold <name> --dest <dir>`. Tạo thư mục cục bộ, cấu hình mẫu, addon nền, test và hướng dẫn. Chưa tự tạo Git remote hay cấp hạ tầng.
- Kiểm thử trên WSL không Docker. 27/27 bài hiện tại qua với PostgreSQL, Qdrant, BGE-M3 và Qwen thật. Kiểm tra kiến trúc và pip check qua. Bộ 65 bài lịch sử đã qua với thay đổi kỳ vọng vai trò tin nhắn nêu ở P6. Điểm LLM vẫn 2/3.
- Đã build và cài wheel trong môi trường tạm, tạo ABC và XYZ, kiểm tra trạng thái tách biệt trên hai database. XYZ cài thêm xyz_stock, ABC không đổi. Đã thử ghim sai core, hai dự án cùng tên addon, migration và từ chối downgrade. Dịch vụ thử dùng thư mục dữ liệu tạm có quyền ghi. Trên VPS cần chuẩn bị quyền cho thư mục dữ liệu thật.


## P6.2–P6.4 · Commit 78539eb

[P6.2–P6.4](P6.md) đã triển khai ngưỡng vector tùy chọn, tách nội dung tài liệu khỏi system, kiểm quyền nguồn kế thừa và bộ chấm của addon tùy chọn rag_benchmark. Không có migration. Không chạy Docker.

- WSL, PostgreSQL 14, Qdrant 1.21.0, BGE-M3 và Qwen2.5-0.5B-Instruct Q5_K_M thật. 22/22 unittest qua. Kiểm tra cả hai tenant trùng subject và workspace, chỉ dẫn giả trong tài liệu, thu hồi giữa hai delta và phát lại.
- CLI chạy hai lần và so sánh. **Model đạt 2/3 case**. Tìm đúng nguồn, trả đúng hai thời hạn nhưng đảo nguồn của 14 và 30 ngày. Chỉ số attribution phát hiện lỗi. Chưa dùng model này để tự động quyết định khi nguồn mâu thuẫn.
- Bộ hồi quy cũ từ 04d0be7 qua 64/65. Một bài đòi dữ liệu nằm trong system. Chạy bản sao tạm sửa riêng kỳ vọng đó thành dữ liệu nằm trong user và vắng trong system thì qua 65/65. Không chép test cũ vào repo.

## Lịch sử P6.1

Đọc [P6.1 · Chat RAG với LLM thật](P6.md) để chạy lại bài kiểm thử. Luồng dùng API chat, worker, quyền tài liệu và lưu lịch sử đã có sẵn. Đợt này thêm bài kiểm thử và ví dụ trích dẫn sau dữ liệu tham chiếu trong ChatGraph khi có nguồn. Không có migration hay thay đổi mặc định của `ceca.conf`.

### Kết quả P6.1

- 14/14 bài trong repo qua trên WSL với PostgreSQL 14, Qdrant 1.21.0, BGE-M3 và Qwen2.5-0.5B-Instruct chạy CPU. Không chạy Docker. Dùng dữ liệu tổng hợp, không gọi API thương mại. Các dịch vụ thử chỉ dùng trong phiên kiểm tra.
- Kiểm tra kiến trúc qua. Sau khi sửa chỉ dẫn chat, chạy lại 4 bài ranh giới và 61 bài hồi quy từ `04d0be7` trên code hiện tại. Cả 65 bài qua, không bỏ qua bài nào.
- Câu hỏi tiếng Anh lấy đúng mã trong tài liệu tiếng Việt qua vector. Nguồn SSE khớp phiên bản PostgreSQL. Cùng hội thoại và request chỉ ghi nhận một lần sinh. Sau thu hồi, lịch sử và replay trả 403, yêu cầu mới trả 422.

### Cấu hình trên máy

`ceca config check --json` từ gốc repo vẫn báo thiếu `AI_DATABASE_URL` khi chạy trực tiếp và cảnh báo thiếu URL chat. File thử riêng với addon chat và fallback tắt qua kiểm tra. Không chép các cổng thử tạm vào cấu hình vận hành.

## Kết quả P5.1–P5.3 trước P6

**Đã kiểm thử P5 sau commit `15b9aa6` bằng PostgreSQL 14.25, Qdrant 1.21.0 và BGE-M3 thật.** Không chạy Docker và không sửa cấu hình riêng của máy. Đã bổ sung `ceca config check`, hai bài kiểm tra CLI và một bài kiểm tra tìm kiếm đa ngôn ngữ qua worker.

### Kiểm thử P5

- `ceca config check --json` trên host báo thiếu `AI_DATABASE_URL` và cảnh báo chưa có `AI_PROVIDER_URL` hoặc `AI_CHAT_PROVIDER_URL`. Compose cấp địa chỉ database trong container. Khi chạy trực tiếp phải cấu hình database riêng. File thử chỉ bật knowledge, tắt fallback và đã qua kiểm tra. Chưa gọi LLM chat.
- Trên WSL, 13/13 bài trong checkout qua, không bỏ qua bài nào. Chạy thêm 4 bài ranh giới trong trình thông dịch sạch và 61 bài runtime, modules, lifecycle, addon settings từ `04d0be7`. Không đưa các file cũ trở lại repo. Wheel cài thành công trong môi trường riêng và `pip check` qua.
- BGE-M3 dùng bản ONNX INT8 trên CPU qua HTTP cục bộ, đầu ra 1024 chiều. Worker lập lại chỉ mục ba tài liệu tiếng Việt. Với câu hỏi tiếng Anh về hạn hoàn tiền, tìm kiếm từ khóa không có kết quả. Tìm kiếm kết hợp xếp đúng tài liệu ở vị trí đầu. Đổi workspace hoặc thu hồi quyền loại tài liệu khỏi kết quả.
- Đợt kiểm tra riêng qua API và CLI thay tài liệu từ 14 thành 30 ngày. Qdrant giữ đúng một điểm sau thay phiên bản và sau reindex. Sau khi thu hồi tài liệu, tìm kiếm không còn kết quả và số điểm về 0. Đây là kiểm tra chức năng với dữ liệu tổng hợp, chưa đo chất lượng trên kho tài liệu doanh nghiệp.
- Xem [cách chạy lại](P5.md#4-kiểm-thử-tự-động-khi-được-yêu-cầu). Vẫn cần thử trên bản sao dữ liệu cũ. Không mặc định chạy Docker.

Mở [hướng dẫn kiểm thử P5](P5.md) và [cấu hình mẫu](ceca.conf.example). Máy này đã có `ceca.conf` riêng ở gốc repo. Giữ file đó, không chép mẫu đè lên. Các giá trị cục bộ về addon, URL công khai, đường dẫn và host đã được chuyển từ `runtime.env`. File cũ vẫn còn nhưng Compose mới đọc `ceca.conf`.

| Phạm vi | Đã triển khai | Cần kiểm tra tiếp |
|---|---|---|
| P5.1 | SQLAlchemy 2.0.59 ánh xạ model, CRUD, domain, truy vấn quan hệ và pool. Giữ API `ceca_center.orm`, ACL, record rules, `_inherit` và hook PostgreSQL. | Kiểm tra nâng cấp trên bản sao dữ liệu cũ. Alembic mới được đánh giá, chưa cài hay tạo revision. |
| P5.2 | Tách `embedding` và `vector_qdrant`. Knowledge 1.4 phụ thuộc cả hai. Cấu hình triển khai tập trung ở `ceca.conf`. | Xác nhận URL, quyền truy cập, model và số chiều embedding thực tế. Compose đã sửa nhưng chưa chạy. |
| P5.3 | Tìm kiếm lai bằng RRF, kiểm tra lại quyền trong PostgreSQL, hàng đợi đồng bộ vector có retry, CLI status và reindex theo workspace. | Thử chuyển model và phục hồi trên bản sao kho tài liệu thực tế. Chưa đo chất lượng tìm kiếm hoặc tải thực tế. |

### Kết quả lịch sử trước khi thêm lệnh kiểm tra cấu hình

- Đợt gần nhất có 10 test trong checkout qua trên WSL với PostgreSQL và Qdrant 1.21.0 thật. Embedding dùng vector kiểm thử hai chiều. Đã thử thu hồi quyền, lỗi kết nối, fallback, reindex, xóa vector và rollback ORM cùng audit.
- Chạy riêng 4 test ranh giới và 81 test hồi quy từ bản Git trích ra thư mục tạm. Đã điều chỉnh helper nạp knowledge và kỳ vọng phiên bản 1.4 trong bản tạm. 85 test này không nằm đầy đủ trong checkout hiện tại. Lỗi cấu hình addon tùy chỉnh ở lượt đầu đã được sửa và chạy lại thành công.
- Đã build wheel và cài vào môi trường Linux mới. `pip check` và `ceca addons plan` đã qua. CLI đọc file cấu hình riêng, nâng cấp database trống và trả về trạng thái cùng số tài liệu đưa vào hàng đợi. Lượt CLI đó dùng workspace trống.
- Không chạy Docker, không gọi model thật, không nâng cấp database đang phục vụ. PostgreSQL và Qdrant thử nghiệm do trợ lý mở trong WSL đã dừng trước yêu cầu cuối. Thư mục tạm còn tại `/tmp/ceca-p5.NogyAr` nếu WSL chưa dọn. Không phụ thuộc vào thư mục này cho cài đặt mới.

### Danh sách kiểm tra khi chuyển sang môi trường đích

1. Kiểm tra cấu hình trên bản thử riêng, nhất là `AI_DATABASE_URL`, `AI_DATA_DIR`, `AI_REGISTRY`, URL embedding và Qdrant. Xem [P5.md](P5.md) trước khi chạy lệnh. Không dùng khóa hoặc tài liệu khách thật.
2. Dùng một tài liệu có câu trả lời đã biết, kiểm tra cả tìm theo từ khóa và hỏi bằng cách diễn đạt khác. Đối chiếu nguồn, đổi workspace rồi thu hồi quyền. Kiểm tra số liệu bằng `ceca vectors status`.
3. Kiểm tra tài liệu có trước P5 bằng `ceca vectors reindex` ở từng workspace được phép. Lệnh chỉ xếp hàng. Worker phải chạy để xử lý. Giữ collection cũ cho đến khi xác minh bộ mới.
4. Trước khi đưa lên VPS, kiểm tra quyền đọc file cấu hình của UID 10001, endpoint embedding từ container, volume Qdrant và phương án phục hồi. Đợt này chưa kiểm thử các phần đó.

## Lịch sử trước P5

**Đã tách services** — Xem [bản đồ addon](ADDONS.md#phạm-vi-addon). Worker, audit và streaming nằm trong core/orchestration. RAG thuộc knowledge. Duyệt dữ liệu và mẫu phát hành thuộc datasets. Đã đổi lệnh nhập Markdown và cách tính mã băm của bản phát hành mới.

**Cập nhật phạm vi** — CECA chỉ chạy profile `generic`. Đã gỡ tích hợp ERP và bộ mã huấn luyện ngoại tuyến. Giữ Odoo 19 làm tài liệu tham khảo cho ORM, phân quyền và vòng đời addon. ODOO.md là tài liệu lịch sử. Dùng PostgreSQL riêng cho CECA, không tái sử dụng hàng đợi ERP cũ.

## Chuẩn thư mục và SQL đã triển khai

Xem [quy ước và cách kiểm thử](ADDONS.md#chuẩn-thư-mục-và-sql). Sáu addon ai_base, chat, knowledge, workflow, feedback và datasets đã tách SQL trực tiếp vào persistence, schema hoặc migration. View ORM ở models. Scaffold tạo riêng models.py. SQL quản lý addon thuộc core/lifecycle.py, phiên đăng nhập thuộc runtime/identity.py, queue và trace thuộc Store.

Knowledge dùng `service.enqueue` cho hai đường nạp tài liệu. Đọc nguồn qua `knowledge.document` và `knowledge.request_source` theo workspace thật. Đã bỏ đăng ký hai model nội bộ `knowledge.provenance` và `knowledge.provenance_write`. Bảng cũ vẫn giữ nguyên. Nếu addon ngoài repo gọi các model này, chuyển sang model tài liệu hoặc luồng nạp qua service.

Bộ test cũ đã được đánh dấu xóa trong checkout trước đợt này. Các test mới trong repo là `test_sql_boundaries.py` và `test_knowledge_scope.py`. Bước tiếp theo đề xuất là chuyển dần CRUD trên bảng cũ sang ORM khi đảm bảo tương đương về quyền và giao dịch. Chưa thay đổi triển khai Docker hay dữ liệu khách hàng.

**Mốc P4 trước đó** — P4.1 và P4.2 đã triển khai, P4.3 có kiểm tra dependency tự động. Xem kết quả và giới hạn ở mục P4 cuối tài liệu. Các roadmap P3 bên dưới là lịch sử và backlog. Checkout đang có nhiều thay đổi từ các đợt trước; không reset hoặc ghi đè khi tiếp tục.

## Hướng đã chọn

- CECA Center là template AI dùng lại cho nhiều lĩnh vực. Tham khảo vòng đời module, registry, quyền và menu của Odoo 19. Giữ core nhỏ, đặt tính năng dùng chung trong `ceca_center/addons`, nghiệp vụ từng khách trong `custom_addons`.
- Giao diện chính là terminal. `ceca` mở TUI tương tác bằng Textual. Lệnh CLI và JSON phục vụ automation. Giữ API để tích hợp. CLI, TUI và API dùng chung nghiệp vụ và quyền.
- Triển khai gọn trên một VPS với PostgreSQL và một worker. Chưa cần Redis hay Celery. Chỉ mở rộng ORM khi có nhu cầu cụ thể từ addon hoặc giao diện.

## Đã làm đến đâu

| Phạm vi | Đã có | Đọc tiếp |
|---|---|---|
| Nền tảng | Đổi package ai_center thành ceca_center, quản lý phụ thuộc, cài/gỡ/nâng cấp, scaffold, ORM, kế thừa model, quyền và workspace | [Addon](ADDONS.md) · [ORM](ORM_SECURITY_AI.md) |
| P1.1–1.3 | OpenAI, Gemini, Anthropic, Ollama, agent khai báo bằng Python, prompt, memory, RAG, tool đọc và xác nhận thao tác ghi | [AI Framework](AI_FRAMEWORK.md) · [Tutor](custom_addons/tutor/__init__.py) |
| P1.4–1.6 | Workflow phân nhánh, chờ duyệt, lưu tiến độ, retry, phục hồi và báo cáo token, chi phí ước tính, lỗi | [Vận hành](OPERATIONS.md) |
| P2 · Terminal | Lệnh ceca, TUI, menu do addon đăng ký theo quyền, tổng quan, chat một lượt, danh sách workflow, thống kê và chủ đề học tập | [CLI](ceca_center/cli.py) · [TUI](ceca_center/tui.py) · [Menu mẫu](custom_addons/study/tui.py) |
| P2 · Thực thi và cấu hình | Bước External gọi agent hoặc adapter async, chống tạo run trùng bằng request ID, đối soát kết quả chưa rõ, cấu hình model và API key mã hóa theo tenant/workspace | [Terminal và secrets](TERMINAL.md) · [Flow mẫu](custom_addons/study_review/__init__.py) |

Hai roadmap trước dùng trùng mã P2.2 và P2.3. Cả nhóm terminal lẫn nhóm thực thi và cấu hình đều đã được triển khai.

## Ghi chú phiên P3

Không chạy Docker, build hoặc test container trên máy phát triển này theo yêu cầu của người dùng. Chỉ kiểm tra tĩnh hoặc sử dụng máy staging riêng khi được phép.

**Ưu tiên khi làm P3** — Tạm dừng phát triển giao diện, tập trung core CECA. P3.5.1–4 đã triển khai [constraints, fields_get, cache sau savepoint và Rule](ORM_SECURITY_AI.md), [depends_min, kiểm cú pháp migration và history](ADDONS.md#cli). Lượt kiểm tra khi đó trên PostgreSQL riêng qua WSL đạt 64 test, 1 test Gradio chạy riêng cũng qua. Chưa cập nhật container đang phục vụ. Các mục giao diện dưới đây là lịch sử và backlog.

**P3.5.5–7 đã triển khai** — [Điều phối agent, ngân sách và đánh giá](AGENT_OPERATIONS.md). ai_base 1.3, workflow 1.2, study_review 1.2. Test PostgreSQL riêng trên WSL đạt 67 bài, 1 bài Gradio cần môi trường riêng. Chưa nâng cấp Docker đang chạy, chưa gọi model thật.

**P3.6.1–3** — [CLI host, backup, restore và deploy](VPS.md) đã triển khai. Kiểm thử Docker trên project mới, khôi phục PostgreSQL và volume sang project trống, từ chối ghi đè, thử nâng cấp kèm backup. Script tái lập ở [compose_smoke.py](tests/compose_smoke.py). Dùng image cache, không gọi model thật. Bộ test WSL qua 70 bài và 1 bài Gradio ở môi trường riêng. Không nâng cấp DB CECA đang phục vụ. Open WebUI dùng image Docker chính thức khóa v0.14.3-slim, không cần fork. Xem cảnh báo trong [OPEN_WEBUI.md](OPEN_WEBUI.md).

**Tiếp theo đề xuất P3.6.4–6** — Tách khóa mã hóa và credential, hỗ trợ xoay khóa có thử khôi phục. Báo cáo khoản giữ chỗ chưa có usage, đối soát chi phí và cảnh báo. Đo tải đồng thời, thời gian restore và ngưỡng tài nguyên trên VPS staging.

**Cập nhật P3.1** — Ưu tiên [Open WebUI Docker cô lập](OPEN_WEBUI.md) ở 3100, đã gỡ Gradio và test tương ứng. Dùng cả compose.yaml và compose.webui.yaml. Chỉ gateway giữ service key CECA. Chưa có ánh xạ từng người dùng, chọn agent hay xác minh model thật.


Đọc [skill của repo](.agents/skills/ceca-center-addon/SKILL.md) và [TERMINAL.md](TERMINAL.md) trước khi tiếp tục.

1. **P3.3 · Đã triển khai.** [RecordList và ConfirmForm](ceca_center/tui_views.py) dùng cho chủ đề và workflow. Tìm kiếm và phân trang ở backend, lọc trạng thái workflow, form một trường và xác nhận tạo chủ đề. Test terminal 48×18 với tiếng Việt, 日本語 và thu hồi quyền khi F5. CLI thuần liệt kê 17 addon.
2. **P3.1 · Chat tương tác.** Hiện mỗi câu hỏi độc lập và trả kết quả khi sinh xong. Thêm streaming, Markdown, hiển thị code, lịch sử nhiều lượt, chọn agent và hủy yêu cầu. Tái sử dụng [ChatGraph](ceca_center/addons/chat/graph.py), kiểm tra quyền nguồn và giải phóng lease khi hủy.
3. **P3.2 · Quản trị trên TUI.** Bổ sung quản lý addon, provider, model, cấu hình, workflow và job. Ưu tiên xem trạng thái và duyệt đúng revision. Thay đổi module vẫn cần quy trình dừng worker, backup và khởi động lại.
4. **Để sau** — Remote client qua HTTPS, củng cố ORM theo nhu cầu, triển khai VPS và đánh giá chất lượng AI.

## Kiểm chứng và lưu ý vận hành

- Lượt P4 gần nhất trên WSL với PostgreSQL 14 riêng, Python 3.12 và extra tui đạt **88/88 test**. Đã kiểm wheel ngoài checkout, cấu hình addon, rollback và cách ly persistence. TUI được suite kiểm bằng bàn phím giả lập. Xem chi tiết P4 ở cuối tài liệu.
- Chưa kiểm thử provider tính phí thật. Lượt P4 không chạy Docker hoặc deploy. Các kết quả Docker ở mục P3 là lịch sử.
- Để chạy lại trên Linux/WSL, dùng virtualenv và `python -m pip install -e '.[tui]'`. Đặt `AI_TEST_DATABASE_URL` trỏ PostgreSQL thử nghiệm riêng rồi chạy `python -m unittest discover -s tests`. Dùng `ceca addons list --json` để xem manifest mà không cần mở app.
- TUI cục bộ chỉ dành cho người vận hành tin cậy. Không chạy thêm `ceca worker` khi API đã có worker. Không ghi key vào repo. Sao lưu khóa chính riêng với PostgreSQL. Với volume cũ có cả user và database tên ai_center, giữ project Compose và đặt `CECA_DB_NAME=ai_center` trước khi khởi động.
- Khi run ở trạng thái `uncertain`, đối soát với dịch vụ ngoài trước khi reconcile. Không tự gửi lại. Timeout không cưỡng bức dừng được Python bị treo. Số liệu thiếu token hoặc đơn giá không được tính là chi phí bằng 0.

Cập nhật điểm dừng, kết quả kiểm thử và việc tiếp theo ở cuối mỗi đợt triển khai.

## P4.1–P4.3 · Triển khai hiện tại

P4.1 đã tách cấu hình nghiệp vụ khỏi settings.py. Manifest của ai_base, knowledge,
chat, feedback và datasets trỏ tới __settings__.py literal; core/settings.py ghép
Settings frozen dataclass. Giữ constructor, dataclasses.replace, tên AI_* và ẩn
secret khỏi repr. Hỗ trợ custom_addons không cần sửa core, metadata chủ sở hữu,
kiểu dữ liệu, giới hạn, URL, cặp tham số và path tương đối theo addon. Catalog đọc
mọi khai báo trên đĩa, không import addon hoặc truy cập DB. Xem hợp đồng trong ADDONS.md.

P4.2 đã chuyển reservation upload khỏi Store sang Uploads.reserve của knowledge.
KnowledgeRepository.enqueue gom queue, reservation, audit và provenance trong một
transaction. Hook registry.job(admit=..., receipt_fields=...) giữ core không biết
schema upload và không chạy lại admission khi replay. request_sources chuyển từ
migration nền sang repository knowledge. Bản cài core rỗng không tạo bảng nghiệp vụ
knowledge. Dùng nguyên bảng và dữ liệu cũ, không đổi tên hay tạo bảng song song.
Knowledge tăng từ 1.2 lên 1.3; register hỗ trợ cả cài mới và schema đã tồn tại.

P4.3 có core/architecture.py kiểm AST import tuyệt đối/tương đối, dependency trực
tiếp và core không import addon, chạy tự động trong test_addon_boundaries. Không
phân tích import động; registry và test import trong tiến trình sạch vẫn cần thiết.

Đã khôi phục .venv Windows bằng Python 3.12, cài requirements, extra Textual và
package editable; pip check và CLI được kiểm tra. Linux dùng môi trường riêng
/tmp/ceca-p4-20261221-venv, UV_PROJECT_ENVIRONMENT và uv run --no-project với Python
3.12. PostgreSQL 14 tạm ở /tmp/ceca-p4-20261221-pg, cổng loopback 55441, không dùng
DB đang phục vụ. Đã đọc source Odoo 19 modules/module.py và addons/base/models/res_config.py.

Kiểm chứng: toàn suite 88/88 qua trong 41.902 giây. Sau khi bổ sung kiểm tra nâng
knowledge 1.2 → 1.3 giữ nguyên request_sources/provenance, cả 6 test persistence
chạy lại đều qua. Bao gồm replay, conflict, sai tenant/owner/workspace/role, hết hạn,
rollback provenance, reservation đồng thời và receipt khi recover. Bốn test cấu
hình kiểm legacy env, custom addon không import code, secret repr, kiểu và giới hạn.
Đã sửa lỗi Registry.job đăng ký độc lập chưa có Store; test_modules 5/5 và full suite qua.

Wheel đã build lại và giải nén vào /tmp/ceca-p4-20261221-installed. Kiểm ngoài checkout
xác nhận đủ 5 declarations, templates, dataset contract hash, dataclasses.replace và
discovery custom addon. Kiểm AST, compileall và git diff --check qua. .venv Windows
đã cài package editable, pip check qua, ceca addons list --json liệt kê 17 addon.
Không chạy Docker, không reset Git, không gọi provider thật. Bộ kiểm AST chưa phân
tích import động; chưa deploy hoặc nâng cấp database đang phục vụ.
PostgreSQL thử nghiệm của đợt P4 đã dừng sau khi kiểm chứng; không xóa dữ liệu thử.

Dọn các file Linux còn sót trong .venv bị automatic approval review chặn (blocked by
policy); giữ nguyên các file đó. Python Windows, dependencies và CLI đã hoạt động.
