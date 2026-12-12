# 06 · Hi-fi và prototype bấm được (bước 5)

**Trạng thái:** xong · 2026-12-11. H1–H9 đã ghi vào `03`.
**Đầu vào:** token và luật ở `03`, màn hình và luồng ở `02`, wireframe W1–W8 ở `04`.
**Đầu ra:** một prototype HTML tự chứa, 37 ảnh chụp (sáng/tối, 1200–1920), kết quả rà theo checklist 03 §8, và 9 điều chỉnh ngược lại cho `03`.

---

## 1. Cách mở

Mở `docs/design/prototype/index.html` bằng trình duyệt (không cần server). Dữ liệu là bộ tài liệu demo Helios, nên mọi con số trong prototype đều có thật trong file nguồn.

| Muốn xem | Đường dẫn (thêm sau `index.html`) |
|---|---|
| Home | `#/` |
| Chat mới, tài liệu đã sẵn sàng | `#/w/helios` |
| Chat có câu trả lời (luồng A) | `#/w/helios/c/apac` |
| Bấm vào một con số tính bằng code | `#/w/helios/c/apac?src=apac-growth` |
| Research: kế hoạch → đang chạy → xong | `#/w/helios/c/brief?state=plan` rồi bấm **Start research** |
| Report trong pane | `#/w/helios/c/brief?src=report&tab=report` |
| Documents + quyền truy cập | `#/w/helios/documents?doc=board` |
| Settings → Data & privacy | `#/w/helios/settings?tab=privacy` |
| Workspace trống | `#/w/vendor` |
| Bảng trạng thái (03 §5.8) | `#/states` |
| Bản tối | thêm `?theme=dark`, hoặc menu người dùng → Dark |

Phím: `⌘K` tìm · `⌘⇧O` chat mới · `Esc` đóng · `[` `]` nguồn trước/sau · `⌘/` danh sách phím.

Dựng lại ảnh và kiểm tra:

```bash
node docs/design/tools/render_hifi.cjs     # 37 ảnh vào hifi/ + hifi/checks.json
node docs/design/tools/test_prototype.cjs  # 28 kiểm tra tương tác, in PASS/FAIL
```

---

## 2. Màn hình

### Luồng A · Hỏi → kiểm chứng (luồng quan trọng nhất)

| Bước | Ảnh | Điều cần thấy |
|---|---|---|
| Đọc câu trả lời | [03 sáng](hifi/03_chat_light.jpg) · [03 tối](hifi/03_chat_dark.jpg) | Chữ 16/26, không bong bóng, không avatar. Số có nguồn được gạch chân chấm. Chip nguồn một kiểu duy nhất (`Annual report · p.3`). Phần model tự suy luận nằm trong khối **Analysis · not stated in your documents**. |
| Rê chuột lên `65.0%` | [04 sáng](hifi/04_chat_hover_light.jpg) · [04 tối](hifi/04_chat_hover_dark.jpg) | Sau 250ms: popover có công thức `(72.6 − 44.0) / 44.0 = +65.0%`, đầu vào là 8 dòng dữ liệu, và dòng kiểm chéo "Matches Annual report · p.3". Đây là chỗ sửa F1. |
| Bấm vào số tính bằng code | [05 sáng](hifi/05_source_calc_light.jpg) · [05 tối](hifi/05_source_calc_dark.jpg) | Pane mở tab Source: công thức đầy đủ, **chỉ 8 dòng đã dùng** (không phải cả file 32 dòng), ô dùng trong phép tính được tô, nút "Show all 32 rows", code tính gập sẵn. Sidebar tự thu còn 56. |
| Bấm vào số trích từ PDF | [06 sáng](hifi/06_source_doc_light.jpg) · [06 tối](hifi/06_source_doc_dark.jpg) | Đúng trang 3, dòng Asia-Pacific được tô, ô `72.6` được đóng khung, bảng rộng đủ đọc (khác với bảng bị ép 270px ở audit). `2 of 14` và `‹ ›` để đi qua các nguồn. |
| Nguồn là email | [07](hifi/07_source_email_light.jpg) | Người gửi, ngày, đoạn được tô. |
| Tab Document, Graph | [08](hifi/08_document_tab_light.jpg) · [09](hifi/09_graph_tab_light.jpg) | Toàn văn có mục lục gập được; đồ thị chỉ gồm 7 thực thể của câu trả lời này. |
| Chọn chế độ | [10](hifi/10_mode_menu_light.jpg) | Ba mục, mỗi mục một dòng giải thích và thời gian ước tính. |

### Luồng B · Research → report → gửi đi

