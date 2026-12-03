# Giải thích `tiny-llm` cho người mới

## Nói ngắn gọn

`tiny-llm` là một chương trình Python mô phỏng cách một LLM hoạt động.

Nó có thể:

- đọc chữ;
- đổi chữ thành số;
- đoán từ tiếp theo;
- học bằng cách sửa các con số bên trong;
- dùng một model có sẵn như Qwen2.5;
- cho model học thêm một nhiệm vụ nhỏ.

Nó không phải là “Qwen hoàn chỉnh”. Nó là một bộ code dễ đọc để xem Qwen hoạt động ra sao.

## Ví dụ đời thường

Hãy tưởng tượng một người học đọc sách:

```text
tokenizer  = người chia câu thành các mảnh từ
model      = bộ não đoán mảnh từ tiếp theo
weights    = trí nhớ được hình thành sau khi học
training   = quá trình đọc sách và sửa lỗi
inference  = dùng kiến thức đã học để trả lời
LoRA       = dạy thêm một kỹ năng nhỏ mà không sửa toàn bộ bộ não
```

## Model không chứa câu lệnh trả lời sẵn

Model không giống một chương trình có các câu lệnh:

```python
if question == "...":
    return "..."
```

Thay vào đó, bên trong có rất nhiều con số gọi là weights. Trong lúc học, model so sánh dự đoán với đáp án đúng, tính mức độ sai, rồi dùng thuật toán để điều chỉnh các weights một chút theo hướng giảm lỗi. Model không tự suy nghĩ hay tự sửa tùy ý; chương trình training thực hiện việc điều chỉnh này qua rất nhiều lần lặp. Khi đưa câu hỏi vào, model dùng các weights đã học để tính toán khả năng của token tiếp theo.

## Token là gì?

Model không đọc trực tiếp chữ như con người. Nó dùng **tokenizer** để chia câu thành các token, sau đó tra mỗi token trong một “từ điển” để lấy ra một số ID.

Ví dụ minh họa:

```text
"Xin chào bạn"
       ↓ chia thành token
["Xin", " chào", " bạn"]
       ↓ tra ID trong từ điển
[1234, 5678, 9012]
```

Các số này chỉ là mã đại diện, không phải giá trị có ý nghĩa như số lượng. Ví dụ, `1234` không có nghĩa là token đó “quan trọng hơn” `5678`. Model dùng các ID này để lấy ra các vector số, rồi xử lý chúng qua nhiều phép tính trong Transformer.

Tokenizer thường không chia câu đúng theo từng từ. Một từ dài có thể bị tách thành nhiều phần, dấu cách và dấu câu cũng có thể trở thành một phần của token. Khi model tạo câu trả lời, quy trình diễn ra ngược lại: model dự đoán ID token tiếp theo, rồi tokenizer đổi các ID đó trở lại thành chữ.

```text
chữ → token → ID số → model xử lý
model dự đoán ID → token → chữ
```

Tokenizer chịu trách nhiệm việc này. Có thể xem code ở:

`example/tiny-llm/model/tiny_llm/tokenizer.py`

## Model đoán như thế nào?

Nếu input là:

```text
Nếu input là:

```text
Hôm nay trời
```

model tính ra một điểm số thô (*logit*) cho từng token có thể xuất hiện tiếp theo. Sau đó, các điểm số này được đổi thành xác suất bằng hàm **softmax**:

```text
đẹp       0.40
mưa       0.25
nắng      0.20
lạnh      0.15
```

Các con số trên cho biết mức độ phù hợp tương đối của từng token dựa trên những token đứng trước. Tùy cách sinh, model có thể chọn token có xác suất cao nhất hoặc lấy mẫu ngẫu nhiên có kiểm soát. Token được chọn sẽ nối vào câu, rồi model tiếp tục tính token tiếp theo. Đây là cách model tạo ra câu dài.

## Transformer là gì?

Transformer là phần chính giúp model nhìn lại các từ trước đó.

Ví dụ:

```text
Lan đưa Mai quyển sách vì cô ấy cần đọc.
```

Model cần xem các từ trước để đoán “cô ấy” là ai. Thành phần giúp model chú ý đến các từ liên quan được gọi là attention.

Trong repo, xem:

`example/tiny-llm/model/tiny_llm/attention.py`

Không cần hiểu hết công thức ngay. Chỉ cần nhớ:

```text
attention = xem phần nào trong câu quan trọng
```

## Một block là gì?

Model có nhiều block giống nhau xếp nối tiếp. Mỗi block làm hai việc chính:

1. Attention: xem các token liên quan.
2. MLP: xử lý và biến đổi thông tin.

Xem:

`example/tiny-llm/model/tiny_llm/block.py`

Sơ đồ đơn giản:

```text
câu hiện tại
   ↓
