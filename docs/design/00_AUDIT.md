# 00 · Audit giao diện hiện tại

> Bước 0 của quy trình thiết kế. Chụp ngày 2026-12-11 trên bản `bd168f3`, dữ liệu mẫu "Helios Robotics · FY2024 review" (3 tài liệu, 1 câu hỏi chat và 1 báo cáo Research có sẵn).
> Mục đích: biết chính xác đang lệch chuẩn ở đâu và bao nhiêu, để các luật ở `03_DESIGN_RULES.md` có cơ sở.
> Mỗi phát hiện ghi mức độ và nguyên tắc liên quan (N1–N7 trong `01_PRODUCT_FOUNDATION.md`).

## 1. Ảnh chụp

| # | Màn hình | Ảnh |
|---|---|---|
| 1 | Trang chủ (danh sách knowledge base) | [01_home_light](audit/01_home_light.jpg) |
| 2 | Workspace trống | [02_workspace_empty_light](audit/02_workspace_empty_light.jpg) |
| 3 | Workspace mặc định, 1440px | [sáng](audit/03_workspace_light.jpg) · [tối](audit/03_workspace_dark.jpg) |
| 4 | Báo cáo Research | [04_research_report_light](audit/04_research_report_light.jpg) |
| 5 | Bấm trích dẫn tài liệu | [05_citation_opened_light](audit/05_citation_opened_light.jpg) |
| 6 | Kiểm chứng: trích dẫn có số trang | [06_verify_page_citation_light](audit/06_verify_page_citation_light.jpg) |
| 7 | Kiểm chứng: con số tính bằng code | [07_verify_computed_number_light](audit/07_verify_computed_number_light.jpg) |
| 8 | Knowledge graph | [sáng](audit/08_knowledge_graph_light.jpg) · [tối](audit/08_knowledge_graph_dark.jpg) |
| 9 | Cài đặt workspace | [09_workspace_settings_light](audit/09_workspace_settings_light.jpg) |
| 10 | Sửa system prompt | [10_system_prompt_light](audit/10_system_prompt_light.jpg) |
| 11 | Quản trị | [11_admin_light](audit/11_admin_light.jpg) |
| 12 | Workspace ở 1280px và 1920px | [1280](audit/12_workspace_1280_light.jpg) · [1920](audit/13_workspace_1920_light.jpg) |

![Workspace 1440 light](audit/03_workspace_light.jpg)

## 2. Số đo khách quan

Đo bằng `getComputedStyle` trên mọi phần tử hiển thị của màn workspace (1440×900, sáng), cộng với quét mã nguồn `frontend/src`.

| Chỉ số | Hiện tại | Mục tiêu (03) |
|---|---|---|
| Số cỡ chữ khác nhau trên một màn hình | **10** (9 · 10 · 10.5 · 11 · 11.5 · 12 · 14 · 14.5 · 16 · 24px) | ≤ 6 |
| Đoạn chữ nhỏ hơn 12px | **223** (149 đoạn 10px, 50 đoạn 10.5px) | 0 |
| Số màu chữ | 19 | ≤ 6 (3 mức chữ + accent + 2 ngữ nghĩa) |
| Số màu nền | 21 | ≤ 8 |
| Độ đậm chữ | 4 (400 · 500 · 600 · 700) | 3 |
| Bán kính bo góc | 5 giá trị | 3 + pill |
| Vùng bấm nhỏ hơn 24px | **177** | 0 dưới 24px; nút chính ≥ 32px |
| Class kích thước tùy ý `-[Npx]` trong code | 166 | 0 trong code mới |
| Màu hex/rgb viết cứng trong `.tsx` | 19 | 0 (dùng token) |
| Họ màu Tailwind viết cứng | 7 (blue, emerald, amber, purple, violet, sky, orange) | 0 ngoài token ngữ nghĩa |
| `ChatPanel.tsx` | 2.152 dòng, chứa header, toggles, message, citation, composer, system prompt | Tách theo thành phần (bước 6) |
| Primitive UI dùng chung | 10 (không có Tooltip, Tabs, Dialog, Menu) | Mỗi panel đang tự làm phần này |

