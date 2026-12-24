# Điều phối agent, hạn mức và đánh giá

## Chuẩn bị

Dùng profile generic và PostgreSQL. Backup và dừng worker trước khi chạy `ceca addons upgrade`. Xem [vòng đời](ADDONS.md), [quyền](ORM_SECURITY_AI.md) và [lệnh vận hành](OPERATIONS.md). Phiên bản mới gồm ai_base 1.3, workflow 1.2 và study_review 1.2. Mẫu cần `ceca addons install study_review`. Kiểm tra model, key và workspace trước khi chạy. Ví dụ dưới gọi model thật nếu có cấu hình và có thể phát sinh phí.

## P3.5.5 · Nhiều agent trong cùng workflow

```bash
echo '{"question":"Giải thích trợ từ は trong 日本語"}' | ceca workflow start study.review_answer --request-id lesson-43
ceca workflow show ID
```

[Xem addon mẫu](custom_addons/study_review/__init__.py). Agent study.draft soạn câu trả lời. study.reviewer nhận câu hỏi và nội dung draft.answer. Mỗi bước do worker thực hiện riêng, lấy quyền của chủ run và kiểm tra lại role của flow và agent. Kết quả sau mỗi bước được lưu trong ai_runs, có thể đọc qua show. Quản lý dữ liệu này như lịch sử hội thoại.

- Tạo agent bằng register_agent trước khi đăng ký Flow. External dùng tên agent cố định. Chỉ truyền trường đã khai báo trong inputs. map_inputs là hàm thuần đồng bộ, có thể được gọi hai lần khi kiểm tra và chạy. Không gọi mạng hoặc thay đổi dữ liệu ở đây.
- result_schema là lớp Pydantic. Dùng để kiểm tra và lọc trường trước khi checkpoint và khi reconcile. Mẫu chỉ giữ answer. Dữ liệu đầu ra vẫn là nội dung không tin cậy. Không dùng làm tên tool, lệnh SQL hoặc quyền duyệt.
- Nếu schema agent có request_id, worker gán UUID của thao tác. Giữ request ID của lệnh start ổn định khi gửi lại. Không tự chạy lại bước uncertain. Kiểm tra kết quả phía dịch vụ trước khi reconcile. Lỗi ngân sách trước gửi được ghi failed để chủ run xử lý rồi retry.
- max_steps giới hạn số lần chuyển trạng thái, kể cả duyệt. max_tokens và max_microusd giới hạn tổng ước tính cho các bước agent qua ChatGraph của một run, kể cả qua ngày UTC. Mặc định 0 là không giới hạn ngân sách. Giới hạn 64 KiB trên dữ liệu run vẫn áp dụng. Chưa hỗ trợ phân nhánh chạy đồng thời.

## P3.5.6 · Chọn provider và ngân sách

Mẫu ceca.conf cho hai addon provider đã bật. Chỉ cấu hình fallback nếu cả hai đích được phép nhận dữ liệu này. Ví dụ đơn giá minh họa, điền theo hợp đồng thực tế.

```dotenv
AI_AGENT_POLICIES={"study.draft":{"providers":["openai","ollama"],"daily_tokens":80000,"daily_microusd":500000}}
AI_OPENAI_INPUT_USD_PER_M=1
AI_OPENAI_OUTPUT_USD_PER_M=3
AI_OLLAMA_INPUT_USD_PER_M=0
AI_OLLAMA_OUTPUT_USD_PER_M=0
```

Đây là chính sách của deployment. Khởi động lại API và worker sau khi sửa. Tên chat áp dụng cho chat thường. Khi không khai báo danh sách, agent giữ provider hiện có. Chỉ thử đích kế tiếp nếu cấu hình thiếu hoặc kết nối chưa thiết lập và chưa phát delta. Không đổi đích sau HTTP lỗi, read timeout hoặc stream bị ngắt. `ceca metrics --hours 24` xem lỗi, độ trễ và usage theo provider, model và agent. Đây là số liệu từ các lần gọi, không phải kiểm tra kết nối chủ động.

Đặt hạn mức theo workspace với role config_admin. Ví dụ 2 USD và 200 nghìn token mỗi ngày UTC:

```bash
echo 2000000 | ceca config set ai_base.daily_microusd
echo 200000 | ceca config set ai_base.daily_tokens
```

