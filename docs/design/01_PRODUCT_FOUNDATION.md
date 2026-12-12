# 01 · Nền tảng sản phẩm và concept trải nghiệm

> Trạng thái: **đã duyệt 2026-12-11**. Giả thuyết H1–H4 vẫn đang chờ kết quả phỏng vấn. Mọi quyết định thiết kế ở các tài liệu sau (02–04) phải truy ngược được về tài liệu này.
> Những gì ghi *giả định* phải được kiểm qua phỏng vấn người dùng (mục A8) trước khi chốt hi-fi.

---

## PHẦN A. Định vị sản phẩm

### A1. Những gì **không còn** là khác biệt

| Khả năng | Claude / ChatGPT / Gemini / NotebookLM | Kết luận |
|---|---|---|
| Chat với file tải lên, Projects | Đều có | Mức tối thiểu (table stakes) |
| Trích dẫn tới đoạn nguồn | NotebookLM làm rất tốt, các tool khác cũng có | Mức tối thiểu |
| Deep Research nhiều bước | Đều có, chủ yếu trên web | Không phải khác biệt tự thân |
| Connector Drive/SharePoint, quản trị doanh nghiệp | Gói Enterprise có | Không khác biệt |
| Vẽ biểu đồ | ChatGPT, Claude vẽ được | Không khác biệt |

Nếu NexusRAG tự giới thiệu là "chat với tài liệu có trích dẫn", người dùng sẽ hỏi *"sao không dùng NotebookLM?"* và ta không có câu trả lời.
*(Bảng dựa trên hiểu biết hiện tại về các sản phẩm; kiểm lại khi làm competitive brief.)*

### A2. Họ dừng ở đâu, và vì sao (giới hạn do cấu trúc, không phải do chưa kịp làm)

1. **Bằng chứng dừng ở đoạn văn, không tới con số.** Phép tính chạy trong code interpreter tách rời trích dẫn; con số trên biểu đồ không truy ngược về bảng/trang gốc. Sản phẩm đại trà tối ưu cho *câu trả lời hay*, không cho *câu trả lời kiểm toán được*.
2. **Bằng chứng mất khi rời khỏi app.** Chép sang email/Word thì còn chữ, mất nguồn. Người nhận không tự kiểm được.
3. **Dữ liệu phải lên cloud của họ.** Nhiều ngành cấm hoặc hạn chế, kể cả gói Enterprise. Họ khó làm bản tự host vì mô hình kinh doanh là SaaS.
4. **Không đo được chất lượng trên kho tài liệu của chính tổ chức.**

Điểm (3) là **điều kiện cần** để bán được cho một số khách hàng, không phải lý do người dùng *thích* sản phẩm. Trải nghiệm khác biệt nằm ở **(1), (2), (4)**.

### A3. Phân khúc đầu tiên

| Tiêu chí | Phân tích tài chính / vận hành | Pháp chế / tuân thủ | Tư vấn | Học thuật |
|---|---|---|---|---|
| Sai số liệu thì hậu quả lớn cỡ nào | Rất cao | Rất cao | Trung bình–cao | Thấp |
| Bị hạn chế dùng AI cloud | Cao | Cao | Tùy khách | Không |
| Lượng số liệu (để truy vết số phát huy) | **Rất cao** | Thấp | Cao | Trung bình |
| Tần suất | Hằng ngày | Hằng tuần | Theo dự án | Theo đợt |
| **Kết luận** | **Đối tượng chính** | Thứ hai (truy vết điều khoản thay cho số) | Sau | Không chọn (NotebookLM đã phục vụ tốt) |

**Đối tượng chính:** chuyên viên phân tích ở doanh nghiệp có dữ liệu nhạy cảm, phải trả lời cấp trên bằng số liệu và chịu trách nhiệm với từng con số.

### A4. Persona và việc cần làm (giả định)

**Lan, chuyên viên FP&A, công ty sản xuất khoảng 2.000 người.**

