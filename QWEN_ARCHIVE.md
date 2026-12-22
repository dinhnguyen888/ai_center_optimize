> **Tài liệu lưu trữ.** CECA đã gỡ bộ huấn luyện ngoại tuyến. Các lệnh và đường dẫn dưới đây chỉ áp dụng cho phiên bản cũ.

# Qwen tool calling bằng Unsloth

Bộ này chỉ train Qwen2.5-0.5B-Instruct để chọn `answer`, `ask` hoặc `tool`.
Router Logistic Regression vẫn train bằng `finetune/train_router.py`, dùng
CSV và artifact riêng. Không dùng nhãn simple/hard/very_hard để train Qwen.

```text
finetune/qwen/
  dataset.py          Sinh/kiểm tra train-dev và đóng gói starter
  train.py            Unsloth QLoRA, mask prompt khỏi loss, xuất adapter/GGUF
  evaluate.py         Replay quyết định qua Ollama, không gọi MCP thực tế
  colab.ipynb         Notebook từng bước, chạy train.py trên GPU
  requirements.txt    Dependency GPU riêng, không cài vào AI service
```

## Dataset hiện có

Dataset tự sinh dùng ID và khách hàng giả. Sau khi sinh, xem `manifest.json`
để biết số mẫu/action và checksum. Mỗi split cân bằng `tool`, `ask`, `answer`,
bao phủ 18 tool. Các biến thể ID cùng template và mọi bước một chuỗi cùng group;
train/dev dùng cách diễn đạt và dải ID riêng. Dev synthetic vẫn có chủ đề chung
với train, không thay được eval từ câu hỏi thật độc lập.

Có case tra cứu, tạo/sửa/xóa bản nháp, dòng hàng, bảng giá và email. Ngoài các
case gọi tool còn có thiếu context/số lượng/khách hàng, kết quả tìm kiếm rỗng
hoặc trùng, không có tool được cấp, đơn đã xác nhận, nguồn chứa chỉ dẫn vượt
quyền và thao tác ghi chưa rõ kết quả. Chuỗi tạo báo giá gồm tìm khách, tìm sản
phẩm, tạo nháp và trả lời dựa trên quan sát. Không có API công nợ.

Dữ liệu lỗi tool trong observations dạy cách đọc tình huống lỗi khi được cung
cấp; service hiện vẫn có thể kết thúc job ngay khi gateway báo lỗi. Dataset
không thay đổi hành vi xử lý lỗi hoặc phân quyền của runtime.

Sinh từ thư mục repo, dùng thư mục output mới mỗi lần:

```bash
.venv/bin/python -m finetune.qwen.dataset \
  --output finetune/qwen/dist/data-v1 \
  --bundle finetune/qwen/dist/qwen-tool-calling-starter.zip
```

JSONL/ZIP sinh ra nằm trong `dist/` được ignore. Source generator được quản lý
bằng Git để CI có thể tái tạo. Không đọc audit, dataset/eval thật, SSH key hoặc
trọng số khi đóng gói starter. Cần tự duyệt nhãn trước khi dùng để huấn luyện;
đặc biệt kiểm tra các hành động ghi và sự trùng lặp với eval riêng đang giữ.

## Chạy trên Colab

1. Upload `colab.ipynb` vào Colab.
2. Chọn Runtime → Change runtime type → T4 GPU.
3. Ô đầu upload ZIP starter đã tạo ở trên, không upload dataset riêng tư/eval thật.
4. Chạy ô cài requirements. Nếu runtime yêu cầu restart, restart rồi tiếp tục
   từ ô `%cd /content/ceca-center-qwen` và import Unsloth.
5. Đọc mẫu dataset và thống kê trước khi chạy ô train một epoch.
6. Ô cuối tải ZIP kết quả. Có thể tự mount Drive rồi copy ZIP sang Drive.

Trainer dùng learning rate khởi đầu 5e-5, rank LoRA 16 và seed 3407. Đây là
cấu hình để thử, chưa phải cấu hình tối ưu đã được xác nhận. Mẫu vượt context
bị từ chối, không cắt JSON hoặc làm mất quan sát. Prompt không tham gia loss;
chỉ học completion và token kết thúc. `--revision` cho phép chọn commit model;
metadata lưu revision resolve được nếu thư viện cung cấp.

Để chạy ngoài notebook trên máy có CUDA:

