# AI Center cho Odoo

Repo có bốn thư mục chính:

```text
odoo_addons/
  ai_intergration/       # Kết nối AI, quyền người dùng và MCP cho sale.order
  ai_chatbot/            # Chat bằng OdooBot trong Discuss
ai_center/
  main.py               # Khởi tạo FastAPI và worker
  middleware.py         # Bearer, giới hạn request và xử lý lỗi
  settings.py           # Đọc và kiểm tra cấu hình AI_*
  routes/               # HTTP: requests, documents, samples, health
  services/             # Qwen, Codex, RAG, MCP, queue và audit
  models/               # Pydantic schemas, SQLite store và migrations
  config/               # Cấu hình mẫu
  systemd/              # Service unit mẫu
  requirements.txt      # Thư viện API
  docs/                 # Tài liệu và báo cáo cũ, được Git ignore
finetune/
  nightly.py            # Audit/sample → XML → Codex → JSONL, có checkpoint
  export.py             # Lệnh chạy hoặc tiếp tục một lượt trích xuất
  nightly-export.sh     # Wrapper chạy bằng tài khoản ai-center
  releases.py           # Metadata model và bản có thể quay lại
  dataset.py            # Sinh train/dev theo nhóm, loại câu trong eval
  evaluate.py           # Đóng băng eval thật, chạy baseline và so điểm
  train.py              # Unsloth QLoRA trên GPU Colab
  colab.ipynb           # Notebook huấn luyện và xuất GGUF
script/
  install-odoo.sh        # Docker + PostgreSQL + Odoo 18 + kích hoạt hai addons
  install-ai-center.sh   # Venv, thư viện, Qwen, Qdrant và Codex
  deploy.sh              # Cài và kết nối cả hai trên một VPS
  lib/                  # Helper nội bộ của installer
```

`finetune` đã có sườn Unsloth QLoRA và công cụ eval. Ngày 07/12/2026 đã import và đánh giá GGUF fine-tuned do người vận hành cung cấp. Production giữ Qwen2.5-0.5B-Instruct nguyên bản vì ứng viên mới có hành động ghi ngoài yêu cầu. ZIP chưa có manifest để xác minh lượt huấn luyện.

MCP hiện có thêm giao vận, tồn kho, hóa đơn/thanh toán theo từng hóa đơn, bảng giá, lịch sử giá, tìm khách/sản phẩm, bộ lọc Sales, dòng báo giá nháp và hàng đợi email báo giá. Không có API công nợ hoặc hạn mức tín dụng. Không có tool xác nhận đơn, xác nhận giao hàng hay ghi chứng từ kế toán.

## Cài trên VPS mới

Hỗ trợ Ubuntu 22.04/24.04 x86_64 chạy systemd. Cần quyền root, mạng để tải thư viện/model/image và dung lượng trống cho Docker, hai venv cùng model. Cấu hình một VPS chứa cả Odoo và AI chưa được đo tải; nên dành ít nhất 8 GB RAM cho cách triển khai này. VPS 4 GB hiện tại phù hợp hơn với cách tách Odoo sang máy khác.

Từ thư mục repo, chọn **một** trong hai cách.

Cài cả hệ thống bằng một lệnh:

```bash
sudo bash script/deploy.sh
```

Hoặc cài từng thành phần:

```bash
sudo bash script/install-ai-center.sh
sudo bash script/install-odoo.sh
```

Mặc định Odoo chỉ nghe `127.0.0.1:8069`. Muốn dùng địa chỉ Tailscale đã gán cho VPS, đặt ngay lần cài đầu:

```bash
sudo env ODOO_BIND=100.x.y.z ODOO_DATABASE=DinhERP bash script/deploy.sh
```

Thay `100.x.y.z` bằng IP thật. Nếu giữ loopback, dùng SSH tunnel để mở Odoo:

```bash
ssh -L 8069:127.0.0.1:8069 user@your-vps
```

Mở `http://127.0.0.1:8069`, đăng nhập `admin`. Mật khẩu được tạo ngẫu nhiên, nằm trong `/etc/ai-center/deployment.json`, trường `admin_password`. File này chứa thông tin riêng của bộ cài, chỉ root đọc được; không đưa vào Git hay gửi vào chat.

Installer tạo bridge riêng, API key và khóa HMAC rồi cấu hình hai chiều. Bridge không có quyền Sales; các tool dùng quyền của người đang chat. Không cần nhập key ở trình duyệt.