| Bước | Ảnh | Điều cần thấy |
|---|---|---|
| Kế hoạch | [11](hifi/11_research_plan_light.jpg) | 4 câu hỏi con sửa được, thời gian ước tính, nói rõ có dùng web. |
| Đang chạy | [12 sáng](hifi/12_research_running_light.jpg) · [12 tối](hifi/12_research_running_dark.jpg) | Một dòng trạng thái bằng ngôn ngữ thường, các bước ✓ / ⟳ / ○, nút Stop thay nút gửi, vòng xoay cạnh tên chat ở sidebar. Rời chat thì nhận toast khi xong. |
| Xong | [13](hifi/13_research_done_light.jpg) | Thẻ report: 3 phát hiện có số truy vết được, nhãn cảnh báo "2 statements without a source". |
| Report trong pane | [14 sáng](hifi/14_report_pane_light.jpg) · [14 tối](hifi/14_report_pane_dark.jpg) | Pane mở rộng 720. KPI, chart, số và chip trong report dùng cùng cơ chế truy vết. Hai câu không có nguồn mang nhãn "No source". |
| Xuất | [15](hifi/15_export_check_light.jpg) | Hộp kiểm trước khi xuất: liệt kê 2 câu không có nguồn, cho Review hoặc Export anyway. |

### Màn hình khác

| Màn hình | Ảnh |
|---|---|
| S1 Home | [01 sáng](hifi/01_home_light.jpg) · [01 tối](hifi/01_home_dark.jpg) |
| S2 Chat mới | [02](hifi/02_new_chat_light.jpg) · workspace trống [20](hifi/20_empty_workspace_light.jpg) |
| S4 Documents + quyền | [16 sáng](hifi/16_documents_light.jpg) · [16 tối](hifi/16_documents_dark.jpg) |
| S5 Settings → Data & privacy (đang có thay đổi chưa lưu) | [17 sáng](hifi/17_settings_privacy_light.jpg) · [17 tối](hifi/17_settings_privacy_dark.jpg) |
| ⌘K | [18 sáng](hifi/18_cmdk_light.jpg) · [18 tối](hifi/18_cmdk_dark.jpg) |
| Bảng trạng thái | [19 sáng](hifi/19_states_light.jpg) · [19 tối](hifi/19_states_dark.jpg) |

### Theo độ rộng màn hình

| Độ rộng | Ảnh | Sidebar · main · pane (đo được) |
|---|---|---|
| 1200 (pane đè lên) | [25](hifi/25_w1200_overlay_light.jpg) | 56 · 1144 · 560, có lớp mờ |
| 1280, pane Source | [21](hifi/21_w1280_source_light.jpg) | 56 · 664 · 560 |
| 1280, pane Report | [23](hifi/23_w1280_report_light.jpg) | 56 · **640** · 584 (pane tự hẹp lại để main không dưới 640) |
| 1440, pane Source | [05](hifi/05_source_calc_light.jpg) | 56 · 824 · 560 (khớp con số dự tính ở 02 §3) |
| 1440, pane Report | [14](hifi/14_report_pane_light.jpg) | 56 · 664 · 720 |
| 1920, pane Source | [22 sáng](hifi/22_w1920_source_light.jpg) · [22 tối](hifi/22_w1920_source_dark.jpg) | 260 · 1100 · 560 |
| 1920, pane đóng | [24](hifi/24_w1920_chat_light.jpg) | 260 · 1660, cột đọc vẫn 720 |

---

## 3. Điều chỉnh ngược lại cho `03` (phát hiện khi dựng hi-fi)

Vẽ thật ở độ phân giải đầy đủ làm lộ 9 chỗ luật còn thiếu hoặc mâu thuẫn. Mỗi điều đã được áp dụng trong prototype và sẽ được ghi vào `03` khi duyệt.