## 3. Phát hiện

### Nghiêm trọng: chặn trực tiếp luận điểm "câu trả lời bảo vệ được"

**F1. Chuỗi truy vết con số bị đứt** · N1
- Con số "+65.0%" (Asia-Pacific) có chip dữ liệu. Bấm vào thì mở **toàn bộ file CSV 32 dòng** ở cột hẹp; không dòng nào được đánh dấu, không có phép tính. Người dùng phải tự tính lại. ([ảnh 7](audit/07_verify_computed_number_light.jpg))
- Tooltip của chip dữ liệu là **log code thô** (tên cột, `dtype: object`, mảng numpy).
- Chip có số trang thì nhảy đúng mục ("6. Principal risks") nhưng cả mục được tô, không phải câu chứa con số. Bảng rủi ro bị ép vào cột rộng khoảng 270px: mỗi dòng 1–2 từ, cột thứ ba bị cắt. ([ảnh 6](audit/06_verify_page_citation_light.jpg))
- Biểu đồ có nhãn "Computed with Python" và "3 documents" (điểm tốt), nhưng điểm dữ liệu trên chart không bấm để ra nguồn được.

**F3. Bố cục 4 vùng, trọng tâm bị chia nhỏ** · N5
- Ở 1440px: sidebar 240, danh sách tài liệu 240, **chat 480**, pane 480. Câu trả lời, phần quan trọng nhất, chỉ chiếm 1/3 màn hình.
- Ở trạng thái mặc định, **pane phải trống** ("Select a document to view"): 480px ở 1440, **670px ở 1920**.
- Ở 1280px, sidebar tự thu nhỏ, chat còn 490px.
- Workspace trống: 3 cột, 2 cột trống, lời nhắc bắt đầu viết bằng chữ 12px màu nhạt. ([ảnh 2](audit/02_workspace_empty_light.jpg))

**F4. Mức chắc chắn không thể hiện bằng hình thức** · N2
- Model đã viết tốt: "That figure is my own calculation, not a number in the documents", mục "Not covered by the sources". Nhưng các câu này trông giống hệt câu có nguồn. Người đọc lướt sẽ không thấy.
- Không có trạng thái riêng cho "không tìm thấy trong tài liệu".

### Cao

**F2. Chip trích dẫn khó đọc và gây nhiễu câu** · N1, N7
- Chữ 10px, cao 18px (vùng bấm nhỏ hơn mức tối thiểu 24px).
- Nhãn là tên file bị cắt (`helios_annual…-P.4`), không phải tên người đọc hiểu.
- Mỗi trích dẫn tốn 2 vùng bấm (chip và icon KG) → một câu có thể có 4–6 vùng bấm nhỏ.
- 4 màu (xanh lá = tài liệu, cam = dữ liệu, tím = KG, xanh trời = web) mà không có chú thích.
- Chip hay rơi xuống một dòng riêng, cắt nhịp đọc ([ảnh 4](audit/04_research_report_light.jpg)).
- Khi mới tải trang, chip có lúc hiện "Source 3gz3" với tooltip "unknown (p.0)" cho tới khi danh sách tài liệu tải xong (thấy 1 lần khi dò; cần xác nhận lại).

**F5. Điều khiển kỹ thuật ở bề mặt chính** · N3
- 4 công tắc Research / Think / Search / Hybrid: cao 19px, chữ 10px, nằm ở header **cách ô nhập khoảng 780px** theo chiều dọc. Tooltip dùng thuật ngữ ("semantic search + grep/glob/read").
- Nút sửa system prompt nằm ngay header chat của mọi người dùng; khi mở, nó đẩy hội thoại xuống ([ảnh 10](audit/10_system_prompt_light.jpg)).
- Top bar luôn hiện chip `claude-sonnet-5-5` (cam) và `BAAI/bge-m3` (tím): thông tin kỹ thuật, thêm 2 màu.

