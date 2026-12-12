# Thiết kế UI/UX của NexusRAG

Thư mục này chứa toàn bộ quy trình thiết kế lại giao diện desktop. Thứ tự đọc: 01 → 00 → 02 → 03 → 04 → 06 → 07.
Nguyên tắc chung: **chưa thêm tính năng mới**. Mọi quyết định giao diện phải truy ngược được về định vị sản phẩm (01) và bằng chứng từ hiện trạng (00).

## Quy trình và trạng thái

| Bước | Nội dung | Tài liệu | Trạng thái |
|---|---|---|---|
| 0 | Audit hiện trạng: ảnh chụp, số đo, phát hiện | [00_AUDIT.md](00_AUDIT.md) | ✅ Xong |
| 1 | Định vị sản phẩm, persona, concept, 7 nguyên tắc | [01_PRODUCT_FOUNDATION.md](01_PRODUCT_FOUNDATION.md) | ✅ Đã duyệt 2026-12-11 |
| 1b | Kế hoạch phỏng vấn để kiểm giả thuyết | [05_RESEARCH_PLAN.md](05_RESEARCH_PLAN.md) | 🔄 Chạy song song với bước 5 |
| 2 | Kiến trúc thông tin, màn hình, luồng, trạng thái | [02_IA_FLOWS.md](02_IA_FLOWS.md) | ✅ Đã duyệt (D1–D5) |
| 3 | Luật thiết kế và design tokens (đã kiểm độ tương phản) | [03_DESIGN_RULES.md](03_DESIGN_RULES.md) | ✅ Đã duyệt |
| 4 | Wireframe 8 màn hình ở 1440 | [04_WIREFRAMES.md](04_WIREFRAMES.md) | ✅ Đã duyệt |
| 5 | Hi-fi sáng/tối + prototype bấm được, rà theo checklist ở 03 §8 | [06_HIFI.md](06_HIFI.md) · [prototype](prototype/index.html) | ✅ Xong (H1–H9 đã ghi vào 03) |
| 6 | Dựng component sau feature flag; backend: nhiều chat (D1), nguồn ở cấp con số | [07_BUILD.md](07_BUILD.md) · [ảnh](build/) | ✅ Xong (bật bằng `?ui=v2`) |
| 7 | Chuyển từng màn hình, mỗi màn một PR nhỏ, có ảnh chụp so sánh | — | ⏳ |
| 8 | Usability test: 5 nhiệm vụ, mục tiêu ≥ 90% hoàn thành | — | ⏳ |

## Quyết định đã chốt (2026-12-11)

1. Đối tượng chính: chuyên viên phân tích tài chính/vận hành (01 §A3–A4).
2. Luận điểm khác biệt: "câu trả lời bảo vệ được", tương tác đặc trưng "Truy vết" (01 §A5).
3. D1–D5 (02 §8): nhiều chat trong một workspace; bỏ top bar; Documents thành trang riêng; giao diện tiếng Anh; ba chế độ Quick / Thorough / Research.
4. Bố cục theo wireframe W1–W8.
5. Phỏng vấn (05) chạy **song song** với hi-fi; kết quả phỏng vấn có thể buộc sửa hi-fi trước bước 7.
6. Từ bước 6, làm tiếp theo kế hoạch mà không dừng ở từng điểm duyệt (chủ sản phẩm giao, 2026-12-11), với điều kiện mỗi bước vẫn qua checklist 03 §8 và có kiểm thử. Quyết định quan trọng ghi lại trong tài liệu của bước đó.

## Cấu trúc thư mục

```
docs/design/
├── README.md                 quy trình và trạng thái (file này)
├── 00_AUDIT.md               audit hiện trạng
├── 01_PRODUCT_FOUNDATION.md  định vị, persona, concept, nguyên tắc
├── 02_IA_FLOWS.md            kiến trúc thông tin và luồng
├── 03_DESIGN_RULES.md        token và luật thiết kế
├── 04_WIREFRAMES.md          wireframe kèm chú thích
├── 05_RESEARCH_PLAN.md       kế hoạch phỏng vấn
├── 06_HIFI.md                hi-fi, kết quả rà checklist, điều chỉnh H1–H9
├── 07_BUILD.md               bước 6: giao diện v2 sau feature flag, khác biệt so với thiết kế, kiểm thử
├── prototype/index.html      prototype bấm được (mở thẳng bằng trình duyệt)
├── hifi/                     37 ảnh chụp prototype + checks.json
├── build/                    ảnh chụp giao diện v2 chạy với dữ liệu và model thật
├── audit/                    ảnh chụp giao diện hiện tại
├── wireframes/               nguồn HTML và ảnh PNG
└── tools/                    contrast.py, render_wireframes.cjs, render_hifi.cjs, test_prototype.cjs
```