| # | Phát hiện | Điều chỉnh | Lý do |
|---|---|---|---|
| H1 | 03 không có token cho trạng thái hover/chọn, nên mỗi chỗ sẽ tự chọn màu | Thêm `hover` (đen/trắng 5,5–6%) và `selected` (8,5–10%), cùng `accent-hover` cho nút chính | Một lớp phủ dùng chung cho sidebar, menu, bảng, tab, chạy đúng trên cả 4 mặt nền |
| H2 | 03 §2.1 ghi mục sidebar 13px, nhưng §3.2 ghi 14px | Mục điều hướng chính 14px; danh sách chat 13px | Điều hướng cần đọc nhanh; lịch sử chat dài và dày nên dùng cỡ nhỏ hơn |
| H3 | 03 §7 ghi Esc đóng "popover → pane → dialog", ngược với thứ tự lớp | Esc đóng **lớp trên cùng trước**: popover → menu/dialog/⌘K → pane | Dialog nằm trên pane; nếu Esc đóng pane trước thì dialog bị treo lơ lửng |
| H4 | Luật "bo `full` chỉ cho badge và avatar" không tính tới công tắc | Công tắc bo bằng nửa chiều cao | Công tắc là quy ước quen thuộc; bo khác đi sẽ khó nhận ra |
| H5 | Đóng khung từng ô dùng trong phép tính trông nặng khi cả 8 dòng đều dùng | Bảng đầu vào của số tính bằng code: tô nền các ô. Trang tài liệu có một ô: đóng khung ô đó | Đóng khung chỉ có ích khi cần chỉ ra một ô giữa nhiều ô |
| H6 | Nhãn `Analysis` một mình chưa nói được vì sao khối này khác | Đổi thành **Analysis · not stated in your documents** | Người đọc cần biết ngay đây là suy luận của model, không phải nội dung trích từ tài liệu (N2) |
| H7 | Người mới không biết gạch chân chấm là bấm được | Thêm một dòng gợi ý dưới ô nhập, chỉ hiện ở vài phiên đầu: "Numbers with a dotted underline link to their source." | Tương tác đặc trưng phải được học trong lần đầu; cần kiểm ở bước 8 (T2) |
| H8 | Pane Report 720 ở màn 1280 sẽ ép main xuống 504 | Độ rộng pane = min(mong muốn, màn hình − sidebar − 640) | Giữ luật "main ≥ 640" ở mọi độ rộng (đo được: 640 ở 1280) |
| H9 | Cột màu năm 2023 trong chart chỉ đạt 1,5:1 (sáng) và 1,8:1 (tối) | Giữ màu nhạt (2023 là bối cảnh) nhưng bắt buộc có: giá trị khi rê chuột, nút **Table** chuyển sang bảng số, chú thích màu | Theo luật dataviz: độ tương phản thấp thì phải có nhãn hoặc bảng thay thế |

Không có thay đổi nào đụng tới bảng màu chính hay thang cỡ chữ.

---

## 4. Rà theo checklist 03 §8

Số đo lấy tự động từ 37 ảnh (`hifi/checks.json`); phần tương tác lấy từ `test_prototype.cjs`.

| Mục | Kết quả | Bằng chứng |
|---|---|---|
| Một vùng trọng tâm ở 1280 / 1440 / 1920; main ≥ 640 | ✅ | Bảng độ rộng ở §2: main nhỏ nhất là 640 (1280, pane Report) |
| Không chữ < 12px; chữ đọc 16px; chỉ dùng cỡ trong thang | ✅ | 0 đoạn chữ < 12px (audit: 223). Cỡ dùng: 12 · 13 · 14 · 16 · 20 · 24 · 32, đúng thang (audit: 10 cỡ) |
| Chỉ dùng token màu; màu có nghĩa | ✅ | 0 màu chữ ngoài bảng token ở cả hai chế độ (audit: 19 màu chữ) |
| Số có nguồn truy vết được bằng hover, tới đúng chỗ bằng 1 lần bấm | ✅ | Kiểm tra tự động: popover sau 250ms; 1 lần bấm mở đúng trang và đúng ô `72.6` |
| Phần không có nguồn khác hình thức | ✅ | Khối Analysis trong chat và report; nhãn "No source"; hộp kiểm khi xuất |
| Đủ trạng thái ở 5.8, có ảnh | ✅ | Bảng trạng thái: đang tải, đang stream, không tìm thấy, lỗi, không có quyền, pane đang tải, đang tải tài liệu lên, danh sách trống |
| Không thuật ngữ nội bộ ở bề mặt chính | ✅ | Không còn chunk, hybrid, KG, RRF. "Searched 3 documents", "Reading 6 of 9 sources" |
| Vùng bấm ≥ 24/32; focus thấy được; dùng được bằng bàn phím | ✅ | 0 vùng bấm < 24px (audit: 177). Tab tới con số mở popover, Enter mở nguồn, `[ ]`, Esc, ⌘K, ⌘⇧O đều qua kiểm tra |
| Sáng và tối đạt độ tương phản ở 1.3 | ✅ | Chỉ dùng cặp màu đã tính ở 03 §1.3. Ngoại lệ có chủ ý là cột 2023 trong chart (H9) |
| Ảnh ở 1280 / 1440 / 1920 × sáng / tối | ✅ | 37 ảnh, gồm 12 ảnh tối |