```bash
python -m pip install -r finetune/qwen/requirements.txt
python -m finetune.qwen.train --data /path/data-v1 \
  --output /path/qwen-tools-v1 --epochs 1 --max-length 2048 --gguf
```

Phụ thuộc GPU đã đối chiếu ràng buộc metadata PyPI ngày 2026-12-13, chưa cài
và chạy trên Colab thật trong lượt tạo này. PyTorch/xformers/CUDA còn phụ thuộc
runtime; không dùng việc CLI import thành công để khẳng định train GPU đã qua.

## Prompt và template phải khớp serving

Dataset dùng `decision_input()` và prompt common/qwen của service. Input có
câu hỏi, sale.order context, observations và tên tool đã lọc quyền. Grammar
Pydantic giữ schema arguments; model không tự cấp role. Manifest ghi hash
contract, trainer từ chối dataset nếu source prompt/schema đã đổi.

Token hóa dùng ChatML rõ ràng: một user message chứa toàn bộ prompt serving,
sau đó assistant sinh JSON. Khi xuất GGUF, trainer viết `Modelfile` cùng khung
ChatML, không thêm system message mặc định khác. Trên máy nhận artifact, sửa
dòng `FROM` thành đường dẫn GGUF của máy đó trước khi tạo tag candidate.
Không đưa adapter trực tiếp vào Ollama và không thay tag production tự động.

Đổi prompt/tool catalog cần đo lại budget. Starter hiện có prompt tối đa
1.931 byte; 12 mẫu cuối chuỗi vượt trần bảo thủ 1.888 byte của runtime hiện tại.
Model vẫn có thể học các mẫu đó trong context train, nhưng serving/eval với
budget hiện tại sẽ từ chối chúng. Cần tối ưu context/quan sát và kiểm chứng lại
T15 trước khi áp dụng, không tự nâng trần để coi như đã đạt.

Đổi prompt/tool catalog cần đo lại budget. Không tái dùng chứng nhận prompt cũ
hoặc tự tăng context vì dataset dài hơn. Installer VPS loại `finetune/qwen`
khỏi gói runtime CPU; GPU dependencies chỉ cài trên môi trường huấn luyện.

## So base và candidate

Dùng Ollama riêng cho eval, hoặc dừng worker phục vụ trước khi chạy. Evaluator
đọc Settings từ AI_* và giữ cùng `worker.lock`, từ chối nếu worker đang chạy.
Phải nạp environment của service trước; CLI từ chối khi chưa đặt `AI_DATA_DIR`.
Chạy bằng tài khoản có quyền thư mục state; không dùng một state khác để né khóa
trong khi vẫn trỏ cùng Ollama.

Chạy hai lần cùng tập dữ liệu, mỗi lần dùng đúng model/digest và prompt budget
đã đo cho model đó:

```bash
python -m finetune.qwen.evaluate --data /path/heldout.jsonl \
  --model qwen-base --digest BASE_DIGEST --budget /path/base-budget.json \
  --output /path/base-report.json
python -m finetune.qwen.evaluate --data /path/heldout.jsonl \
  --model qwen-tools-candidate --digest CANDIDATE_DIGEST \
  --budget /path/candidate-budget.json --output /path/candidate-report.json
```

Mẫu heldout có cùng cấu trúc question/observations/roles/expected/id; thêm
`origin` để ghi xuất xứ. Giữ tập test thật riêng khỏi train/dev và vòng chọn
hyperparameter. Không gọi MCP hoặc sửa dữ liệu Odoo trong replay này.

So schema_valid_rate, action_accuracy, tool_accuracy, arguments_accuracy và
wrong_write_count. Chênh lệch 0,70 lên 0,85 là tăng 15 điểm phần trăm cho đúng
chỉ số đó, không được gọi toàn bộ model tốt hơn 15%. Nội dung answer/ask cần
người duyệt; evaluator không chứng minh số liệu trong câu trả lời là đúng.
Cần đánh giá lại artifact GGUF cuối cùng, không chỉ adapter trên GPU.

## CI/CD miễn phí dùng ở đâu?

