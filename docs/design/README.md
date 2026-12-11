# Thiết kế UI/UX của NexusRAG

Thư mục này chứa toàn bộ quy trình thiết kế lại giao diện desktop. Thứ tự đọc: 01 → 00 → 02 → 03 → 04.
Nguyên tắc chung: **chưa thêm tính năng mới**. Mọi quyết định giao diện phải truy ngược được về định vị sản phẩm (01) và bằng chứng từ hiện trạng (00).

## Quy trình và trạng thái

| Bước | Nội dung | Tài liệu | Trạng thái |
|---|---|---|---|
| 0 | Audit hiện trạng: ảnh chụp, số đo, phát hiện | [00_AUDIT.md](00_AUDIT.md) | ✅ Xong |
| 1 | Định vị sản phẩm, persona, concept, 7 nguyên tắc | [01_PRODUCT_FOUNDATION.md](01_PRODUCT_FOUNDATION.md) | 📝 Chờ duyệt |
| 1b | Kế hoạch phỏng vấn để kiểm giả thuyết | [05_RESEARCH_PLAN.md](05_RESEARCH_PLAN.md) | 📝 Sẵn sàng; cần người dùng thật |
| 2 | Kiến trúc thông tin, màn hình, luồng, trạng thái | [02_IA_FLOWS.md](02_IA_FLOWS.md) | 📝 Chờ duyệt (D1–D5) |
| 3 | Luật thiết kế và design tokens (đã kiểm độ tương phản) | [03_DESIGN_RULES.md](03_DESIGN_RULES.md) | 📝 Chờ duyệt |
| 4 | Wireframe 8 màn hình ở 1440 | [04_WIREFRAMES.md](04_WIREFRAMES.md) | 📝 Chờ duyệt |
| 5 | Hi-fi sáng/tối + prototype bấm được, rà theo checklist ở 03 §8 | — | ⏳ Sau khi duyệt 1–4 và có kết quả 1b |
| 6 | Dựng component sau feature flag; backend: nhiều chat (D1), nguồn ở cấp con số | — | ⏳ |
| 7 | Chuyển từng màn hình, mỗi màn một PR nhỏ, có ảnh chụp so sánh | — | ⏳ |
| 8 | Usability test: 5 nhiệm vụ, mục tiêu ≥ 90% hoàn thành | — | ⏳ |

## Điểm duyệt (gate) hiện tại

Trước khi sang bước 5 cần chốt:

1. **Phân khúc và persona** (01 §A3–A4): chuyên viên phân tích tài chính/vận hành.
2. **Luận điểm khác biệt** (01 §A5): "câu trả lời bảo vệ được", với tương tác đặc trưng "Truy vết".
3. **Quyết định kiến trúc** D1–D5 (02 §8), quan trọng nhất là D1 (nhiều chat trong một workspace, cần backend).
4. **Bố cục** trong wireframe W1–W8.
5. Kết quả phỏng vấn (05), hoặc quyết định đi tiếp mà chưa phỏng vấn và chấp nhận rủi ro.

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
├── audit/                    ảnh chụp giao diện hiện tại
├── wireframes/               nguồn HTML và ảnh PNG
└── tools/                    contrast.py (tính độ tương phản), render_wireframes.cjs
```