Một USD bằng 1.000.000 micro-USD. Giới hạn agent theo từng tenant và workspace. Mọi hạn mức đang bật phải đồng thời đủ. Không có giá khi bật hạn mức tiền sẽ chặn gọi. Giá theo provider, không phân biệt tier, cache hoặc nhiều model cùng hãng. Cấu hình giá phù hợp trước khi bật.

PostgreSQL khóa theo tenant/workspace trong giao dịch giữ chỗ, nhả khóa trước I/O. Mức giữ chỗ dùng số byte JSON UTF-8 cộng 16 mỗi tin nhắn và trần output. Khi có usage, thay bằng số thực tế. Thiếu usage hoặc worker chết có thể để lại khoản đang giữ trong ai_spend. Không tự xóa khi chưa đối soát. Đơn vị ngày tính theo thời điểm giữ chỗ. Không hồi tố các lượt không bật bất kỳ hạn mức nào. Đây là kiểm soát ước tính, hóa đơn thực tế có thể cao hơn. Không bao gồm embedding, adapter tự gọi mạng hoặc gọi provider ngoài ChatGraph.

## P3.5.7 · Đánh giá hồi quy

Cấp role ai_evaluator cùng service_user và role của agent cho tài khoản thử nghiệm. Chỉ chạy bộ dữ liệu đã rà soát trên workspace riêng. Từng lần chạy ghi lịch sử chat như lượt hỏi thông thường và tiêu ngân sách. Không dùng agent có tác dụng phụ.

```bash
ceca eval run study.basics
ceca eval history study.basics
# Sau khi thay prompt hoặc model, chạy lại cùng suite
ceca eval run study.basics
ceca eval compare study.basics
```

Khai báo tối đa 50 Case cho mỗi suite qua registry.ai.evaluations.add trong addon. Đầu vào phải đúng schema, không đưa conversation_id hoặc request_id. contains bắt buộc tất cả chuỗi con, excludes cấm mọi chuỗi đã nêu, không phân biệt hoa thường. Đây là kiểm tra xác định, không xác nhận độ đúng ngữ nghĩa. Giữ nguyên tên case khi so sánh cùng bài, đổi tên hoặc phiên bản suite nếu thay đề hoặc tiêu chí.

Với RAG, thêm `cited_titles=("North",)` để kiểm tra nguồn trả về và trích dẫn. Dùng `contains=(), expect_no_evidence=True` riêng cho câu ngoài phạm vi. Chỉ lỗi 422 `insufficient_evidence` trước khi ghi nhận bất kỳ lần sinh nào mới đạt. Lỗi quyền dừng toàn bộ lượt đánh giá. Xem [bộ mẫu rag.grounding](P6.md) và [khai báo addon](custom_addons/rag_benchmark/__init__.py).

run trả JSON và exit 1 nếu có case không đạt. history trả 20 báo cáo mới nhất theo tenant, workspace, subject và suite. compare đối chiếu hai báo cáo mới nhất theo tên case. Xem `scores_before`, `scores_after` và từng cặp `checks_before`, `checks_after`. Mẫu số của mỗi chỉ tiêu chỉ tính các case đã chấm chỉ tiêu đó. Case lỗi dịch vụ vẫn trượt tổng thể.

Báo cáo chứa thời gian, model, token và chi phí nếu có. `prompt_hash` dùng chỉ dẫn hệ thống của chat hoặc prompt đã đăng ký của agent. `embedding_hash` phản ánh URL, tên model và số chiều cấu hình khi tìm kiếm vector. Đổi trọng số sau cùng một URL và tên sẽ không đổi hash. So sánh với báo cáo cũ thiếu metadata có thể cho thấy thay đổi do bổ sung trường. Bảng ai_evaluations không lưu nội dung câu hỏi, câu trả lời, tiêu đề tài liệu, URL hay khóa.

## Đối chiếu Odoo 19

Tham khảo [ir.actions.server](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_actions.py) để xâu chuỗi hành động, [ir.cron](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_cron.py) để lưu tiến độ và xử lý lỗi, [ir.config_parameter](https://github.com/odoo/odoo/blob/19.0/odoo/addons/base/models/ir_config_parameter.py) để tổ chức cấu hình. Việc giữ ngân sách, đánh giá và chuyển provider là cơ chế riêng của CECA.
