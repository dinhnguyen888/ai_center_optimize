# Báo cáo tái sử dụng `tiny-llm`

Ngày kiểm tra: 03/12/2026

## Phạm vi

Đã clone repository `benisalla/tiny-llm` vào `example/tiny-llm`.

Commit được kiểm tra: `9b5bd964e8742d2657f44e0aba67d93e987a78b7`

Đây là dự án học tập, không phải runtime production. Repo viết lại các lớp Transformer bằng PyTorch, nạp weights Hugging Face, train model nhỏ, LoRA fine-tune và cung cấp chatbot Streamlit.

## Kết luận ngắn

Có thể tái sử dụng repo này để học và thử nghiệm model nhỏ trên CPU. Có thể tái sử dụng các ý tưởng về kiến trúc, checkpoint, LoRA và inference cho AI Center.

Không nên dùng nguyên repo này làm runtime production trên Pentium N3710. Nó phụ thuộc PyTorch, chưa tối ưu cho CPU không có AVX/AVX2, chưa có API service ổn định và hiện chưa hỗ trợ trực tiếp các biến thể Qwen3 mới.

Repo hiện hỗ trợ GPT-2, Llama/SmolLM2, Qwen2/Qwen2.5 và Pythia. README ghi rõ Qwen3 chưa được hỗ trợ vì còn thiếu q/k norms; RoPE scaling, sliding-window attention và mixture-of-experts cũng chưa hỗ trợ.

## Luồng kiến trúc

```text
token ids
  -> token embedding
  -> positional embedding hoặc RoPE
  -> nhiều Decoder Block
       -> normalization
       -> causal self-attention / GQA
       -> residual
       -> MLP hoặc SwiGLU
       -> residual
  -> final normalization
  -> lm_head
  -> logits của token tiếp theo
```

Các module chính:

| Thành phần | File | Vai trò |
|---|---|---|
| Cấu hình | `model/tiny_llm/config.py` | Kích thước model, layer/head, RoPE, norm, LoRA và training |
| Attention | `model/tiny_llm/attention.py` | Causal attention, GQA, KV cache |
| RoPE | `model/tiny_llm/rope.py` | Mã hóa vị trí xoay |
| MLP | `model/tiny_llm/mlp.py` | GELU hoặc SwiGLU |
| Block | `model/tiny_llm/block.py` | Ghép attention, MLP, norm và residual |
| Model | `model/tiny_llm/model.py` | Embedding, N block, lm_head, loss và generation |
| Family mapping | `model/tiny_llm/families.py` | Đọc config Hugging Face và đổi tên/biến đổi weights |
| Pretrained loader | `model/tiny_llm/pretrained.py` | Tải config, tokenizer và weights |
| Generation | `model/tiny_llm/generation.py` | Sinh token, chat, sampling và streaming |

## Luồng nạp model có sẵn

Điểm vào chính là `TinyLLM.from_pretrained()` trong `model/tiny_llm/model.py`:

1. Đọc config Hugging Face.
2. Chọn family trong `families.py` dựa trên `model_type`.
3. Chuyển config thành `ModelConfig`.
4. Tạo model trên `meta` device để giảm copy RAM.
5. Đọc weights Hugging Face.
6. Đổi tên và biến đổi tensor về layout nội bộ.
7. Gán weights vào model.
8. Tạo special tokens, LoRA tensors và RoPE buffer còn thiếu.
9. Dùng tokenizer của model.

Điểm đáng tái sử dụng nhất là `families.py`: runtime cần ánh xạ cả kiến trúc lẫn tên tensor, không chỉ đổi tên model.

## Luồng pre-training từ đầu

1. `scripts/prepare_data.py` đọc `.txt`.
2. Tokenize bằng `tiktoken` GPT-2 `r50k_base`.
3. Ghi token ids thành `train.bin`, `val.bin`, `test.bin` dạng `uint16`.
4. `scripts/train.py` tạo model với `init_from=scratch`.
5. `training.py` lấy các đoạn token theo `block_size`.
6. Model dự đoán token kế tiếp và tính cross-entropy loss.
7. Optimizer cập nhật weights, có warmup, cosine decay, gradient clipping và accumulation.
8. Validation định kỳ và lưu checkpoint khi loss tốt hơn.

Luồng này phù hợp để học bằng toy dataset. README báo cáo model khoảng 7M tham số học phép cộng trong khoảng 45 phút CPU và đạt 30,1% exact-match. Đây là minh chứng pipeline hoạt động, không phải bằng chứng có thể train Qwen trên server hiện tại.

## Luồng LoRA fine-tuning

`scripts/finetune.py` nhận JSON dạng:

```json
{"context": "...", "question": "...", "answer": "..."}
```

Mỗi mẫu thành:

