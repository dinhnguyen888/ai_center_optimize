# AI Engineer tại EPAM Systems

Nguồn JD: nội dung người dùng cung cấp. Chế độ làm việc, quyền lợi và địa chỉ ứng tuyển được lưu theo bài đăng, chưa xác minh tình trạng tuyển dụng. Phần đối chiếu CECA Center và đề xuất bên dưới là nhận định cho dự án, không phải yêu cầu bổ sung của EPAM.

## Thông tin tuyển dụng

**[HYBRID/REMOTE] WE'RE HIRING | AI ENGINEER | EPAM SYSTEMS**

EPAM là công ty công nghệ toàn cầu, chuyên về software engineering, digital engineering, cloud & AI, với các dự án quốc tế. Hiện EPAM Vietnam đang tìm kiếm AI Engineers tham gia các dự án cho khách hàng.

### Tech stack

- Must-have: Python | LLM | OpenAI | RAG | Fluent English communication.
- Nice-to-have: MLE (Machine Learning Engineering).

### Requirements

- Có kinh nghiệm với Python, FastAPI và Backend Development.
- Có kinh nghiệm thực tế với OpenAI / Azure OpenAI APIs.
- Có kinh nghiệm triển khai RAG, sử dụng LangChain / LangGraph và Agent Orchestration.
- Hiểu về tool calling, agent state management và LLM security.
- Tiếng Anh thành thạo cả 4 kỹ năng; phỏng vấn bằng tiếng Anh.

### Benefits

- Làm việc linh hoạt: Hybrid tại HCM và HN, 1 ngày onsite/tuần; Remote ở các tỉnh thành khác.
- 1-month sign-on bonus, lương tháng thứ 13.
- 19+ ngày phép năm và 30 ngày sick leave.
- Bảo hiểm sức khỏe premium cho nhân viên và 2 thành viên gia đình.
- Lộ trình thăng tiến rõ ràng.
- Truy cập 25,000+ learning resources, bao gồm LinkedIn Learning, Udemy và nhiều nền tảng khác.
- Môi trường áp dụng mạnh AI và modern engineering practices.

### Ứng tuyển

Gửi CV đến [my_tran@epam.com](mailto:my_tran@epam.com).

## Đối chiếu với CECA Center

Đối chiếu theo [README](README.md), [bàn giao](HANDOFF.md), [AI framework](AI_FRAMEWORK.md) và mã nguồn hiện tại. Tính năng trong repo chưa đủ để kết luận người ứng tuyển có kinh nghiệm vận hành production hoặc đáp ứng toàn bộ JD.

| Yêu cầu trong JD | Hệ thống hiện tại | Cần chứng minh hoặc bổ sung |
|---|---|---|
| Python, FastAPI, backend | Có API, xác thực, phân quyền tenant/workspace, PostgreSQL, queue và streaming SSE. | Trình bày được thiết kế transaction, xử lý đồng thời, timeout, hủy yêu cầu và kiểm thử. |
| OpenAI / Azure OpenAI APIs | Có addon OpenAI và adapter HTTP tương thích Chat Completions qua `httpx`. Bản bàn giao ghi chưa thử provider tính phí thật. | Chạy thử với dịch vụ thật trong ngân sách cho phép, lưu kết quả đã loại bí mật. Azure OpenAI cần đánh giá riêng; không mặc định đổi base URL là đủ. |
| RAG | Có PostgreSQL full-text search, Qdrant tùy chọn, embedding qua provider và kiểm tra quyền nguồn. | Chuẩn bị corpus có nguồn hợp lệ, bộ câu hỏi đánh giá và kết quả đo chất lượng truy xuất, câu trả lời. |
| LangChain / LangGraph, orchestration | Có `StateGraph` cho chat và workflow riêng hỗ trợ phân nhánh, chờ duyệt, retry, phục hồi. | Demo được một ca nhiều bước, giải thích ranh giới giữa graph chat và workflow nghiệp vụ. LangGraph đã phù hợp với cách viết LangChain / LangGraph trong JD. |
| Tool calling | Có registry tool, schema, quyền và xác nhận thao tác ghi. Agent hiện chọn tool bằng code server trong `prepare`. | Bổ sung vòng lặp model đề xuất tool call nếu muốn chứng minh function calling qua API; không mô tả cơ chế hiện tại thành LLM tự chọn tool. |
| Agent state management | Hội thoại, lease và workflow state được lưu trong PostgreSQL. Graph chat gọi `compile()` chưa gắn checkpointer. | Giải thích cách chống chạy trùng và phục hồi hiện tại; chỉ thêm checkpoint LangGraph khi cần tiếp tục graph tại bước đã lưu. |
| LLM security | Có quyền phía server, kiểm tra quyền nguồn khi streaming, giới hạn tài nguyên và bước duyệt tool ghi. | Kiểm thử prompt injection qua tài liệu, gọi tool vượt quyền, rò rỉ dữ liệu giữa tenant và thu hồi quyền trong phiên. |
| Tiếng Anh | Không thể đánh giá từ code hoặc JD. | Chuẩn bị CV, demo và phần giải thích kiến trúc bằng tiếng Anh; luyện trao đổi yêu cầu và xử lý câu hỏi kỹ thuật. |
| MLE, điểm cộng | Có các phần dataset và finetune trong repo, chưa đủ để kết luận đã có quy trình MLE hoàn chỉnh. | Ưu tiên đánh giá có thể chạy lại, quản lý phiên bản dữ liệu và so sánh kết quả trước/sau thay đổi. |