**F7. Danh sách tài liệu chiếm chỗ thường trực nhưng không đọc được** · N5, N7
- Ở 1440px tên file bị cắt còn "board…", "helios_…".
- Thẻ tài liệu hiện "docling", "1 chunk", "2 tables": thuật ngữ nội bộ.
- Tab lọc tràn ra ngoài ("Failed" bị cắt). Nhãn "ADD DOCUMENTS" xuống dòng.
- Vùng tải lên chiếm 115px cố định kể cả khi kho đã đầy đủ.

**F9. Cài đặt workspace** · N7
- Modal toàn màn hình, ô nhập kéo dài 1.400px.
- **Lỗi:** chữ trong select bị cắt theo chiều dọc ("owner", "viewer", "Server default").
- Có 2 nút lưu ("Save policies" và "Save").
- Cài đặt kỹ thuật (KG Language, Entity Types) đứng trước chính sách dữ liệu.
([ảnh 9](audit/09_workspace_settings_light.jpg))

### Trung bình

**F6. Hệ thị giác không nhất quán** · N7: xem số đo ở mục 2.

**F8. Gọi tên không nhất quán**
- Cùng một khái niệm có 4 tên: "Knowledge Bases" (trang chủ), "Workspace" (breadcrumb), "WORKSPACES" (sidebar), "Dashboard" (nút quay lại, thực chất dẫn về danh sách Knowledge Bases).

**F10. Trang chủ nghèo thông tin**
- Chỉ có thẻ workspace (tên, số tài liệu, ngày). Không có hội thoại gần đây, việc đang chạy hay báo cáo gần đây. Người dùng quay lại không có điểm tiếp tục.

**F13. Một luồng chat cho mỗi workspace**
- Không có lịch sử nhiều hội thoại; nút xóa chat xóa cả luồng. Chặng 7 trong hành trình (tìm lại việc cũ) không làm được.

### Thấp

**F11. Trang quản trị** hiển thị đường dẫn API thô ("POST /api/v1/rag/chat/6/stream") trong nhật ký. Chấp nhận được với admin, nhưng nên có cột "Hành động" dễ đọc trước.

## 4. Những điểm tốt cần giữ

- **Evidence chart:** tiêu đề là kết luận, có nhãn loại ("KEY FIGURES", "COMPARISON"), nhãn nguồn ("3 documents", "Computed with Python"), nút xem số liệu, CSV, PNG, phóng to.
- **Nội dung báo cáo Research:** tóm tắt điều hành, tách "Our calculations", "Not covered by the sources". Chỉ cần UI làm nổi bật đúng các phần này.
- **Trình xem tài liệu:** có mục lục, bấm trích dẫn nhảy tới đúng mục.
- Một họ chữ (DM Sans), màu thương hiệu xanh nhất quán, đã có cả sáng và tối.
- Hành vi tốt ở nút copy text / copy markdown / export report.

## 5. Tóm tắt cho bước tiếp theo

| Ưu tiên | Phát hiện | Xử lý ở |
|---|---|---|
| 1 | F1, F4: truy vết con số và mức chắc chắn | 02 (luồng kiểm chứng), 03 (citation, provenance), 04 (wireframe pane nguồn) |
| 2 | F3, F7, F13: bố cục và điều hướng | 02 (kiến trúc vùng), 04 |
| 3 | F2, F5: chip và điều khiển | 03 (giải phẫu thành phần) |
| 4 | F6, F8, F9: hệ thị giác, tên gọi, cài đặt | 03 (token, thuật ngữ) |

Lỗi chức năng nhỏ (F9 select bị cắt, F2 chip "Source xxxx" khi đang tải) sẽ được sửa trong bước 7 cùng màn hình tương ứng, không sửa lẻ bây giờ.
