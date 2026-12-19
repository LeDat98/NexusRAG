# 03 · Luật thiết kế và design tokens

> Bước 3. Mỗi luật ghi nguyên tắc gốc (N1–N7, `01_PRODUCT_FOUNDATION.md`) hoặc phát hiện audit (F#, `00_AUDIT.md`). Luật không ghi được nguồn gốc thì không đưa vào.
> Độ tương phản ở mục 1.3 được **tính** bằng công thức WCAG 2.x từ giá trị OKLCH (script `docs/design/tools/contrast.py`), không ước lượng bằng mắt.
> Phạm vi: desktop 1280–1920px. Chưa thiết kế mobile.
> Cập nhật sau bước 5: áp dụng điều chỉnh H1–H9 từ `06_HIFI.md` §3 (đánh dấu bằng mã H#).

---

## 1. Màu

### 1.1 Nguyên tắc dùng màu (N7, N2)

1. Giao diện là **trung tính ấm** (giữ bản sắc kem/xanh hiện tại). Màu chỉ xuất hiện khi mang nghĩa.
2. **Một màu nhấn** (xanh sage) dùng cho: hành động chính, focus, mục đang chọn, và **con số truy vết được** (mục 5.2).
3. Màu ngữ nghĩa (success / warning / danger) chỉ dùng cho trạng thái, luôn đi kèm icon và chữ.
4. Loại nguồn (Document / Data / Web / Analysis) phân biệt bằng **icon và nhãn**, không bằng màu (thay 4 màu chip hiện tại, F2).
5. Bảng màu biểu đồ (Sage chart palette, `components/rag/charts/model.ts`) là hệ riêng, chỉ dùng trong vùng vẽ của chart. Màu "bối cảnh" (`muted`, ví dụ năm so sánh) được phép dưới 3:1, nhưng khi đó chart **bắt buộc** có chú thích màu, giá trị khi rê chuột và nút chuyển sang bảng (H9).
6. Không có màu viết cứng trong component. Chỉ dùng token (F6: hiện có 19 mã hex và 7 họ màu Tailwind viết cứng).

### 1.2 Token

| Token | Sáng | Tối | Dùng cho |
|---|---|---|---|
| `canvas` | `#faf9f6` | `#111613` | Nền vùng main |
| `surface-1` | `#f3f3ed` | `#0c110d` | Sidebar, nền context pane |
| `surface-2` | `#ffffff` | `#1a201c` | Thẻ, popover, menu, composer |
| `surface-sunken` | `#eeede7` | `#090d0a` | Khối code, ô nhập bị khóa, nền tô của bảng |
| `border` | `#e1e0d8` | `#262d28` | Đường chia vùng, viền thẻ (trang trí) |
| `border-strong` | `#bfbeb5` | `#3c453f` | Viền khi hover, đường kẻ bảng đậm |
| `control-border` | `#828880` | `#6c746d` | Viền ô nhập, checkbox, select (cần ≥ 3:1) |
| `text-1` | `#171f1a` | `#e9e8e1` | Chữ chính, tiêu đề |
| `text-2` | `#465049` | `#b6b9af` | Chữ phụ, nhãn |
| `text-3` | `#646f67` | `#8d958c` | Meta, placeholder, thời gian. Chỉ dùng ≥ 12px |
| `accent` | `#007343` | `#3db07c` | Nền nút chính, focus ring, thanh chọn |
| `accent-text` | `#00663a` | `#64c897` | Chữ/link màu nhấn, gạch chân số truy vết |
| `accent-subtle` | `#ddf3e6` | `#132c20` | Nền mục đang chọn, nền tô đoạn nguồn |
| `on-accent` | `#fafdfb` | `#08120c` | Chữ trên nền `accent` |
| `success` | `#006e3b` | `#5ec386` | Trạng thái xong (kèm icon ✓) |
| `warning` / `warning-subtle` | `#975800` / `#fdecd1` | `#ebb25f` / `#342611` | Đang xử lý lâu, sắp hết ngân sách, câu chưa có nguồn khi xuất |
| `danger` / `danger-subtle` | `#be222a` / `#ffe7e4` | `#f47b74` / `#3a211f` | Lỗi, hành động xóa |
| `accent-hover` | `#00663a` | `#64c897` | Nền nút chính khi hover (H1, bước 5) |
| `hover` | `rgb(23 31 26 / .055)` | `rgb(233 232 225 / .06)` | Lớp phủ khi rê chuột lên mục sidebar, menu, dòng bảng, nút ghost (H1) |
| `selected` | `rgb(23 31 26 / .085)` | `rgb(233 232 225 / .1)` | Lớp phủ cho mục đang chọn: chat đang mở, tab, dòng bảng đang chọn (H1) |

`hover` và `selected` là **lớp phủ trong suốt**, không phải màu nền: cùng một token chạy đúng trên `canvas`, `surface-1` và `surface-2` ở cả hai chế độ. Context pane dùng `surface-2` (không phải `surface-1` như bản đầu) để tách khỏi main bằng độ sáng, giống thẻ.

Không có token "info" màu xanh dương: thông tin trung tính dùng `text-2` + icon (bỏ blue/sky đang dùng, F6).

### 1.3 Độ tương phản đã tính

| Cặp | Sáng | Tối | Yêu cầu |
|---|---|---|---|
| text-1 / canvas | 15.97 | 14.86 | 4.5 |
| text-2 / canvas | 7.96 | 9.15 | 4.5 |
| text-3 / canvas | 4.97 | 5.90 | 4.5 |
| text-3 / surface-1 | 4.69 | 6.17 | 4.5 |
| accent-text / accent-subtle | 6.14 | 7.27 | 4.5 |
| on-accent / accent | 5.81 | 7.01 | 4.5 |
| control-border / canvas | 3.44 | 3.79 | 3.0 (thành phần UI) |
| warning / warning-subtle | 4.90 | 7.73 | 4.5 |
| danger / danger-subtle | 5.17 | 5.60 | 4.5 |

`border` và `border-strong` dưới 3:1 là **có chủ ý**: chúng chỉ trang trí, không phải ranh giới duy nhất để nhận ra một control. Control luôn dùng `control-border` hoặc có nền riêng.

### 1.4 Dark mode (N7)

- Bậc sáng **đảo thứ tự nhưng chọn lại giá trị**: sidebar tối hơn main, thẻ sáng hơn main (giống Claude/Linear), không đảo màu tự động.
- Màu nhấn sáng hơn (`#3db07c`) để giữ 3:1 trên nền tối. Chữ trên nút chính chuyển sang tối (`on-accent`).
- Bóng đổ gần như vô hình trên nền tối: phân tầng bằng `surface-2` + `border`.

---

## 2. Chữ (N7, F6)

### 2.1 Thang cỡ chữ (6 cỡ + 1 cỡ hiển thị)

| Token | Cỡ / dòng | Độ đậm | Dùng cho |
|---|---|---|---|
| `caption` | 12 / 16 | 400–500 | Meta, thời gian, chú thích chart, nhãn trục. **Cỡ nhỏ nhất được phép.** |
| `ui-sm` | 13 / 18 | 400–500 | Bảng, mục sidebar, nội dung pane dày, chip nguồn |
| `ui` | 14 / 20 | 400–500 | Nút, ô nhập, nhãn form, menu |
| `body` | 16 / 26 | 400 | **Chữ câu trả lời và báo cáo** |
| `title-sm` | 20 / 28 | 600 | Tiêu đề mục trong báo cáo, tiêu đề dialog |
| `title` | 24 / 32 | 600 | Tiêu đề trang |
| `display` | 32 / 40 | 600 | Chỉ dùng cho lời chào ở Home và S2 trống |

- Bỏ các cỡ 9 · 10 · 10.5 · 11 · 11.5 · 14.5 (hiện 223 đoạn chữ nhỏ hơn 12px, F6).
- 3 độ đậm: 400 · 500 · 600. Bỏ 700.
- **Số dùng chữ số đều nhau** (`font-variant-numeric: tabular-nums`) trong bảng, chart, KPI và mọi con số truy vết được: cột số thẳng hàng, dễ so.
- Họ chữ: DM Sans (giữ), IBM Plex Mono cho code và giá trị ô dữ liệu.
- Sidebar: mục điều hướng chính (Search, Documents, Reports, Settings) dùng `ui` 14; danh sách chat dùng `ui-sm` 13, vì danh sách dài và dày (H2).
- Tiêu đề trong câu trả lời dùng 16/600 (không phóng to), vì câu trả lời là văn bản đọc, không phải trang.

### 2.2 Độ dài dòng (N5)

Cột đọc tối đa **720px** ở `body` 16px, khoảng 75–85 ký tự Latin. Chart và bảng được rộng tới **880px**.

---

## 3. Không gian, kích thước, hình khối

### 3.1 Khoảng cách

Thang 4px: `4 · 8 · 12 · 16 · 24 · 32 · 48 · 64`. Không dùng giá trị khác (hiện có 166 class `-[Npx]`, F6).

| Quan hệ | Khoảng cách |
|---|---|
| Icon ↔ chữ trong nút | 8 |
| Giữa các control cùng nhóm | 8 |
| Giữa đoạn văn trong câu trả lời | 12 |
| Giữa các tin nhắn | 32 |
| Lề trong thẻ, popover | 16 |
| Lề trong pane, dialog | 24 |

### 3.2 Kích thước control (F2, F5)

| Loại | Cao | Chữ | Icon | Dùng ở |
|---|---|---|---|---|
| Compact | 28 | 13 | 16 | Toolbar trong pane, bảng |
| Default | 32 | 14 | 16 | Đa số nút, ô nhập, mục sidebar |
| Large | 36 | 14/500 | 20 | Nút chính (New chat, Start research, Send) |

- Vùng bấm tối thiểu 24×24 ở chỗ dày (bảng, toolbar), 32×32 ở các chỗ khác. Hiện có 177 vùng bấm nhỏ hơn 24px.
- Chip nguồn trong văn bản cao 22px (vừa dòng 26px), nhưng vùng bấm được nới ra ≥ 24px bằng padding ẩn.

### 3.3 Bo góc

`6` control, chip · `10` thẻ, popover, menu · `14` pane, dialog · `full` chỉ cho badge trạng thái và avatar. Ngoại lệ: công tắc (switch) bo bằng nửa chiều cao, theo quy ước quen thuộc (H4). (Hiện có 5 giá trị và dùng `full` cho mọi chip.)

### 3.4 Độ nổi

| Mức | Dùng cho | Cách làm |
|---|---|---|
| 0 | Thẻ, vùng | Chỉ `border` |
| 1 | Popover, menu, tooltip xem trước nguồn | `border` + `0 4px 16px rgb(0 0 0 / .08)` |
| 2 | Dialog, pane đè lên main (< 1280px) | `0 12px 40px rgb(0 0 0 / .14)` + lớp mờ `rgb(0 0 0 / .2)` |

### 3.5 Chuyển động

- `120ms` cho hover, press. `180ms` cho mở pane, popover, gập/mở bước.
- Easing `cubic-bezier(0.2, 0, 0, 1)` (ra nhanh, dừng êm).
- Chỉ animate `opacity` và `transform`.
- Khi `prefers-reduced-motion` bật thì bỏ hết chuyển động.
- Không có animation trang trí (shimmer chỉ dùng cho skeleton).

### 3.6 Icon

- Lucide, nét 1.5, cỡ 16 (trong control ≤ 32) hoặc 20 (control 36, tiêu đề vùng).
- Icon đứng một mình phải có tooltip và `aria-label`.
- Icon cố định cho loại nguồn: `FileText` = Document · `Table` = Data · `Globe` = Web · `Sigma` = Analysis.

---

## 4. Bố cục (N5, F3)

| Token | Giá trị |
|---|---|
| `sidebar` | 260 / thu gọn 56 |
| `header` | 48 (header của main và của pane) |
| `read` | 720 tối đa |
| `wide` | 880 tối đa (chart, bảng) |
| `composer` | 760 tối đa, cách đáy 16 |
| `pane` | tối thiểu 480 · mặc định 560 · tối đa 720 |
| `main-min` | 640 |

Hành vi theo độ rộng: xem `02_IA_FLOWS.md` §3. Độ rộng pane luôn = min(độ rộng mong muốn, màn hình − sidebar − `main-min`), để main không bao giờ dưới 640 (H8). Pane Report mặc định 720.

---

## 5. Giải phẫu thành phần

### 5.1 Tin nhắn

- **Người dùng:** bong bóng `surface-2` + `border`, căn phải, tối đa 80% cột đọc, chữ `body`. Không avatar.
- **Trả lời:**
  - Không có bong bóng; chữ `body` nằm thẳng trên `canvas`. Không avatar robot.
  - Dòng đầu là **StatusLine** (5.5).
  - Hàng hành động hiện khi hover hoặc focus: Copy (kèm nguồn) · Retry · 👍 👎 · ⋯.
  - Thời gian hiện ở tooltip, không chiếm một dòng riêng.

### 5.2 Con số truy vết được (tương tác đặc trưng, N1, F1)

- Mọi con số mà backend gắn được nguồn sẽ có **gạch chân chấm** màu `accent-text`, độ dày 1px, cách chân chữ 3px. Hover thì gạch chân thành nét liền và nền chuyển sang `accent-subtle`.
- **Hover (sau 250ms)** mở popover xem trước (độ nổi 1, rộng 360):
  - Dòng 1: icon loại nguồn + tên tài liệu dễ đọc + trang (`Annual report 2024 · p.4`).
  - Thân: đoạn gốc, khoảng 2–4 dòng, con số được tô `accent-subtle`.
  - Nếu là số tính bằng code: công thức một dòng (`(72.6 − 44.0) / 44.0 = +65.0%`, Asia-Pacific 2024 so với 2023 trong file mẫu) cùng các ô đầu vào, ghi rõ dòng nào trong file nào.
  - Chân: `Open source ↗` (phím Enter).
- **Bấm** thì mở context pane ở tab Source (luồng A, `02` §5).
- **Dạy tương tác lần đầu (H7):** trong vài phiên đầu, dưới composer có một dòng caption: "Numbers with a dotted underline link to their source. Hover to check, click to open." Ẩn sau khi người dùng đã mở nguồn 3 lần.
- Con số **không có nguồn** thì không gạch chân. Nếu câu chứa nó thuộc phần Analysis thì xem 5.4.
- *Phụ thuộc backend:* cần gắn nguồn ở cấp con số (span-level). Đây là thay đổi lớn nhất của bước 6, sẽ đề xuất riêng.

### 5.3 Chip nguồn (F2)

- Một kiểu duy nhất: nền `surface-sunken`, chữ `ui-sm` 13px, màu `text-2`, bo 6, cao 22, icon loại nguồn 14px.
- Nhãn là **tên ngắn dễ đọc + trang**: `Annual report · p.4`. Tên ngắn lấy từ tiêu đề tài liệu, nếu không có thì từ tên file đã bỏ đuôi, `_` và năm. Tối đa 24 ký tự.
- Nhiều nguồn cho một câu thì gộp thành `Annual report · p.4 +2`.
- Bỏ nút KG riêng cạnh mỗi chip. Graph mở từ trong pane.
- Chip đặt cuối câu, không để rơi xuống một dòng riêng: dùng `white-space: nowrap` cho từ cuối câu + chip.

### 5.4 Khối Analysis (N2, F4)

- Câu hoặc đoạn do model tự tính hay suy luận (backend đánh dấu, hoặc model dùng cú pháp quy ước) được hiển thị với **viền trái 2px `border-strong`**, lùi lề 12, và nhãn **`Analysis · not stated in your documents`** dạng caption (icon Sigma) ở đầu. Nhãn phải nói rõ vì sao khối này khác, không chỉ gọi tên nó (H6).
- Chữ vẫn là `text-1`: không làm mờ đi (vẫn cần đọc được), chỉ làm **khác hình thức**.
- Mục "Not in your documents" của báo cáo cũng dùng khối này, với nhãn `Not in your documents`.

### 5.5 StatusLine (N4)

- Một dòng `ui-sm` `text-2`: icon trạng thái + câu tóm tắt + thời gian.
  - Đang chạy: `⟳ Reading 6 of 9 sources · ~1 min`
  - Xong: `✓ Searched 3 documents · 4 steps · 12s ▸`
- Bấm ▸ để mở timeline chi tiết (giữ nội dung của `ThinkingTimeline`, nhưng gập sẵn).
- Khi đang chạy (và chưa có chữ trả lời), timeline mở sẵn: từng bước có thời gian, phần suy luận của model chảy ngay dưới bước đang chạy. Khi bắt đầu viết câu trả lời, timeline tự gập lại thành một dòng. Người dùng có thể tự mở hoặc gập; lựa chọn đó được giữ. Tắt được trong Settings ("Show reasoning while answering").
- Câu trạng thái viết bằng ngôn ngữ người dùng ("Reading sources"), không dùng tên tool ("hybrid_search").

### 5.6 Composer (N3, F5)

- Thẻ `surface-2`, bo 14, độ nổi 1. Ô nhập tự giãn từ 1 tới 8 dòng, chữ `body`.
- Hàng dưới, từ trái sang phải: `[+]` (đính kèm, tải tài liệu lên) · `[Mode: Thorough ▾]` · khoảng trống · `[Send]` (Large 36, `accent`; chuyển thành `[Stop]` khi đang chạy).
- Menu Mode có 3 mục, mỗi mục có một dòng giải thích bằng ngôn ngữ người dùng và thời gian ước tính:
  - **Quick:** "Fast answer from the most relevant passages · seconds"
  - **Thorough:** "Reads more, checks across documents · ~30s"
  - **Research:** "Plans sub-questions, writes a cited report · 2–5 min"
- Gợi ý phím (Enter / Shift+Enter) chỉ hiện ở placeholder lần đầu, không đặt thành dòng chữ 9px cố định.

### 5.7 Context pane

- Header 48: các tab `Source · Document · Graph · Report` (chỉ hiện tab có nội dung) · `‹ ›` để chuyển giữa các nguồn của câu trả lời đang xem · `×`.
- Tab Source: tên tài liệu + trang, đoạn nguồn được tô `accent-subtle` và tự cuộn tới giữa, nút `Open full document`.
- Tab Document: mục lục **thu gọn được** (mặc định ẩn khi pane < 640), nội dung ≥ 480px để bảng đọc được (F1).
- Nguồn dạng bảng hoặc CSV: chỉ hiện các dòng liên quan, tô ô dùng trong phép tính, có nút `Show all rows`.
- Cách đánh dấu ô (H5): bảng đầu vào của số tính bằng code thì **tô nền** các ô đã dùng (`accent-subtle`, chữ 600); trang tài liệu có một ô được trích thì **đóng khung** ô đó (viền 1.5px `accent`) trên dòng đã tô.

### 5.8 Trạng thái

Mỗi thành phần có đủ: trống · đang tải (skeleton cùng hình dạng) · đang chạy · xong · lỗi · không có quyền. Riêng câu trả lời có thêm "không tìm thấy". Quy tắc cho thông báo lỗi:

- Câu 1 nói **chuyện gì xảy ra** bằng ngôn ngữ thường.
- Câu 2 nói **phải làm gì**.
- Kèm một nút hành động.
- Không hiện mã lỗi ở bề mặt; mã lỗi nằm trong ⋯ → Details.

---

## 6. Chữ trên giao diện

- Nhãn viết hoa chữ đầu câu ("New chat", "Open source"), không viết hoa toàn bộ (bỏ "ADD DOCUMENTS", "CONTENTS"). Ngoại lệ: eyebrow loại chart ("COMPARISON"), vì đó là nhãn phân loại.
- Không có thuật ngữ nội bộ ở bề mặt chính: chunk, embedding, RRF, hybrid, docling, KG, entity types. Nếu cần thì đặt trong Settings → Advanced.
- Động từ trước danh từ: "Upload documents", không phải "Document upload".
- Số kèm đơn vị và số ít/số nhiều đúng ("1 page", "3 pages").
- Thuật ngữ thống nhất theo bảng trong `02_IA_FLOWS.md` §1.

---

## 7. Bàn phím và khả năng tiếp cận

| Phím | Hành động | Ghi chú |
|---|---|---|
| ⌘K / Ctrl+K | Tìm và nhảy tới (chat, tài liệu, report, lệnh) | |
| ⌘⇧O | Chat mới | Theo quy ước của Claude/ChatGPT |
| Esc | Đóng **lớp trên cùng trước**: popover → menu / dialog / ⌘K → pane | Sửa ở bước 5 (H3): dialog nằm trên pane nên phải đóng trước |
| ↑ trong ô nhập trống | Sửa câu hỏi vừa gửi | |
| [ ] | Nguồn trước / sau khi pane đang mở | |
| ⌘/ | Xem danh sách phím tắt | |

*Phím tắt là quy ước, chờ kiểm giả thuyết H4.*

- Focus ring 2px `accent`, cách viền 2px, luôn thấy khi điều hướng bằng bàn phím (`:focus-visible`).
- Thứ tự Tab: sidebar → main → composer → pane.
- Popover xem trước mở được bằng focus (Tab tới con số), không chỉ bằng hover.
- Mọi trạng thái được truyền tải bằng chữ hoặc icon, không chỉ bằng màu.
- Vùng stream có `aria-live="polite"` và chỉ đọc StatusLine, không đọc từng token.

---

## 8. Checklist duyệt thiết kế

Mỗi màn hình hoặc PR UI phải qua checklist này (dùng ở bước 5 và 7):

- [ ] Ở 1280, 1440 và 1920 đều chỉ có **một** vùng trọng tâm; main ≥ 640px
- [ ] Không có chữ < 12px; chữ đọc 16px; chỉ dùng cỡ trong thang
- [ ] Chỉ dùng token màu; màu xuất hiện đều có nghĩa
- [ ] Mọi con số có nguồn đều truy vết được bằng hover, và tới đúng chỗ bằng 1 lần bấm
- [ ] Phần không có nguồn khác hình thức với phần có nguồn
- [ ] Đủ các trạng thái ở 5.8, có ảnh chụp
- [ ] Không có thuật ngữ nội bộ ở bề mặt chính
- [ ] Vùng bấm ≥ 24 (dày) hoặc ≥ 32 (thường); focus thấy được; dùng được hoàn toàn bằng bàn phím
- [ ] Sáng và tối đều đạt độ tương phản ở 1.3
- [ ] Có ảnh chụp Playwright ở 1280 / 1440 / 1920 × sáng / tối