| | |
|---|---|
| Môi trường | 2 màn hình; Excel, PDF và email mở song song; 6–8 tiếng/ngày trên PC |
| Kho tài liệu | Báo cáo tài chính, biên bản họp, file xuất từ ERP, email nhà cung cấp; 50–500 tài liệu mỗi dự án |
| Áp lực | Câu hỏi của CFO đến bất chợt, cần trả lời trong ngày; mỗi con số gửi đi là trách nhiệm cá nhân |
| Cách làm hiện tại | Ctrl+F trong từng PDF, chép số sang Excel, tự vẽ chart; hoặc dán tài liệu vào AI cloud (vi phạm chính sách) rồi vẫn phải tự kiểm lại |
| Nỗi sợ lớn nhất | Bị hỏi *"số này lấy ở đâu?"* mà không trả lời được ngay |

Việc cần làm (dạng "Khi… tôi muốn… để…"):

- **J1.** Khi sếp hỏi bất chợt về số liệu, tôi muốn có câu trả lời kèm nguồn trong vài phút, để trả lời ngay mà không sợ sai.
- **J2.** Khi AI đưa ra một con số, tôi muốn thấy nó đến từ đâu và được tính thế nào chỉ bằng một cú bấm, để dám chịu trách nhiệm.
- **J3.** Khi cần phân tích sâu trên nhiều tài liệu, tôi muốn giao việc rồi đi làm việc khác, để không mất nửa ngày ngồi chờ.
- **J4.** Khi gửi kết quả cho người khác, tôi muốn bằng chứng đi kèm, để người nhận tự kiểm được.
- **J5.** Khi tài liệu không có câu trả lời, tôi muốn được nói thẳng, để không vô tình dùng một con số bịa.

### A5. Luận điểm khác biệt: **"Câu trả lời bảo vệ được"**

Không phải câu trả lời *hay*, mà là câu trả lời **người dùng dám ký tên**. Nó được xây bằng một **chuỗi bằng chứng** 3 cấp:

| Cấp | Nội dung | Đối thủ | NexusRAG hiện tại |
|---|---|---|---|
| 1. Trích đoạn | Câu → đoạn và trang gốc | Có | Có |
| 2. **Truy vết con số** | Con số / điểm trên biểu đồ → phép tính → bảng/trang gốc | Có từng mảnh, không nối | Có nền móng (chạy code, chart có nguồn), **chưa nối trong UI** (xem audit F1) |
| 3. **Bằng chứng mang đi được** | Thành phẩm xuất ra giữ chuỗi; người nhận kiểm lại được | Không | Một phần (export Markdown có danh sách nguồn) |

Nền tảng cho phép: tự host, chọn model (kể cả local), phân quyền theo tài liệu, bộ eval đo trên kho thật.

**Tương tác đặc trưng: "Truy vết".** Rê chuột lên bất kỳ con số nào → thấy nguồn và phép tính. Hiện điểm khác biệt này bị chôn vùi: giao diện 3 cột trông như mọi app chat khác.

**Câu định vị**
> Dành cho chuyên viên phân tích ở các tổ chức có dữ liệu nhạy cảm, những người chịu trách nhiệm với từng con số gửi lên cấp trên. NexusRAG biến câu hỏi trên tài liệu nội bộ thành **câu trả lời bảo vệ được**: mỗi con số truy vết được tới phép tính và trang gốc, kể cả sau khi đã gửi đi. Với ChatGPT, Claude hay NotebookLM, bằng chứng dừng ở đoạn trích và dữ liệu phải lên cloud. NexusRAG chạy trong hạ tầng của bạn và giữ chuỗi bằng chứng tới tận thành phẩm.

### A6. Những gì không cạnh tranh

| Không làm | Lý do |
|---|---|
| Kiến thức chung, viết sáng tạo | Model của họ luôn đi trước; làm thì loãng luận điểm |
| Agent hành động (gửi mail, đặt lịch) | Tăng rủi ro, ngược với "bảo vệ được" |
| Mobile, voice | Persona làm việc trên PC |
| Tích hợp mọi ứng dụng | Connector chỉ phục vụ kho tài liệu |

### A7. Chỉ số định hướng

- **Chính:** thời gian tới câu trả lời bảo vệ được (từ lúc hỏi đến lúc đã kiểm và đem dùng).
- **Phụ:** % câu trả lời được mở nguồn trước khi xuất; % người dùng chỉ ra đúng câu không có căn cứ; số lần "không tìm thấy" chính xác.

### A8. Giả thuyết phải kiểm chứng

