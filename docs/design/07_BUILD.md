# Bước 6 · Dựng giao diện v2 sau feature flag

Bước này đưa prototype (06) vào code thật mà không làm hỏng giao diện cũ. Backend có thêm ba thứ mà prototype cần (06 §7), còn frontend có một bộ màn hình mới nằm sau một cờ (flag).

## 1. Cách bật

| Cách | Tác dụng |
|---|---|
| Mở `/?ui=v2` | Bật v2 cho trình duyệt này (lưu ở `localStorage.nexusrag_ui`) |
| Mở `/?ui=classic`, hoặc menu tài khoản → *Switch to classic UI* | Quay về giao diện cũ |
| Build với `VITE_UI_V2=1` | Bật v2 mặc định cho bản build đó; từng trình duyệt vẫn tắt được |

Khi bật v2, các màn hình cũ vẫn mở được ở `/knowledge-bases/:id` và `/admin`. v2 dùng chúng cho những phần chưa chuyển, ví dụ cài đặt workspace.

Các route của v2:

| Route | Màn hình (02) |
|---|---|
| `/` | Home: chat gần đây và danh sách workspace |
| `/w/:ws` | New chat |
| `/w/:ws/c/:chatId` | Chat |
| `/w/:ws/documents` | Documents |
| `/w/:ws/settings` | Settings: hiện chuyển sang màn hình cũ (xem §4) |

Nguồn đang mở được giữ trên URL (`?src=…&tab=source|doc`), nên tải lại trang hay bấm Back vẫn giữ nguyên pane.

## 2. Backend đã làm

### 6.1 Nguồn ở cấp con số (`app/services/provenance.py`)

Sau mỗi câu trả lời, server đọc mọi con số trong câu trả lời và tìm xem nó đến từ đâu:

- **Trích dẫn (`kind: "quote"`)**: con số khớp với một đoạn nguồn trong lượt đó. Kết quả gồm tài liệu, trang, câu trích có đánh dấu vị trí, vị trí trong đoạn nguồn (`at`), và nếu là bảng thì có tiêu đề cột, hàng và số thứ tự hàng. Nguồn mà câu đó trích được ưu tiên. Số đã làm tròn (65.0 so với 64.96) chỉ được nhận khi nguồn chính xác hơn. Số khác đơn vị (% với triệu) hoặc khác loại tiền thì không được nhận.
- **Phép tính (`kind: "calc"`)**: con số là kết quả của tool `calculate`. Kết quả gồm biểu thức, nguồn của từng số đầu vào, và kiểm chéo nếu tài liệu cũng nêu đúng con số đó. Hằng số dùng để đổi đơn vị (`* 100` khi ra phần trăm) không bị coi là số đầu vào.
- **Analysis**: prompt yêu cầu model đặt phần suy luận của chính nó trong khối ```` ```analysis ````. Server trả về vị trí các khối này. Số bên trong khối vẫn được truy nguồn.
- **Không tìm thấy (`not_found`)**: khi đã tìm mà câu trả lời không trích được nguồn nào, server trả về các truy vấn đã chạy, số đoạn đã đọc, và số tài liệu còn đang xử lý.

Kết quả được lưu vào cột `chat_messages.provenance` và gửi trong sự kiện `complete`.

### 6.2 Nhiều chat (D1) và tên ngắn cho tài liệu

- Bảng `chats` và cột `chat_messages.chat_id`. Tin nhắn cũ được gom thành một chat cho mỗi cặp (workspace, người dùng), đặt tên theo câu hỏi đầu tiên. Migration và đường nâng cấp lúc khởi động dùng cùng câu SQL; có test kiểm tra hai bản giống nhau.
- API: `GET/PATCH/DELETE /rag/chat/{ws}/chats[/{id}]` và `history?chat_id=`. `POST …/stream` nhận `chat_id` hoặc `new_chat`, gửi sự kiện `chat` trước tiên, và gửi `message_id` của câu trả lời đã lưu trong sự kiện `complete`. Client cũ không gửi gì thì vẫn dùng một thread như trước.
- `documents.display_name`: tên được rút từ tên file (`helios_annual_report_2024_FINAL(1).pdf` → `Helios annual report 2024`), có thể đổi tên. Để trống thì quay về tên rút từ file.

### Sửa trong lúc kiểm thử thật

- Dấu `$` trước chữ số là tiền, không phải công thức toán. Trước đây `$45M … $229.6M` bị hiểu là một đoạn toán: giao diện hiển thị sai, và server bỏ qua các con số đó khi truy nguồn. Cả hai phía giờ dùng cùng một quy tắc, có test ở cả hai.
- Hằng số tỉ lệ trong phép tính (`… * 100`, `/ 1000`) không còn bị coi là đầu vào cần truy nguồn. Trước đây `100` trong `9/311.5*100` bị khớp với múi giờ `+0100` trong email. Provenance được lưu cùng tin nhắn lúc trả lời, nên tin nhắn chạy trước khi sửa đã được tính lại một lần từ chính nội dung và nguồn đã lưu (21 trace, id không đổi).
- Server gửi `message_id` trong sự kiện `complete`, và câu trả lời được lưu với đúng id đó. Nhờ vậy link `?src=t:<msg>/t3` tạo lúc đang stream vẫn đúng sau khi tải lại trang.
- Đoạn nguồn bị cắt giữa phần mô tả ảnh (`![Bar chart … […]`) giờ hiện thành chú thích *Image: …* thay vì markdown thô (`markdown.ts`, có test).

## 3. Frontend v2 (`frontend/src/v2/`)

| File | Nội dung |
|---|---|
| `v2.css` | Token và component từ prototype, giới hạn trong `.v2`. Phần reset nằm trong `@layer base` để utility của Tailwind trong component dùng chung (biểu đồ) vẫn có tác dụng |
| `flag.ts` | Feature flag |
| `V2App.tsx` | Khung: sidebar · main · pane, các mốc 1280/1600 theo 02 §3, kéo đổi độ rộng pane, phím tắt ⌘K và ⌘⇧O |
| `Sidebar.tsx` | Đổi workspace, New chat, Search, Documents (có chấm cảnh báo), chat theo nhóm thời gian (đổi tên, xóa), Settings, menu tài khoản |
| `Composer.tsx` | [+] tải file · Mode · Send/Stop, tự giãn tới 8 dòng, nhớ chế độ đã chọn (mặc định Thorough theo 02) |
| `prepare.ts` | Biến vị trí con số và cụm trích dẫn thành link riêng trước khi parse markdown; tách khối analysis; sửa lỗi markdown hay gặp (có unit test) |
| `Answer.tsx` | Status line, số có gạch chân chấm, chip nguồn (tối đa 24 ký tự, "+N"), khối Analysis, biểu đồ, thông báo không tìm thấy, Copy kèm nguồn, Retry |
| `Popover.tsx` · `Evidence.tsx` | Popover khi rê chuột (hiện sau 250 ms, ẩn sau 160 ms, lật lên trên khi thiếu chỗ); nội dung tab Source: đoạn nguồn có tô vị trí, ô bảng được khoanh, phép tính kèm đầu vào |
| `Pane.tsx` | Tab Source / Document, nút ‹ › và phím `[` `]` theo thứ tự xuất hiện trong thread, trang chi tiết tài liệu |
| `markdown.ts` | Sửa markdown của đoạn nguồn: bảng bắt đầu giữa chừng, ảnh bị cắt giữa alt text. Tách riêng để test được |
| `pages.tsx` | Home, New chat (có trạng thái workspace trống với vùng kéo thả), Chat, Documents, Settings |
| `stream.ts` | Lượt hỏi chạy theo từng chat: rời chat khi đang trả lời thì câu trả lời vẫn chạy tiếp và vẫn thấy khi quay lại. Khi lưu xong, nguồn đang mở được chuyển sang id của tin đã lưu |
| `Palette.tsx` | ⌘K: chat, tài liệu, workspace, hành động |

Esc đóng lớp trên cùng trước (H3): dialog/menu, rồi popover, rồi pane.

## 4. Khác với thiết kế, và lý do

| Thiết kế | Đã làm | Lý do |
|---|---|---|
| Thorough = Think + **luôn** tìm trong tài liệu (02 §1) | Think bật, AI tự quyết có tìm hay không | Ở backend, "luôn tìm" chạy tìm kiếm trước rồi tắt tool. Khi đó model không gọi được `calculate`, nên mất truy vết phép tính, vốn là phần chính của luồng A. Thực tế chạy thử: ở Thorough model vẫn tìm trước khi trả lời |
| Tiến độ xử lý theo trang ("Reading · page 18 of 42") | Chỉ có trạng thái: Waiting / Reading / Ready / Failed | Pipeline xử lý chưa ghi lại tiến độ theo trang. Cần làm ở backend trước |
| Tab Graph và Report trong pane; trang Reports | Chưa làm | Report của Research đang nằm trong câu trả lời. Tách thành đối tượng riêng là việc của bước 7 |
| Settings mới (W8) | Nút mở màn hình cài đặt cũ | Không có backend mới; chuyển giao diện từng màn ở bước 7 |
| Quyền theo tài liệu trong pane tài liệu | Chỉ hiện chi tiết tài liệu | Giao diện quyền đã có ở màn hình cũ |
| Thumb up/down | Bỏ | Chưa có backend lưu đánh giá, nên không đặt nút không làm gì (01 §A) |
| Câu không có nguồn: nhãn "No source" ngay trong câu | Server đã đếm (`unsourced`), giao diện chưa gắn nhãn | Để sau khi có phản hồi phỏng vấn (05) về mức độ nhiễu |

## 5. Kiểm thử

**Tự động**

- Backend: 351 test pass, gồm `test_provenance.py` (21), `test_chats.py` (18), test cách ly giữa người dùng, và test kiểm tra `ALEMBIC_HEAD` khớp với migration mới nhất.
- Frontend: `tsc -b` sạch, `vite build` thành công, `vitest` 12 test cho `prepare.ts` và `markdown.ts`.
- Migration chạy trên bản sao dữ liệu thật (`nexusrag_l6`): upgrade, downgrade rồi upgrade lại, đều thành công. 4 tin nhắn cũ được gom vào 1 chat.

**Chạy thật với model** (Helios: báo cáo năm PDF, file CSV doanh số, email ban giám đốc; giao diện v2 điều khiển bằng Playwright)

| Câu hỏi | Chế độ | Kết quả |
|---|---|---|
| APAC thay đổi thế nào 2023→2024, biên lợi nhuận gộp? | Quick | 24/24 con số có nguồn, 4 là phép tính (tổng theo quý từ CSV, kiểm chéo khớp báo cáo năm). Tab Document tô đúng hàng Asia-Pacific và khoanh ô +65.0% |
| Nếu không có thiếu lidar Q3, doanh thu năm là bao nhiêu? | Thorough | 21/23 con số có nguồn; khối Analysis hiện đúng nhãn; phép tính 9/311.5 có hai đầu vào từ email và báo cáo năm |
| Helios trả cổ tức bao nhiêu mỗi cổ phiếu? | Quick | Model nói không có trong tài liệu; khung "Not found in your documents" liệt kê truy vấn đã chạy và số đoạn đã đọc |
| Viết bản tóm tắt kết quả theo vùng năm 2024 và rủi ro cung ứng chính | Research | Chia 3 câu hỏi con, đọc 3 tài liệu, 55s. 49 con số có nguồn, 35 chip; status line "Researched 3 questions · Searched 3 documents · 4 steps"; không lỗi console. Phần Limitations tự chỉ ra 37.6% (báo cáo) và 37.7% (tính từ CSV) lệch do làm tròn |

Ảnh chụp trong [`build/`](build/), chụp từ dữ liệu thật ở trên:

| Ảnh | Nội dung |
|---|---|
| `01_home` · `02_new_chat` | Home và New chat |
| `03_answer_popover` | Rê chuột lên 65.0%: popover hiện đúng hàng bảng, ô được khoanh |
| `04_source_table_cell` · `05_document_highlight` | Tab Source và tab Document: tô hàng, khoanh ô, ảnh trong tài liệu |
| `06_calc_popover` · `08_calc_pane_dark` | Phép tính: biểu thức và từng đầu vào kèm nguồn (sáng, tối) |
| `07_analysis_block` | Khối Analysis "not stated in your documents" |
| `09_not_found` | Không có trong tài liệu |
| `10_documents` | Danh sách tài liệu |
| `11_overlay_1180` | Dưới 1280 px: pane nổi trên nội dung, sidebar thu nhỏ |
| `12_palette_dark` | ⌘K |

 Thời gian 266s ở câu cổ tức là lần đầu sau khi khởi động lại server, gồm cả thời gian nạp model embedding.

**Chưa kiểm**

- Câu trả lời tiếng Việt dài (06 §6).
- Trình đọc màn hình. Phần đã có: role, aria-label, focus bằng bàn phím cho số và chip.
- Màn hình dưới 1024 px.

## 6. Còn lại cho bước 7

1. Chuyển từng màn hình, mỗi màn một PR nhỏ kèm ảnh so sánh, rồi đổi mặc định sang v2.
2. Backend: tiến độ xử lý theo trang; Report thành đối tượng riêng (tab Report, trang Reports, Export).
3. Settings mới (W8).
4. Nhãn "No source" cho câu không có nguồn, nếu phỏng vấn xác nhận là có ích.
5. Tách code (bundle hiện ~1.3 MB, Vite đã cảnh báo): tải lười KaTeX và biểu đồ.
6. Khi chạy dev với frontend và API khác cổng, ảnh trong tài liệu không tải được ở chế độ nhiều người dùng: cookie cho route ảnh không được lưu vì `fetch` đăng nhập không gửi `credentials`. Bản triển khai cùng origin không bị. Giao diện cũ cũng gặp lỗi này. Sửa bằng `credentials: "include"` ở request đăng nhập, kèm CORS `allow_credentials`.
