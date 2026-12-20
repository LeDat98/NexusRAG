# 02 · Kiến trúc thông tin và luồng chính

> Bước 2. Dựa trên `01_PRODUCT_FOUNDATION.md` (N1–N7) và các phát hiện trong `00_AUDIT.md` (F1–F13).
> Tham khảo kiến trúc của Claude (Projects + Artifacts), ChatGPT (Projects + Canvas) và NotebookLM (Sources | Chat | Studio). Chỉ lấy những gì phục vụ persona.

## 1. Thuật ngữ (sửa F8)

Giao diện giữ tiếng Anh như hiện tại (quyết định D4). Mỗi khái niệm chỉ có **một** tên.

| Khái niệm | Tên trên UI | Bỏ không dùng nữa | Ghi chú |
|---|---|---|---|
| Không gian chứa tài liệu, hội thoại, thành viên | **Workspace** | Knowledge Base, Dashboard | "Knowledge base" là thuật ngữ kỹ thuật |
| Một luồng hỏi đáp | **Chat** | AI Assistant | |
| Tài liệu trong workspace | **Documents** | Data panel | |
| Đoạn/trang/dòng mà câu trả lời dựa vào | **Source** | chunk, citation | "chunk" không xuất hiện trên UI |
| Kết quả Research | **Report** | Deep Research output | |
| Câu không có nguồn, do model tự tính hoặc suy luận | **Analysis** (nhãn) | — | Phân biệt với Source (N2) |
| Chế độ trả lời | **Quick / Thorough / Research** | Think, Force Search, Hybrid, Files | Quick = không bật Think, AI tự quyết có tìm hay không; Thorough = Think + luôn tìm trong tài liệu; Research = Deep Research. Mặc định: Thorough (gần với mặc định hiện tại là Think bật) |

## 2. Mô hình đối tượng

```
Workspace ─┬─ Documents (n) ── Sources (đoạn, trang, dòng bảng)
           ├─ Chats (n)  ── Messages ── Source refs / Analysis / Charts
           │                         └─ Report (nếu là Research)
           ├─ Members (vai trò, quyền theo tài liệu)
           └─ Settings (model, chính sách dữ liệu, ngân sách)
```

**Quyết định D1 (cần duyệt): nhiều chat trong một workspace.**
- Hiện tại `chat_messages` chỉ gắn với `workspace_id`: mỗi workspace có một luồng duy nhất (F13).
- Sidebar, trang chủ và luồng "quay lại tuần sau" đều phụ thuộc vào việc có nhiều chat.
- Đây là thay đổi kiến trúc, cần thêm backend: bảng `chats`, cột `chat_id`, migration đưa luồng cũ thành chat đầu tiên.
- Đề xuất: làm **trong bước 6**, trước khi dựng sidebar.

## 3. Bố cục vùng (desktop)

```
┌──────────┬───────────────────────────────────┬──────────────────────┐
│ SIDEBAR  │ MAIN                               │ CONTEXT PANE         │
│ 260px    │ header 48px: tên chat · ⋯          │ 480–720px, kéo được  │
│ (56 khi  │                                    │ chỉ mở khi cần       │
│ thu gọn) │ cột đọc ≤ 720px, căn giữa          │ tabs: Source ·       │
│          │ chart/bảng tới 880px               │ Document · Graph ·   │
│          │                                    │ Report               │
│          │ composer (dính đáy, ≤ 760px)       │                      │
└──────────┴───────────────────────────────────┴──────────────────────┘
```

### Quy tắc vùng

| Vùng | Quy tắc | Nguyên tắc |
|---|---|---|
| Sidebar | Chỉ điều hướng, không chứa nội dung. Thu gọn còn 56px. | N5 |
| Main | Một trọng tâm. Không bao giờ hẹp hơn 640px. Không có top bar toàn trang: tên workspace nằm trong sidebar, tên chat ở header của main. | N5, F3 |
| Context pane | Đóng mặc định. Mở khi bấm Source, số liệu, chart, Report hoặc Graph. Đóng bằng Esc hoặc ×. Nhớ độ rộng đã kéo. | N1, N5 |
| Composer | Dính đáy main. Gồm ô nhập + [+] đính kèm + [Mode ▾] + gửi/dừng. Không có công tắc nào ở header. | N3, F5 |

### Hành vi theo độ rộng màn hình

| Độ rộng | Pane đóng | Pane mở |
|---|---|---|
| ≥ 1600 | sidebar 260 + main | sidebar 260 + main (≥ 700) + pane 560–720 |
| 1280–1599 | sidebar 260 + main | sidebar **tự thu còn 56** + main (≥ 664) + pane 560 |
| < 1280 | sidebar 56 + main | pane **đè lên** main, rộng 560, có lớp mờ phía sau |