## Đề xuất bổ sung phù hợp với hệ thống

Các mục này chưa được triển khai trong đợt cập nhật tài liệu này. Giữ kiến trúc một VPS, PostgreSQL và một worker theo hướng hiện tại của dự án.

1. **Hoàn thiện demo OpenAI và tool calling trước.** Tận dụng `httpx`, Pydantic và registry tool. Model đề xuất tên tool cùng arguments, server kiểm tra schema và quyền, chạy tool rồi gửi kết quả lại cho model. Giới hạn số lần gọi và thời gian toàn lượt; tool ghi tiếp tục cần người dùng duyệt. Cơ chế này theo luồng trong [OpenAI Docs](https://developers.openai.com/api/docs/guides/function-calling). Chọn API và model hỗ trợ chức năng cần demo, kiểm tra tương thích trước khi sửa adapter.
2. **Đánh giá RAG bằng bộ dữ liệu cố định.** Tạo tập câu hỏi kèm nguồn đúng, có cả câu không đủ bằng chứng và câu bị giới hạn quyền. Đo retrieval recall@k, độ đúng của trích dẫn, độ trễ và chi phí. Chạy lại sau khi đổi chunking, embedding hoặc prompt. Dùng Qdrant tùy chọn đang có khi đánh giá tìm kiếm ngữ nghĩa.
3. **Thử checkpoint PostgreSQL khi cần resume graph.** Đánh giá `langgraph-checkpoint-postgres` trong luồng thử nghiệm riêng, xác nhận tương thích phiên bản đang dùng. Checkpointer lưu trạng thái graph theo bước, khác với lưu lượt hội thoại hoàn chỉnh. Ràng buộc thread với tenant, người dùng và workspace ở server; thiết kế chống lặp side effect khi resume. Tham khảo [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence).
4. **Bổ sung quan sát và kiểm thử tự động.** Trước hết tận dụng metrics token, chi phí và lỗi hiện có; nối request ID qua API, graph, tool và workflow. Thiết lập CI chạy bộ test với PostgreSQL riêng. Chỉ thêm OpenTelemetry hoặc công cụ tracing khi cần quan sát xuyên dịch vụ; loại secret và dữ liệu nhạy cảm khỏi trace.
5. **Đánh giá Azure OpenAI sau demo OpenAI.** Nếu muốn mở rộng kinh nghiệm cloud, thêm adapter riêng khi xác nhận được endpoint, xác thực và API của môi trường Azure đích. Kiểm thử streaming, lỗi, timeout và thống kê usage qua cùng giao diện provider. Đây là đề xuất mở rộng; JD dùng cách viết OpenAI / Azure OpenAI, chưa khẳng định phải có cả hai.

Chức năng dùng chung thuộc `ceca_center/addons`; kịch bản demo thuộc `custom_addons`. Chưa có nhu cầu cụ thể để thêm Redis, Celery hoặc Kubernetes vào phạm vi này.

## Demo và CV để ứng tuyển

Demo nên dùng CECA để nhận một câu hỏi, truy xuất tài liệu đúng quyền, gọi một tool đọc và trả lời có nguồn. Thêm một tình huống cần duyệt thao tác ghi và một tình huống thất bại như provider timeout hoặc nguồn bị thu hồi quyền. Trình bày được cách phát hiện lỗi, trạng thái đã lưu và cách tiếp tục an toàn.

Với JD EPAM này, nên dùng CV tiếng Anh vì bài đăng yêu cầu giao tiếp thành thạo cả 4 kỹ năng và phỏng vấn bằng tiếng Anh. Giữ bản tiếng Việt để dùng cho vị trí khác.

Trong CV, ưu tiên phần Python/FastAPI backend, RAG, LangGraph, tool permissions và xử lý trạng thái. Chỉ ghi chức năng đã trực tiếp làm, phân biệt demo cá nhân với dự án khách hàng. Chưa chạy dịch vụ thật thì mô tả đã xây adapter và kiểm thử bằng mock; chỉ đưa số liệu độ trễ, chi phí hoặc chất lượng khi có kết quả đo.
