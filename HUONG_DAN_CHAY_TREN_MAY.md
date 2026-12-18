# Bật VATOpportunity Agent trên máy của bạn

Bản web công khai (https://vatopportunity.vercel.app) chỉ để xem, vì Vercel chỉ nhận file tối đa 4,5 MB và không lưu file. Muốn **nhập Excel không giới hạn**, hãy bật app ngay trên máy theo hướng dẫn dưới đây (Windows).

**Chỉ cần cài Python.** Mọi thư viện đã nằm sẵn trong thư mục `packages` của app, nên không phải tải hay cài thêm gì, và bật app không cần mạng.

## Lần đầu: 3 bước

1. **Cài Python** 3.12, 3.13, 3.14 hoặc 3.15, bản Windows 64-bit (bỏ qua nếu máy đã có): tải tại https://www.python.org/downloads/, chạy file cài, **tick ô "Add python.exe to PATH"**, rồi bấm *Install Now*.
2. **Tải app:** bấm [tải file ZIP](https://github.com/GiaKhanh2474/VATOpportunity-Agent/archive/refs/heads/main.zip) (khoảng 140 MB vì có sẵn thư viện), chuột phải vào file vừa tải → *Extract All* → *Extract*.
3. **Bật app:** mở thư mục vừa giải nén, nhấp đúp **`Run-VATOpportunity.bat`**.

Lần đầu, app giải nén thư viện có sẵn vào thư mục `.runtime` (khoảng 150 MB), mất khoảng 20 giây. Xong, trình duyệt tự mở **http://localhost:8000**.

Muốn dùng trên máy khác, chép cả thư mục app sang máy đó (USB cũng được), cài Python rồi nhấp đúp file bat.

> Nếu Windows báo *"Windows protected your PC"*: bấm **More info** → **Run anyway**.

## Từ lần sau: mở nhanh hơn

- Nhấp đúp **`Tao-Shortcut-Desktop.bat`** một lần. Trên Desktop sẽ có biểu tượng **VATOpportunity Agent**.
- Từ đó, mỗi lần muốn dùng chỉ cần nhấp đúp biểu tượng này (hoặc nhấp đúp `Run-VATOpportunity.bat`).

**Giữ cửa sổ đen mở** trong lúc dùng app. Muốn tắt app thì đóng cửa sổ đó (hoặc bấm Ctrl+C).

## Nhập file Excel

1. Bấm **Import Excel**, nút nằm cạnh **Ask the agent** ở đầu trang.
2. Chọn một hoặc nhiều file `.xlsx`, `.xlsm` hoặc `.csv`. Không giới hạn dung lượng hay số dòng.
3. Chọn **Add them to the data in use** (cộng vào dữ liệu đang dùng) hoặc **Use them as a new dataset** (dùng riêng dữ liệu mới).
4. Để nguyên ô **Analyse right away**, bấm **Import**. Agent phân tích dữ liệu mới ngay sau đó.

File cần có đủ 13 cột: `invoice_id`, `line_id`, `invoice_date`, `buyer_id`, `seller_id`, `buyer_region`, `seller_region`, `product_category`, `quantity`, `net_amount`, `VAT_rate`, `VAT_amount`, `status`. Thứ tự cột tùy ý; tên cột không phân biệt chữ hoa, dấu cách hay gạch nối (`Invoice ID` cũng được); cột thừa bị bỏ qua. App đọc mọi sheet có đủ 13 cột (dòng tiêu đề nằm trong 20 dòng đầu sheet) và bỏ qua các sheet khác. Ngày có thể là ô ngày của Excel hoặc chữ dạng `2026-03-09`.

File mẫu: trong app vào **Data → Sample files** (mỗi mẫu có bản Excel và CSV), hoặc mở http://localhost:8000/data/samples/template_invoices.xlsx.

Tốc độ đo trên máy phát triển (i5-10300H, 16 GB RAM): 287.502 dòng trong 6 sheet mất khoảng 9 giây; 1,29 triệu dòng (2 file, 85 MB) mất khoảng 38 giây. Khi máy thiếu RAM, app tự chuyển sang đọc từng dòng: tốn rất ít bộ nhớ nhưng chậm hơn (khoảng 3 phút cho 1 triệu dòng).

## Gặp lỗi?

| Hiện tượng | Cách xử lý |
|---|---|
| Cửa sổ báo *"VATOpportunity Agent needs Python…"* | Máy chưa có Python phù hợp. Bấm một phím bất kỳ để mở trang tải Python, cài xong (bước 1) rồi nhấp đúp lại |
| Cửa sổ báo *"Some files of the app are missing"* | Bạn đang mở file bat ngay trong file ZIP. Chuột phải vào ZIP → *Extract All*, rồi mở file bat trong thư mục vừa giải nén |
| Cửa sổ báo *"Could not unpack the bundled libraries"* | Kiểm tra ổ đĩa còn trống ít nhất 200 MB và thư mục app cho phép ghi, rồi nhấp đúp lại |
| Cổng 8000 đang bận | App tự dùng cổng kế tiếp (8001, 8002…). Địa chỉ đúng hiện trong cửa sổ đen |
| Trình duyệt không tự mở | Mở tay địa chỉ hiện trong cửa sổ đen, thường là http://localhost:8000 |
| Muốn agent dùng LLM cục bộ (chế độ *Thorough*) | Cài Ollama (https://ollama.com), chạy `ollama pull qwen2.5:1.5b`, rồi bật lại app. Không có Ollama thì app vẫn chạy ở chế độ *Quick* |

## Lưu ý an toàn

App không có đăng nhập. Mặc định nó chỉ mở cho chính máy của bạn (`localhost`). Nếu muốn người khác trong mạng nội bộ cùng dùng, chạy `Run-VATOpportunity.bat --host 0.0.0.0`, nhưng chỉ làm vậy trong mạng tin cậy, vì ai vào được địa chỉ đó cũng nhập được dữ liệu và ghi quyết định duyệt.

## macOS / Linux

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run_local.py
```