*Kiểm tra ở 1440:* pane mở → 56 + 824 + 560. Cột đọc 720px vẫn nằm trọn trong main.

## 4. Danh sách màn hình

| # | Route | Màn hình | Thay cho (hiện tại) |
|---|---|---|---|
| S1 | `/` | **Home**: workspace của tôi + "tiếp tục" (chat và report gần đây) + việc đang chạy | KnowledgeBasesPage (F10) |
| S2 | `/w/:id` | **Chat mới**: trạng thái trống, gợi ý câu hỏi dựa trên tài liệu, tình trạng tài liệu | WorkspacePage, trạng thái chưa có tin nhắn |
| S3 | `/w/:id/c/:chatId` | **Chat**: hội thoại + context pane | WorkspacePage (ChatPanel + VisualPanel) |
| S4 | `/w/:id/documents` | **Documents**: bảng tài liệu (tên, loại, trạng thái, trang, cập nhật, quyền), tải lên, lọc | DataPanel (cột 240px thường trực, F7) |
| S5 | `/w/:id/settings` | **Settings**: tab General · Members · Data & privacy · Model (owner) | Modal toàn màn hình (F9) + popover system prompt (F5) |
| S6 | `/admin` | **Admin**: users, audit log | AdminPage (giữ, chỉ áp token) |

Context pane không phải route riêng. Trạng thái của nó nằm trên query string (`?src=doc:12:p4`) để copy link có thể mở lại đúng chỗ (phục vụ N6).

### Nội dung sidebar (từ trên xuống)

1. Workspace switcher (tên workspace + ▾). Đi tới Home bằng mục "All workspaces" trong menu này.
2. **New chat** (nút chính) · **Search** (⌘K)
3. Mục điều hướng: **Documents** (kèm số lượng; chấm cam nếu có tài liệu đang xử lý hoặc lỗi) · **Reports**
4. **Chats**: danh sách gần đây, nhóm theo Today / Previous 7 days / Older
5. Dưới cùng: Settings (của workspace) · menu người dùng (theme, Admin nếu là admin, sign out)

## 5. Luồng chính

Mục tiêu chung: **≤ 3 bước tới giá trị**. Bảng ghi số bước tối thiểu và trạng thái của từng vùng.

### Luồng A. Hỏi → kiểm chứng (J1, J2) · luồng quan trọng nhất

| Bước | Người dùng | Main | Pane |
|---|---|---|---|
| 1 | Gõ câu hỏi, Enter (không chọn gì) | Phản hồi < 400ms: dòng trạng thái "Searching 3 documents…" | đóng |
| 2 | Đọc câu trả lời đang stream | Chữ 16px, source chip gọn `Annual report · p.4`; phần Analysis có nhãn riêng | đóng |
| 3 | **Rê chuột lên một con số** hoặc chip | Popover xem trước: đoạn gốc (tô sáng con số), tên tài liệu, trang; với số tính bằng code thì hiện công thức và các dòng đầu vào | đóng |
| 4 | Bấm "Open source" (hoặc bấm thẳng chip) | Câu đang xét giữ được viền nhấn; vị trí cuộn không đổi | **mở tab Source**: đúng trang, đoạn được tô, nút ‹ › để đi tới nguồn trước/sau của câu trả lời |
| 5 | Esc | Trở lại chế độ đọc | đóng |

Kết quả: kiểm một con số = **1 thao tác (hover)** cho việc xem nhanh, **2 thao tác** cho việc xem đầy đủ. Hiện tại không làm được với số tính bằng code (F1).

**Nhánh "không tìm thấy" (J5):** câu trả lời hiển thị khối trạng thái *Not in your documents*. Khối này liệt kê những gì đã tìm (n tài liệu, từ khóa), gợi ý tài liệu có thể thiếu, và cho chọn [Search the web] nếu workspace cho phép web. Model không được viết câu trả lời "đoán" vào chỗ đó.

### Luồng B. Research → report → gửi đi (J3, J4)

| Bước | Người dùng | Main | Pane |
|---|---|---|---|
| 1 | Chọn Mode ▾ → Research, gõ câu hỏi | Kế hoạch: danh sách câu hỏi con có thể sửa; nút [Start] | đóng |
| 2 | Bấm Start, rồi đi làm việc khác (chat khác, Documents) | Dòng trạng thái: "Reading 6/9 sources · ~1 min"; chi tiết các bước gập | — |
| 3 | Nhận thông báo (toast và chấm trên chat trong sidebar) | Thẻ Report: tiêu đề, 3 phát hiện chính, số nguồn, [Open report] | — |
| 4 | Open report | Chat giữ thẻ tóm tắt | **mở tab Report**: báo cáo đầy đủ, mục lục, chart. Số và chart truy vết được như luồng A |
| 5 | Export ▾ (Markdown, DOCX sau) | Trước khi xuất: "2 statements have no source" kèm [Review] | Report |