```text
<sost>context<ques>question<ans>answer<eost>
```

Với `lora_rank > 0`, weights gốc được đóng băng, chỉ LoRA matrices và tùy chọn embedding được train. Loss mặc định chỉ tính trên answer. LoRA được merge trước inference.

Đây là phần phù hợp nhất để thử với dữ liệu chính sách nhỏ, nhưng nên làm trên máy mạnh hơn và đánh giá bằng bộ câu hỏi thật. Fine-tune không thay thế RAG khi chính sách thường xuyên thay đổi.

## Luồng inference và chatbot

Có ba chế độ:

- completion cho base model;
- question answering cho checkpoint đã fine-tune;
- chat cho instruct model với chat template riêng.

`generation.py` dùng KV cache để token mới chỉ tính key/value mới. `chatbot/engine.py` tải model một lần và stream output; `chatbot/app.py` chỉ làm giao diện Streamlit.

Có thể tái sử dụng ý tưởng `ChatEngine` làm backend, nhưng không nên đưa Streamlit vào service production. Nên tách inference thành API riêng.

## Khả năng áp dụng cho Qwen 0.6B Q4

  Không thể nạp trực tiếp file Ollama/GGUF Q4 vào repo này bằng luồng hiện tại. Repo đọc checkpoint Hugging Face, thường là `safetensors` hoặc PyTorch weights, rồi dùng PyTorch float32/float16.

Để dùng model Qwen trong repo này cần checkpoint Transformers, config khớp implementation và test logits/greedy generation so với Transformers. Nếu là Qwen3, cần bổ sung q/k norms và các thay đổi kiến trúc liên quan.

Q4 GGUF phù hợp với `llama.cpp`, không phù hợp để nạp trực tiếp vào `TinyLLM` nếu chưa viết bộ đọc/dequantize GGUF. Thêm GGUF reader vào PyTorch sẽ làm repo phức tạp hơn và đi ngược mục tiêu học tập ban đầu.

## Giới hạn kỹ thuật

- Dùng PyTorch nên footprint RAM lớn hơn llama.cpp.
- Không có backend Rust.
- Không có build CPU riêng cho SSE4.2.
- Không có OpenAI-compatible API server.
- Chatbot phụ thuộc Streamlit.
- Chưa có benchmark trên Pentium N3710.
- Chưa hỗ trợ đầy đủ Qwen3/Qwen3.5.
- Fine-tune toàn bộ model với 4 GB RAM không thực tế.

## Khuyến nghị tái sử dụng

### Nên tái sử dụng

- Đọc `attention.py`, `rope.py`, `mlp.py`, `block.py` để học kiến trúc.
- Dùng toy arithmetic và toy QA để kiểm tra hiểu biết.
- Dùng `families.py` làm tài liệu cho việc hỗ trợ model family mới.
- Dùng LoRA flow làm prototype fine-tune trên máy có GPU.
- Dùng ý tưởng KV cache và checkpoint metadata cho runtime riêng.

### Không nên tái sử dụng nguyên trạng

- Không dùng PyTorch implementation này làm inference production trên Pentium N3710.
- Không dùng nó để thay Ollama/llama.cpp cho GGUF Q4.
- Không chạy pre-training Qwen 0.6B từ đầu trên server 4 GB.
- Không đưa Streamlit chatbot vào systemd service chính.

## Đề xuất cho AI Center

```text
llama.cpp SSE4.2 hoặc Ollama
        -> chạy Q4 inference

Rust middleware
        -> auth, rate limit, RAG, permission, audit, approval

Python/Odoo integration
        -> MCP và nghiệp vụ Odoo
```

`tiny-llm` nên nằm trong `example/` như phòng thí nghiệm học tập, không phải dependency runtime chính.

## Các bước tiếp theo

1. Chạy toy arithmetic trên CPU.
2. Chạy test model và test family sau khi cài dependencies.
3. Nạp model nhỏ Transformers như SmolLM2-135M hoặc Qwen2.5-0.5B trên máy mạnh hơn.
4. So sánh output của TinyLLM với Hugging Face.
5. Chỉ sau đó mới thử thêm support Qwen3.
6. Giữ inference production ở llama.cpp/Ollama và viết Rust middleware bên ngoài.

## Phán quyết

`tiny-llm` tái sử dụng tốt cho mục tiêu **học và kiểm chứng cách LLM được xây dựng**. Nó không phải lựa chọn thay thế trực tiếp cho `llama.cpp` trên Intel N3710 và không hỗ trợ trực tiếp Qwen3/Qwen3.5 hiện tại.

Giá trị lớn nhất của repo là làm “bản đồ giải phẫu” của một LLM: từ token, attention, MLP, loss, checkpoint đến LoRA và generation.