| # | Giả thuyết | Nếu sai thì |
|---|---|---|
| H1 | Người dùng thật sự kiểm trước khi gửi | Truy vết phải hiển thị sẵn (thụ động), không đợi bấm |
| H2 | Rào cản AI cloud là thật với phân khúc này | Tự host thành điểm phụ; định vị dựa hoàn toàn vào chuỗi bằng chứng |
| H3 | Người nhận báo cáo có mở nguồn | Hạ ưu tiên cấp 3 |
| H4 | Dân phân tích dùng phím tắt nhiều (như trong Excel) | Phím tắt chỉ ở mức quy ước cơ bản |

**Cách kiểm:** 5 buổi 45 phút (phỏng vấn + quan sát 5 nhiệm vụ trên bản hiện tại) (kịch bản: [`05_RESEARCH_PLAN.md`](05_RESEARCH_PLAN.md)). Làm trước hi-fi (bước 5).

---

## PHẦN B. Concept và nguyên tắc trải nghiệm

Mỗi nguyên tắc trả lời: **tình huống nào → người dùng cảm thấy gì → hiện trạng gây ra cảm giác đó thế nào (có bằng chứng từ audit) → luật → đo bằng gì.** Luật không truy được về tình huống thì bỏ hoặc hạ thành quy ước.

### B1. Hành trình cảm xúc (J1 + J2 + J4)

| Chặng | Lan nghĩ | Cảm xúc hiện tại | Nguyên nhân (audit) | Cảm xúc mục tiêu |
|---|---|---|---|---|
| 1. Mở app | "Tài liệu vào hết chưa? Bắt đầu từ đâu?" | Không chắc | 3 cột mở cùng lúc; 1/3 màn hình là pane trống (F3) | Sẵn sàng |
| 2. Hỏi | "Có cần bật Research? Think? Hybrid?" | Phân vân | 4 công tắc trên header, nhãn kỹ thuật (F5) | Cứ hỏi là được |
| 3. Chờ | "Còn chạy không? Bao lâu?" | Lo | Luồng bước chi tiết, không có ước lượng thời gian | Biết nó đang làm gì |
| 4. Đọc | "Có đúng không?" | Hoài nghi (hợp lý) | Cột chat 480px; chip trích dẫn chen giữa câu (F2) | Dễ đọc, thấy chỗ nào có nguồn |
| **5. Kiểm chứng** | "Số này lấy ở đâu?" | **Căng thẳng** | Mở cả file CSV không đánh dấu dòng nào (F1) | **Thấy ngay, yên tâm** |
| **6. Gửi đi** | "Lỡ sếp hỏi lại?" | **Sợ bẽ mặt** | Copy text mất nguồn | **Tự tin** |
| 7. Tuần sau | "Lần trước hỏi ở đâu?" | Bực | Mỗi workspace chỉ một luồng chat | Tìm lại trong 5 giây |

**Vì sao dồn sức vào chặng 5 và 6:** theo quy tắc đỉnh–kết (peak–end, Kahneman), người dùng nhớ trải nghiệm qua khoảnh khắc mạnh nhất và khoảnh khắc cuối. Với Lan, đó là lúc kiểm chứng và lúc gửi đi. Hai chặng này quyết định họ có quay lại hay không.

### B2. Concept: **"Yên để đọc, sắc để kiểm"**

Kiểm theo 3 tầng của *Emotional Design* (Don Norman):

| Tầng | Câu hỏi | Mục tiêu |
|---|---|---|
| Bản năng (vài trăm ms đầu) | Trông có đáng tin không? | Công cụ chuyên nghiệp, không phải đồ chơi. Gần Linear, gần một bản báo cáo tài chính in đẹp. Không gradient, không emoji, không mascot. |
| Hành vi | Làm việc có nhanh không? | Kiểm một con số trong 1 thao tác; hỏi mà không phải chọn gì trước |
| Suy ngẫm | Mình là ai khi dùng nó? | *"Mình là người làm việc cẩn thận."* Sản phẩm giúp người dùng trông giỏi trước sếp. **Tầng tạo khác biệt.** |

### B3. Bảy nguyên tắc