**Kiểm tra tương tác (28/28 đạt):** độ trễ popover, popover giữ khi rê vào, 1 lần bấm mở pane, đánh dấu đúng ô, số trong câu trả lời giữ nền nhấn khi pane mở, sidebar tự thu và tự mở lại, `[ ]`, Show all rows, Esc theo thứ tự lớp, Tab và Enter, menu Mode, ⌘K, chart chuyển sang bảng, Research chạy rồi báo toast khi người dùng ở trang khác, report mở ở 720, kiểm tra trước khi xuất, chỉ một nút Save và chỉ hiện khi có thay đổi (sửa F9), pane đè lên ở < 1280 và đóng khi bấm lớp mờ, không có lỗi JS.

---

## 5. So với hiện trạng (00)

| Phát hiện ở audit | Hi-fi xử lý thế nào |
|---|---|
| F1 · bấm số tính bằng code mở cả CSV 32 dòng, tooltip là log code | Popover có công thức một dòng; pane chỉ hiện 8 dòng đã dùng, tô ô, có kiểm chéo với báo cáo |
| F2 · chip 10px cao 18px, 4 màu, nhấp nháy "Source 3gz3" | Chip 13px cao 22px (vùng bấm 26px), một kiểu, tên dễ đọc; skeleton giữ đúng hình dạng |
| F3 · bố cục 4 vùng, pane trống | Pane đóng mặc định, chỉ mở khi cần |
| F4 · phần model tự tính trông giống phần có nguồn | Khối Analysis + nhãn "No source" |
| F5 · công tắc 19px ở header, model chip ở top bar | Mode menu trong ô nhập; không còn top bar; model ở Settings → Model |
| F7, F8 · tên bị cắt, thuật ngữ, 4 tên cho cùng một thứ | Documents thành trang riêng có cột rộng; thuật ngữ theo bảng ở 02 §1 |
| F9 · settings toàn màn hình, select bị cắt chữ, 2 nút lưu | Settings là trang có tab; select đủ rộng; một thanh lưu chỉ hiện khi có thay đổi |
| F10 · Home thưa | Home có "Continue", việc đang chạy và thẻ workspace kèm tình trạng tài liệu |
| F11 · audit log hiện đường dẫn API | Activity log viết thành câu: "Lan Nguyen restricted … to 3 people" |
| F13 · một chat cho mỗi workspace | Sidebar có danh sách chat nhóm theo thời gian (cần D1 ở backend) |

---

## 6. Chưa làm trong prototype

- **Admin (S6):** chỉ áp token, không đổi cấu trúc; để bước 7.
- Stream từng chữ thật, kéo thả file, tìm kiếm thật trong ⌘K, bấm vào node trong Graph: chỉ mô phỏng.
- Phân quyền theo vai trò (Viewer không thấy Settings → Model): chưa thể hiện.
- Nội dung không phải tiếng Anh: giao diện tiếng Anh theo D4, nhưng chưa thử câu trả lời tiếng Việt dài (chữ có dấu cao hơn, cần xem lại line-height ở bước 7).

---

## 7. Bước 6 cần gì từ backend

Prototype giả định dữ liệu mà backend hiện chưa trả về. Đây là danh sách cho bước 6, xếp theo mức ảnh hưởng tới luồng A:

1. **Nguồn ở cấp con số (span-level):** mỗi con số trong câu trả lời gắn với tài liệu, trang, và vị trí đoạn hoặc ô bảng. Hiện chỉ có nguồn ở cấp câu.
2. **Truy vết phép tính:** với số tính bằng code, trả về công thức dạng đọc được, các dòng đầu vào (id dòng trong file), và kết quả kiểm chéo nếu tài liệu cũng nêu con số đó.
3. **Đánh dấu Analysis:** câu nào là suy luận không có nguồn, để render khối Analysis và đếm "statements without a source" cho report.
4. **Nhiều chat (D1):** bảng `chats`, cột `chat_id` trên `chat_messages`, chuyển thread hiện có thành chat đầu tiên.
5. **Tên ngắn cho tài liệu** (`Annual report 2024` thay vì tên file) và tiến độ xử lý theo trang (`Reading · page 18 of 42`).
6. **Tín hiệu "không tìm thấy":** khi tìm không ra, trả về các từ khóa đã tìm và tài liệu còn đang xử lý, thay vì để model tự viết câu trả lời.

---

## 8. Duyệt

Chủ sản phẩm giao làm tiếp không cần chờ duyệt từng bước (2026-12-11). Ba mục dưới đây được coi là chốt và đi vào bước 6:


1. Hi-fi và prototype ở §2.
2. 9 điều chỉnh H1–H9 cho `03`.
3. Thứ tự công việc backend ở §7 cho bước 6.

Kết quả phỏng vấn (05) vẫn có thể đổi hi-fi trước bước 7, nhất là H7 (gợi ý gạch chân) và vị trí chip nguồn.