## Bộ cài tạo gì trên máy

| Vị trí | Nội dung |
| --- | --- |
| `/opt/ai-center/source` | Source đã cài, không chứa test hoặc tài liệu |
| `/opt/ai-center/api-venv` | Venv của FastAPI |
| `/opt/ai-center/python` | Python 3.11.18 riêng, không thay Python hệ thống |
| `/opt/ai-center/codex` | Codex CLI 0.144.1 |
| `/opt/ai-center/qdrant` | Qdrant 1.20.3 |
| `/var/lib/ai-center/production` | SQLite queue/audit, upload, sample và trạng thái job |
| `/var/lib/ai-center/production/cronjob` | Kết quả trích xuất JSONL theo lượt chạy |
| `/etc/ai-center` | Cấu hình riêng và thông tin triển khai |
| `/opt/odoo-center` | Compose, addons, cấu hình Odoo và bản sao addons trước mỗi lần cài lại |
| Docker volumes | Database PostgreSQL và filestore Odoo |

PostgreSQL chỉ nghe loopback cổng `55432`; AI là `8000`, Ollama `11434`, Qdrant `6333`. Odoo dùng host network để gọi AI qua loopback trên cùng máy. Không mở PostgreSQL, Ollama hoặc Qdrant ra Internet.

Ba service AI là `ollama`, `ai-center-qdrant` và `ai-center-base@production`. Installer chỉ cài dependencies cần thiết cho API; không cài OCR hoặc thư viện test vào production.

Odoo chat xử lý câu hỏi dạng text bằng Qwen, có thể ủy quyền tác vụ phức tạp cho Codex và gọi các tool Odoo được cho phép. RAG tài liệu vẫn hoạt động qua ingestion riêng: chấp nhận TXT/Markdown và PDF có text; ảnh và PDF scan không được OCR và không thể đưa vào kho cho tới khi người dùng chuyển chúng thành text.

Cài lại giữ mật khẩu, registry, cấu hình AI, database và filestore. Source/addons cũ có backup trước khi thay. Bộ cài từ chối thư mục có dữ liệu nhưng thiếu marker quản lý. Đây là installer cho máy mới hoặc stack do chính nó tạo; bản VPS cũ cần chuyển cấu hình riêng trước khi dùng installer mới, để tránh đổi nhầm key hoặc đường dẫn dữ liệu.

Nếu cài lại bị lỗi, service có thể đang dừng. Kiểm tra lỗi và backup trước khi mở lại; installer không tự rollback database đã chạy migration.

```bash
sudo docker compose --project-name ai-center-odoo --project-directory /opt/odoo-center \
  -f /opt/odoo-center/compose.yaml logs --tail=100
```

Sau khi xử lý nguyên nhân, chạy lại installer để tiếp tục:

```bash
sudo bash script/install-odoo.sh
```

## Đăng nhập và bật Codex

CLI được cài sẵn, còn tài khoản phải đăng nhập bằng người dùng `ai-center`:

```bash
sudo -u ai-center env CODEX_HOME=/var/lib/ai-center/production/codex \
  /opt/ai-center/codex/bin/codex login --device-auth
```

Sau khi đăng nhập, sửa `/etc/ai-center/production.env`: đặt `AI_CODEX_ENABLED=true` và `AI_CODEX_MODEL` thành model tài khoản được cấp. Kiểm tra ngân sách `AI_CODEX_CONTEXT_TOKENS`, `AI_CODEX_OUTPUT_TOKENS`, `AI_CODEX_SAFETY_TOKENS` theo model đó; các số mặc định là giới hạn của ứng dụng, không khẳng định trần của nhà cung cấp.

```bash
sudo systemctl restart ai-center-base@production
```

Sample collection và lịch trích xuất ban đêm mặc định tắt trên bản cài mới. Chỉ bật sau khi cấu hình quyền lưu dữ liệu và kiểm tra Codex. Mẫu cron tại `/etc/ai-center/nightly.cron.example` có hai lịch tương ứng múi giờ UTC hoặc Việt Nam. Không cài đồng thời cả hai lịch.

## Chạy khi phát triển

```bash
python3 -m venv .venv
.venv/bin/pip install -r ai_center/requirements.txt
```

Chạy API với cấu hình `AI_*` riêng, dữ liệu nằm ngoài repo:

```bash
.venv/bin/python -m uvicorn ai_center.main:create_app --factory --workers 1
```