#### N1. Con số nào cũng truy vết được *(tương tác đặc trưng)*
- **Tình huống (J2):** câu trả lời có "Asia-Pacific grew fastest (+65.0%)", Lan sắp gửi cho CFO.
- **Cảm xúc:** hoài nghi cộng áp lực trách nhiệm. Nếu kiểm mất hơn 1 phút, Lan sẽ bỏ qua (rủi ro) hoặc tự làm lại bằng tay (công cụ vô dụng).
- **Hiện trạng (audit F1):** bấm chip dữ liệu thì mở toàn bộ file CSV 32 dòng, không đánh dấu dòng nào, không cho thấy phép tính. Tooltip là log code thô. Bấm chip trang thì nhảy đúng mục, nhưng bảng bị ép vào cột rộng khoảng 270px.
- **Luật:**
  - Mọi con số (trong chữ và trên biểu đồ) rê chuột → thấy giá trị gốc, nguồn, phép tính nếu có.
  - Bấm → pane mở đúng chỗ, đoạn/dòng liên quan được tô; với số tính bằng code, hiện các dòng đầu vào và công thức.
  - Vị trí đang đọc trong hội thoại không đổi.
- **Cơ sở:** chi phí chuyển ngữ cảnh; công cụ phải khiến việc kiểm **rẻ hơn** việc bỏ qua.
- **Đo:** thời gian kiểm 1 con số < 10 giây; % câu trả lời được mở nguồn trước khi xuất.

#### N2. Nói rõ mức chắc chắn, kể cả khi không biết
- **Tình huống (J5):** hỏi doanh thu tháng 11, kho chỉ có tới tháng 10.
- **Cảm xúc:** một lần phát hiện số bịa *sau khi gửi* làm mất niềm tin vĩnh viễn; ngược lại, AI rào đón mọi câu thì bị bỏ dùng. Mục tiêu là **hiệu chỉnh niềm tin**, không tối đa hóa nó.
- **Hiện trạng (audit F4):** câu do model tự tính ("That figure is my own calculation") chỉ được nói trong văn bản; về hình thức trông giống hệt câu có nguồn. Nội dung model đã tốt (có mục "Not covered by the sources"), nhưng UI không thể hiện được điều đó.
- **Luật:**
  - Ba loại nguồn phân biệt bằng nhãn và icon nhất quán: **Tài liệu / Web / Suy luận**.
  - "Không tìm thấy trong tài liệu" là một trạng thái có thiết kế riêng, kèm bước tiếp theo.
  - Phần không có nguồn không bao giờ trông giống phần có nguồn.
- **Đo:** ≥ 80% người dùng chỉ ra đúng câu không có căn cứ trong usability test.

#### N3. Mặc định đã đúng, không bắt chọn trước khi hỏi
- **Tình huống (J1):** câu hỏi bất chợt, muốn hỏi ngay.
- **Cảm xúc:** mỗi công tắc phải chọn trước là một câu hỏi ngầm *"bạn có rành công cụ không?"*. Định luật Hick: thời gian quyết định tăng theo số lựa chọn.
- **Hiện trạng (audit F5):** 4 công tắc (Research, Think, Search, Hybrid) cao 19px, chữ 10px, nhãn kỹ thuật, nằm cách xa ô nhập 780px theo chiều dọc.
- **Luật:**
  - Ô nhập không có lựa chọn bắt buộc.
  - Tùy chọn nâng cao gom vào một menu "Chế độ" sát ô nhập, nhớ lựa chọn lần trước.
  - Không có thuật ngữ kỹ thuật ở bề mặt chính.
  - *Tự chọn chế độ theo câu hỏi là tính năng, phải qua bộ lọc tính năng, để sau.*
- **Đo:** thời gian từ mở app tới gửi câu hỏi đầu tiên.

#### N4. Chờ đợi minh bạch nhưng không chiếm chỗ
- **Tình huống (J3):** Research mất 3–5 phút.
- **Cảm xúc:** im lặng thì nghĩ "treo"; bước hiện ra dồn dập thì ồn. *Labor Illusion* (Buell & Norton, 2011): cho thấy hệ thống đang làm việc giúp người dùng chịu chờ lâu hơn và đánh giá kết quả cao hơn, với điều kiện tiến độ có nghĩa với họ.
- **Luật:**
  - Chỉ một dòng trạng thái, ví dụ "Đang đọc 6/9 tài liệu · khoảng 1 phút nữa"; chi tiết các bước gập sẵn.
  - Người dùng được rời đi làm việc khác và được báo khi xong.
  - Mọi thao tác có phản hồi trong 400ms (ngưỡng Doherty).
  - Báo cáo mở đầu bằng tóm tắt mạnh (khoảnh khắc "kết").