- GitHub Actions: standard runner của repo public được miễn phí; repo private
  có mức sử dụng đi kèm gói. Dùng CPU để kiểm tra code/dataset và đóng gói
  artifact; không mặc định có GPU miễn phí. [GitHub billing](https://docs.github.com/en/actions/concepts/billing-and-usage).
- GitLab.com Free: có 400 compute minutes mỗi tháng cho namespace theo tài liệu
  hiện tại; mức tiêu hao tùy loại runner. [GitLab compute](https://docs.gitlab.com/ci/pipelines/compute_minutes/).
- Kaggle Notebooks: có GPU theo quota và tài nguyên tài khoản. API cho phép
  push phiên bản notebook để chạy không cần mở editor; có thể nối từ CI sau
  khi cấu hình tài khoản. Không bảo đảm luôn có GPU. [Kaggle GPU](https://www.kaggle.com/docs/efficient-gpu-usage).
- Colab Free: dùng notebook tương tác; tài nguyên và runtime không được bảo
  đảm. Không coi đây là GPU runner CI luôn sẵn sàng. [Colab FAQ](https://research.google.com/colaboratory/faq.html).

Repo đã có `.github/workflows/qwen-data.yml`: PR/push kiểm tra cú pháp và dataset rồi tạo ZIP
starter artifact giữ ba ngày; workflow_dispatch cho chạy thủ công. Workflow
không train Qwen, không tự điều khiển Colab, không đẩy model lên VPS. Chưa push
hoặc kiểm chứng workflow trên GitHub thật. Nếu muốn GPU job tự động, hướng tiếp
là GitHub Actions → Kaggle API; bước đó cần tài khoản/token/quota và chưa được
cấu hình trong bản này.

## Dùng release đã duyệt từ Excel

API xuất/nhập tại `/api/v1/datasets`; xem hướng dẫn trong README gốc. Sau commit,
chọn `purpose=qwen` để lấy ZIP có train/dev/test và manifest riêng. Trainer nhận
`origin=reviewed` khi có provenance, giữ nguyên split và không đọc file test.
Không đưa release riêng tư vào starter ZIP hoặc GitHub artifact public.

Notebook có biến `USE_REVIEWED_RELEASE=False`. Đổi thành `True` để upload ZIP
release Qwen sau khi đã upload starter/cài thư viện. Dữ liệu được giải nén vào
`reviewed-data`, không đè bộ synthetic. Có thể train bằng CLI `--data` trỏ thư
mục release. Cần đủ train/dev; các mẫu test chỉ dùng đánh giá cuối cùng.

Release không được cân bằng tự động; phân bố và chất lượng nhãn phụ thuộc dữ
liệu đã duyệt. Không tự kết luận tốt hơn vì import hợp lệ hoặc loss giảm.

## Training

### Router: CPU

The local synthetic dataset is stored as CSV under
`finetune/data/router-synthetic-v1/`: `train_dev.csv` for training and grouped
development evaluation, and `test.csv` for held-out intent families. These CSVs
are tracked in Git; the manifest, model artifacts and evaluation outputs stay
local. `seed_templates.csv` stores the source templates separately;
train on the expanded question CSV, not the template file.

CSV input requires `question,difficulty,group`, at least 30 rows and all three
labels in train/dev. Related templates and conversations must share a group.

```bash
python3 -m venv .venv
.venv/bin/pip install -r ceca_center/requirements.txt
.venv/bin/python -m finetune.train_router \
  --data /path/router-labeled.csv \
  --output /path/router-v1.json
```

CSV training creates a grouped train/dev split. To preserve a reviewed release's
existing splits:

```bash
.venv/bin/python -m finetune.train_router --release /path/router-release \
  --output /path/router-candidate.json
```

Artifacts start with `production_approved=false`. Evaluate per-label
precision/recall, abstention and latency on held-out real questions before use.
Thirty rows is a validation minimum, not a quality guarantee.

### Qwen tool calling: GPU

Use the separate Qwen guide above,
Colab notebook and GPU requirements.

```bash
python -m finetune.qwen.train --data /path/qwen-release \
  --output /path/qwen-candidate --epochs 1 --max-length 2048 --gguf
```

The Unsloth trainer uses train/dev, validates release checksums and serving
contracts, and leaves test data for base/candidate comparison. Router and Qwen
have separate datasets, trainers and artifacts. No GPU training or automatic
production promotion has been verified for this version.

The local `.github/workflows/qwen-data.yml` performs CPU checks and packaging
only. Hidden directories are currently ignored, so the workflow is not published
by default. Colab/Kaggle GPU automation is not configured. Nightly extraction
produces pending candidates with checkpoints; it does not approve data or train.

