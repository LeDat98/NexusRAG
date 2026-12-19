# 04 · Wireframe (độ trung thực thấp)

> Bước 4. Thang xám có chủ ý: chỉ duyệt **bố cục, thứ bậc thông tin và hành vi**, chưa bàn chuyện màu (màu ở bước 5).
> Kích thước thật ở 1440×900, theo token bố cục trong `03_DESIGN_RULES.md` §4. Hành vi ở 1280 và 1920 theo `02_IA_FLOWS.md` §3.
> Nguồn: [`wireframes/wireframes.html`](wireframes/wireframes.html) (mở với `#w1` … `#w8`). Render lại: `node docs/design/tools/render_wireframes.cjs`.
> Số đỏ trên ảnh tương ứng với các dòng chú thích bên dưới; mỗi dòng ghi nguyên tắc (N#) hoặc phát hiện audit (F#) mà nó giải quyết.

---

## W1 · Home (S1)

![W1](wireframes/w1.png)

1. **Continue:** chat và report gần đây trên mọi workspace. Quay lại việc cũ chỉ cần 1 bấm. *Chặng 7, F10.*
2. Report chạy nền xong thì hiện trạng thái ngay tại đây. *N4.*
3. Thẻ workspace nói tình trạng bằng lời ("3 documents ready"), không dùng "chunks" hay "indexed". *F7, §6 của 03.*

## W2 · Chat mới, tài liệu đã sẵn sàng (S2)

![W2](wireframes/w2.png)

1. Đặt kỳ vọng ngay từ đầu: câu trả lời chỉ lấy từ các tài liệu này và có nguồn để kiểm. *N2 (hiệu chỉnh niềm tin từ trước khi hỏi).*
2. Ô nhập ở giữa; chỉ có Add files và Mode; không có lựa chọn bắt buộc. *N3, F5.*
3. Tình trạng tài liệu hiện trước khi hỏi, trả lời câu "tài liệu vào hết chưa?". *Chặng 1.*
4. Câu hỏi gợi ý dựa trên tài liệu. *J1. Lưu ý: việc tự sinh gợi ý là tính năng, phải qua bộ lọc ở A; nếu chưa duyệt thì dùng 3 câu mẫu cố định theo loại tài liệu.*

## W3 · Đọc câu trả lời, rê chuột lên một con số (S3, pane đóng)

![W3](wireframes/w3.png)

1. Header chỉ có tên chat, Export và ⋯. Không còn công tắc. *F5.*
2. StatusLine một dòng, gập sẵn chi tiết. *N4.*
3. **Tương tác đặc trưng:** con số có gạch chân chấm; hover mở đoạn gốc với con số được tô, ghi "1 of 2 sources for this figure", Enter để mở pane. *N1.*
4. Khối **Analysis** có hình thức khác (viền trái + nhãn) để người đọc lướt vẫn thấy đây không phải số trong tài liệu. *N2, F4.*
5. Chart rộng 880px, vượt cột đọc 720px. *N5.*
6. Composer: Mode nằm sát nút gửi. *N3.*

## W4 · Kiểm chứng một con số tính bằng code (S3, pane mở)

![W4](wireframes/w4.png)

1. Pane mở ở 1440 thì sidebar tự thu còn 56px, main còn 824px (≥ 640). *02 §3, N5.*
2. Con số đang xét giữ nền tô; vị trí cuộn của câu trả lời không đổi. *N1.*
3. Dòng nguồn gốc: "Computed with Python · 8 of 32 rows used". *F1.*
4. Phép tính một dòng, kèm mô tả truy vấn. *N1.*
5. Chỉ hiện **các dòng được dùng**, viền quanh ô tham gia phép tính, có dòng tổng. "Show all 32 rows" để xem toàn bộ. *F1 (hiện tại mở cả file, không đánh dấu gì).*
6. Analysis và **Not in your documents** dùng cùng một hình thức. *N2.*

## W5 · Research đang chạy (S3)

![W5](wireframes/w5.png)

1. Chấm "đang chạy" trên chat trong sidebar, nên người dùng yên tâm rời đi. *N4, J3.*
2. Một dòng trạng thái: giai đoạn, số nguồn đã đọc, thời gian còn lại, nút Stop; thanh tiến độ. *N4.*
3. Câu hỏi con viết bằng lời của người dùng, kèm cách lấy dữ liệu (computed / reading / web). *N4, N2.*
4. Nói rõ là được phép rời đi và sẽ được báo khi xong. *N4.*

## W6 · Report xong, mở trong pane, kiểm trước khi xuất (S3)

![W6](wireframes/w6.png)

1. Chat giữ thẻ tóm tắt (3 phát hiện); report đầy đủ mở ở pane, nên vẫn hỏi tiếp được bên trái. *N5, J4.*
2. **Kiểm trước khi xuất:** "2 statements have no source" kèm [Review] và [Export anyway]. *N6.*
3. Hàng KPI mở đầu, con số truy vết được như trong chat. *N1, peak–end.*
4. Mục lục có phần "Our calculations · Not covered by the sources". *N2.*

## W7 · Documents (S4), chọn một tài liệu

![W7](wireframes/w7.png)

1. Tên dễ đọc ở dòng trên, tên file nhỏ ở dòng dưới; bảng thay cho cột thẻ 240px. *F7.*
2. Lỗi nói lý do và cách sửa ngay trong dòng ("Can't read: scanned pages, no text · Retry with OCR"). *03 §5.8.*
3. Vùng thả file nằm ở trang Documents (và S2), không chiếm chỗ thường trực cạnh chat. *F7.*
4. Quyền truy cập viết bằng lời ("Everyone in this workspace", "Restricted"). *Trạng thái không có quyền.*
5. Thông số kỹ thuật (parser, re-index) nằm sau "Advanced". *03 §6.*

## W8 · Settings (S5)

![W8](wireframes/w8.png)

1. Settings là một trang có tab, không còn là modal toàn màn hình. *F9.*
2. Mỗi tùy chọn nói nó làm gì và **cái gì rời khỏi môi trường của bạn**, bằng lời thường. *A2 điểm 3.*
3. Chỉ một nút lưu. *F9 (hiện có 2 nút).*

---

## Chưa có trong wireframe (làm ở bước 5)

- Dark mode, ở 1280 (pane đè lên main) và 1920.
- Các trạng thái lỗi, không có quyền, hết ngân sách, "Not in your documents" ở dạng khối riêng.
- Bảng lệnh ⌘K.
- Tab Graph và tab Document trong pane.
- Members và Model & cost trong Settings.