- **Đo:** tỷ lệ hủy giữa chừng; người dùng trả lời đúng "nó đang làm gì?".

#### N5. Một vùng trọng tâm, bằng chứng nằm ngay cạnh
- **Tình huống:** làm việc 6–8 tiếng, chủ yếu đọc và đối chiếu.
- **Cảm xúc:** 3 cột luôn mở khiến mắt không biết nhìn đâu; cột chat hẹp làm câu bị bẻ dòng.
- **Hiện trạng (audit F3):** ở 1440px, cột chat chỉ 480px; pane phải 480px trống ("Select a document to view") ở trạng thái mặc định; ở 1920px, vùng trống này rộng 670px.
- **Luật:**
  - **Đọc:** 1 cột nội dung, chữ rộng tối đa 720–760px.
  - **Kiểm chứng:** 2 cột (hội thoại + pane nguồn).
  - Không bao giờ hiện 3 vùng nội dung cùng lúc; sidebar chỉ để điều hướng.
- **Cơ sở:** dòng chữ khoảng 60–80 ký tự là độ dài dễ đọc nhất khi đọc lâu; đặt cạnh nhau để đối chiếu tốt hơn chuyển tab (đỡ phải nhớ).

#### N6. Thành phẩm mang theo bằng chứng
- **Tình huống (J4):** gửi báo cáo cho CFO.
- **Cảm xúc:** sợ bị hỏi lại, muốn trông chuyên nghiệp (tầng suy ngẫm).
- **Luật:**
  - Mọi thứ đưa ra ngoài (copy, xuất, tải chart) mặc định kèm chú thích nguồn (tên tài liệu, trang).
  - Chart xuất ra có dòng "Nguồn:".
  - Trước khi xuất, chỉ ra những câu chưa có nguồn.
- **Hệ quả kiến trúc:** cần một chỗ cố định cho thành phẩm (tab Báo cáo trong pane, xem 02).

#### N7. Yên tĩnh cho phiên làm việc dài
- **Tình huống:** 6–8 tiếng/ngày, chuyển qua lại với Excel và PDF.
- **Cảm xúc:** mỏi mắt, thấy rối.
- **Hiện trạng (audit F6):** chỉ riêng màn workspace có 10 cỡ chữ khác nhau; 223 đoạn chữ nhỏ hơn 12px; 19 màu chữ; 21 màu nền; 177 vùng bấm nhỏ hơn 24px.
- **Luật:**
  - Màu chỉ dùng để mang nghĩa (loại nguồn, trạng thái, dữ liệu chart).
  - Không có chữ nhỏ hơn 12px; chữ câu trả lời 16px.
  - Dark mode được thiết kế riêng.
  - **Ngoại lệ:** bảng và pane được phép dày (13px, hàng 32px); chỉ cột đọc cần thoáng.

**Đã hạ cấp so với bản đầu:**
- "Bàn phím là hạng nhất" chỉ còn là quy ước, chờ H4.
- "Tiết lộ dần" gộp vào N3.
- "Trạng thái rõ ràng" gộp vào N2 và N4.

### B4. Mâu thuẫn trong thiết kế và cách chọn

| Mâu thuẫn | Lựa chọn | Theo |
|---|---|---|
| Minh bạch ↔ Yên tĩnh | Tóm tắt 1 dòng, chi tiết gập lại | N4 |
| Mật độ ↔ Dễ đọc | Cột đọc thoáng, bảng và pane dày | N7 |
| Tự động ↔ Kiểm soát | Mặc định hợp lý, luôn nói ra đang dùng chế độ nào và cho đổi | N3 |
| Tin ↔ Nghi | Hiệu chỉnh mức tin, không tối đa hóa | N2 |
| Nhanh ↔ Đúng | Xung đột thì chọn đúng | A5 |