attention: tìm thông tin liên quan
   ↓
MLP: xử lý thông tin
   ↓
block tiếp theo
```

## Qwen nằm ở đâu?

Qwen là một bộ weights đã được huấn luyện cùng với một số cấu hình riêng.

`tiny-llm` có thể đọc một số model Hugging Face và lắp weights của chúng vào các block của nó.

Luồng là:

```text
Qwen config + Qwen weights
          ↓
tiny-llm đọc và đổi tên tensor
          ↓
tiny-llm tạo model
          ↓
tiny-llm sinh câu trả lời
```

Phần đổi tên và lắp weights nằm ở:

`example/tiny-llm/model/tiny_llm/families.py`

## Vì sao Q4 không đọc trực tiếp được?

Q4 là weights đã được nén để chạy nhẹ hơn.

```text
Qwen đầy đủ       = nhiều số chính xác hơn, nặng hơn
Qwen Q4/GGUF      = số đã nén, nhẹ hơn, chạy bằng llama.cpp
```

`tiny-llm` hiện đọc model Transformers thông thường. Nó chưa đọc trực tiếp file GGUF Q4. Vì vậy:

```text
Qwen Q4 trên máy thật -> dùng llama.cpp hoặc Ollama
Qwen weights để học   -> dùng tiny-llm
```

## Training là gì?

Training là cho model xem rất nhiều câu rồi bắt nó đoán token tiếp theo.

Ví dụ:

```text
Input:  Thủ đô của Việt Nam là
Đáp án: Hà Nội
```

Nếu đoán sai, chương trình điều chỉnh các con số bên trong model một chút. Lặp lại rất nhiều lần thì model đoán tốt hơn.

Code chính:

`example/tiny-llm/model/tiny_llm/training.py`

Trên máy của bạn chỉ nên chạy bài tập rất nhỏ, không train Qwen 0.6B từ đầu.

## Fine-tune là gì?

Fine-tune là lấy model đã học sẵn rồi dạy thêm một nhiệm vụ.

Ví dụ, model đã biết tiếng Việt nhưng chưa biết trả lời theo mẫu chính sách công ty. Ta cho nó các mẫu:

```text
Đoạn chính sách: ...
Câu hỏi: Ai phê duyệt?
Trả lời: Trưởng nhóm.
```

LoRA là cách dạy thêm bằng cách chỉ thêm một lớp số nhỏ, thay vì sửa toàn bộ model. Vì vậy nó tiết kiệm hơn training từ đầu.

Code chính:

`example/tiny-llm/model/tiny_llm/lora.py`

## Inference là gì?

Inference chỉ có nghĩa là “dùng model đã học để trả lời”.

```text
model đã học + câu hỏi
        ↓
inference
        ↓
câu trả lời
```

Code chính:

`example/tiny-llm/model/tiny_llm/generation.py`

## KV cache là gì?

Khi viết câu dài, model không cần đọc lại toàn bộ câu từ đầu sau mỗi token. KV cache giữ lại một phần tính toán cũ.

Ví dụ đời thường: thay vì đọc lại cả quyển sách mỗi lần viết một chữ, ta ghi chú những phần đã đọc.

KV cache giúp sinh text nhanh hơn. Code ở:

`example/tiny-llm/model/tiny_llm/attention.py`

## RAG khác fine-tune thế nào?

RAG không dạy lại model. Nó tìm tài liệu phù hợp rồi đưa đoạn tài liệu đó vào câu hỏi.

```text
Tài liệu công ty
   ↓
tìm đoạn liên quan
   ↓
đưa đoạn đó cho Qwen
   ↓
Qwen trả lời dựa trên đoạn vừa đọc
```

Đối với chính sách công ty, RAG thường phù hợp hơn fine-tune vì khi chính sách đổi, chỉ cần cập nhật tài liệu.

## Nên học repo theo thứ tự nào?

1. Đọc `model/tiny_llm/model.py` để thấy toàn bộ model.
2. Đọc `block.py` để thấy một block.
3. Đọc `attention.py` để hiểu attention và KV cache.
4. Đọc `mlp.py` để hiểu phần xử lý thông tin.
5. Đọc `tokenizer.py` để hiểu chữ thành số.
6. Chạy toy arithmetic.
7. Đọc `training.py` để hiểu model học.
8. Đọc `lora.py` để hiểu fine-tune.

## Câu trả lời cho dự án của bạn

Bạn không cần tạo lại Qwen từ đầu.

Phương án phù hợp là:

```text
Qwen Q4 + llama.cpp
        ↓
Rust middleware
        ↓
RAG tài liệu công ty + quyền Odoo
        ↓
Telegram
```

Giữ `tiny-llm` trong `example/` để học và thử nghiệm. Không dùng nó làm chương trình chạy chính trên máy Pentium 4 GB RAM.