Comment và docstring dùng tiếng Anh. Prompt và dataset có thể dùng tiếng Việt. Dataset, model weights, SQLite, key, tài liệu sinh ra đều được ignore.

Nguồn cài đặt: [Odoo Docker](https://hub.docker.com/_/odoo), [Ollama](https://docs.ollama.com/linux), [uv](https://docs.astral.sh/uv/getting-started/installation/), [Codex CLI](https://developers.openai.com/codex/cli/).

## Fine-tune và so sánh model

Mở [notebook](finetune/colab.ipynb) trên Google Colab, chọn T4 GPU rồi tải [bundle v3](finetune/data/colab-sales-balanced-v3.zip) vào theo notebook. Chỉ cài `finetune/requirements-colab.txt` trong Colab; hai venv CPU trên VPS không cần Unsloth hoặc CUDA.

Bản v3 có 484 mẫu train và 116 mẫu dev. Mỗi hành động `answer`, `ask`, `tool`, `delegate_to_codex` chiếm đúng 25% trong từng tập; cả hai tập đều có đủ 18 tool. Có case thiếu ID, tra cứu rỗng/trùng, context đơn đã lưu và 32 chuỗi tìm kiếm trước khi gọi tool tiếp theo. Mỗi chuỗi được giữ nguyên trong một tập. Dữ liệu vẫn là synthetic, chưa phải bằng chứng model mới sẽ tốt hơn.

Train lại từ Qwen gốc với learning rate `5e-5`, 2 epoch và LoRA rank/alpha `16/32`. Notebook xuất ZIP chứa GGUF, `VPS.Modelfile`, training/dataset manifest và thư viện thực tế. Chọn phần gửi SSH để đưa thẳng từ Colab tới `~/model-inbox/` trên VPS: đăng nhập Tailscale cho runtime, nhập mật khẩu SSH qua ô ẩn, rồi truyền SFTP và kiểm tra SHA-256. Không cần tải model về máy tính. Host key VPS được cố định; nếu đổi server hoặc cài lại SSH phải xác minh lại khóa công khai.

Các chuỗi nhiều bước cần budget prompt tối đa 640 byte. Production hiện dùng 320 byte; chưa đổi cấu hình phục vụ trong lần cập nhật này. Cần hiệu chỉnh budget trên VPS và chạy lại cả base lẫn candidate với cùng budget mới trước khi so điểm. Không so trực tiếp điểm ở budget 640 với baseline 320 rồi quy toàn bộ thay đổi cho fine-tune.

Sinh starter dataset từ source:

```bash
.venv/bin/python -m finetune.dataset --output finetune/data/my-starter-v1 --eval finetune/data/sets/real-sales-v1.jsonl
```

Eval thật là dữ liệu riêng do người vận hành giữ, không có trong Git. Tập đầu gồm 5 câu chat Odoo và 16 tình huống do người dùng cung cấp. Nhãn độ phức tạp của các tình huống do người dùng chốt; nhãn tool đầu tiên còn cần rà lại. Không trộn tập này vào train/dev hoặc bundle Colab.

Mỗi lần đổi prompt/model: giữ nguyên eval, tool contract, byte/token budget và sampler; chạy lại model cũ và mới bằng `python -m finetune.evaluate run`. Lệnh lấy lock của heavy worker, vì vậy dành một cửa sổ bảo trì và dừng API trước, rồi mở API lại sau. Runner chỉ gọi inference, không thực thi tool kinh doanh.

```bash
python -m finetune.evaluate compare --before BEFORE_RUN --after AFTER_RUN --output comparison.json
```

So riêng macro-F1/recall câu phức tạp, độ đúng của action/tool/arguments, tỷ lệ gọi tool không cần thiết và thời gian ở các case cả hai model đều trả đúng. Thay cả prompt lẫn model trong một lần thì kết quả đo tác động kết hợp, không tách được phần nào do fine-tune.

Hướng dẫn thao tác và baseline hiện tại nằm trong [tài liệu cục bộ](ai_center/docs/finetune-colab.vi.html). Các file data, kết quả eval và tài liệu này được Git ignore; cần sao lưu riêng. Kết quả [so sánh ngày 07/12/2026](ai_center/docs/finetune-comparison-2026-12-07.vi.html): độ đúng toàn bộ quyết định giảm 3/21 xuống 2/21; recall câu phức tạp tăng 0% lên 40%. Chưa chuyển ứng viên vào production.