### Luồng C. Lần đầu và quản lý tài liệu

| Bước | Người dùng | Màn hình |
|---|---|---|
| 1 | Tạo workspace (Home → New workspace: tên, mô tả) | Chuyển thẳng tới S2 ở trạng thái trống |
| 2 | Kéo file vào bất kỳ chỗ nào trong S2 (hoặc nút Upload) | S2 hiện tiến độ từng file ngay trong main: "Reading · Indexing · Ready" |
| 3 | Khi ≥ 1 tài liệu Ready, ô nhập được mở và hiện 3 câu hỏi gợi ý dựa trên tài liệu | S2 |

Quản lý định kỳ: sidebar → Documents (S4). Bảng có cột trạng thái bằng chữ + icon. Lỗi luôn kèm lý do và [Retry]. Quyền truy cập từng tài liệu mở ở pane bên phải của S4.

### Luồng D. Quay lại sau (chặng 7)

Home (S1) → "Continue" hiện 5 chat/report gần nhất trên mọi workspace → 1 bấm là vào đúng chỗ. Hoặc ⌘K → gõ vài chữ → tìm trong tên chat, tên tài liệu, tên report.

## 6. Mô hình trạng thái

Mỗi vùng phải thiết kế đủ các trạng thái dưới đây (bước 4–5). Ô "—" là không áp dụng.

| Trạng thái | Main (chat) | Context pane | Documents | Home |
|---|---|---|---|---|
| Trống | S2: chưa có tài liệu / có tài liệu, chưa có chat | — (đóng) | "Add your first documents" | "Create a workspace" |
| Đang tải | skeleton tin nhắn | skeleton trang | skeleton bảng | skeleton thẻ |
| Đang chạy | dòng trạng thái + stream | — | tiến độ từng file | việc đang chạy |
| Xong | tin nhắn + nguồn | trang + tô sáng | bảng | danh sách |
| Lỗi | khối lỗi + lý do + [Retry] | "Can't open this source" + lý do | lỗi theo từng file | — |
| Không có quyền | "You don't have access to 2 sources used here" | "Restricted document" | tài liệu bị khóa có icon và tên người cấp quyền | — |
| Không tìm thấy | khối *Not in your documents* (luồng A) | — | — | — |
| Hết ngân sách | khối "Monthly budget reached" + liên hệ owner | — | — | — |

## 7. Chuyển đổi từ thành phần hiện tại

| Hiện tại | Đi đâu |
|---|---|
| `TopBar` (breadcrumb, chip model, admin, sign out) | Bỏ. Model vào Settings; admin và sign out vào menu người dùng ở sidebar |
| `Sidebar` (Knowledge Bases + danh sách workspace) | Sidebar mới (mục 4) |
| `DataPanel` + `DocumentCard` + `UploadZone` | S4 Documents (dạng bảng); tải lên có ở S2 và S4 |
| `ChatPanel.tsx` (2.152 dòng) | Tách thành `ChatHeader`, `MessageList`, `Message`, `SourceChip`, `AnalysisBlock`, `StatusLine`, `Composer`, `ModeMenu` |
| Công tắc Research / Think / Search / Hybrid | `ModeMenu` trong composer (Quick / Thorough / Research; Hybrid/Files vào Settings → Model) |
| Popover system prompt | Settings → Model (chỉ owner) |
| `VisualPanel` (Content / Knowledge Graph) | `ContextPane` với tab Source · Document · Graph · Report |
| `DocumentViewer` (mục lục 200px + nội dung) | Tab Document: mục lục thu gọn được, nội dung ≥ 480px |
| `WorkspaceSettings` (modal) | S5 trang Settings có tab |

## 8. Quyết định cần duyệt

| # | Quyết định | Đề xuất |
|---|---|---|
| D1 | Nhiều chat trong một workspace (cần backend) | Làm, ở đầu bước 6 |
| D2 | Bỏ top bar toàn trang | Làm |
| D3 | Documents thành trang riêng, không còn là cột thường trực | Làm |
| D4 | Ngôn ngữ giao diện | Giữ tiếng Anh; chuẩn bị i18n cho tiếng Việt sau |
| D5 | Ba chế độ Quick / Thorough / Research thay cho 4 công tắc | Làm; Hybrid/Files thành cài đặt workspace |
