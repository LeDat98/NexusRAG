# Bước 8 · Nhóm tính năng mới: gợi ý, thư viện câu hỏi, skill, MCP, marketplace

Người dùng yêu cầu ngày 2026-12-11. Làm **từng tính năng một**. Tính năng nào cũng phải có tiêu chí đo trước khi làm, và có số đo thật trước khi coi là xong. Mọi tính năng vẫn phải qua bộ lọc 01 §A: không đặt nút nào chưa có backend thật đứng sau.

## 1. Hiện trạng (kiểm tra code ngày 2026-12-11)

| Tính năng | Hiện có | Ghi chú |
|---|---|---|
| Gợi ý câu hỏi tiếp theo sau mỗi câu trả lời | Không | |
| Gợi ý trong ô nhập, nhấn Tab để nhận | Không | |
| Gợi ý câu hỏi cho chat mới, dựa trên tài liệu | Không | Giao diện cũ chỉ có 4 câu viết cứng (`ChatPanel.tsx`). Thiết kế 02 S2 đã dự kiến "3 câu hỏi gợi ý dựa trên tài liệu" |
| Bookmark prompt | Không | |
| Top 10 câu hỏi hay dùng, gom theo ngữ nghĩa | Không | |
| Skill (tạo tay và AI tự tạo) | Không | |
| Kết nối tới MCP server bên ngoài | Không | Hiện chỉ có chiều ngược lại: `mcp-server/` cho Claude Desktop hay Cursor gọi vào NexusRAG |
| Marketplace | Không | |

## 2. Thứ tự và lý do

| # | Tính năng | Vì sao đứng ở vị trí này |
|---|---|---|
| F1 | **Gợi ý có căn cứ**: câu hỏi tiếp theo sau mỗi câu trả lời, câu hỏi khởi đầu cho chat mới, nhấn Tab trong ô nhập | Dùng ngay ở mọi lượt hỏi. Đi đúng luận điểm "câu trả lời bảo vệ được" (01 A5): gợi ý cũng phải có nguồn. Là nền cho Tab completion |
| F2 | **Thư viện câu hỏi**: bookmark, và top 10 câu hỏi hay dùng gom theo ngữ nghĩa | Bổ sung nguồn cho Tab completion và ⌘K. Cần ít hạ tầng mới |
| F3 | **Skill**: tạo tay, AI soạn nháp từ một chat, nhập và xuất theo chuẩn `SKILL.md` | Thay đổi cách agent làm việc nên cần thiết kế quyền và kiểm thử kỹ |
| F4 | **MCP client**: agent dùng tool của MCP server bên ngoài | Rủi ro bảo mật cao nhất (prompt injection, rò dữ liệu ra ngoài), nên làm sau khi skill đã ổn |
| F5 | **Marketplace**: danh mục skill và MCP connector để cài vào workspace | Phụ thuộc F3 và F4 |

## 3. Nghiên cứu, tóm tắt

- **Gợi ý phải trả lời được.** Một nghiên cứu năm 2026 về gợi ý câu hỏi trong agentic RAG nêu hai yêu cầu: giữ ý định của người dùng, và hệ thống RAG phải trả lời được câu gợi ý. Cách làm theo chỉ dẫn tốt hơn cách dùng ví dụ (few-shot) và cách chỉ dựa vào truy xuất ([arXiv 2601.08105](https://arxiv.org/pdf/2601.08105)). Hướng chung của các nghiên cứu kiểm chứng: sinh ứng viên, kiểm từng ứng viên bằng truy xuất, rồi mới hiển thị ([arXiv 2512.06476](https://arxiv.org/pdf/2512.06476), [arXiv 2507.20136](https://arxiv.org/pdf/2507.20136)).
- **Ba loại gợi ý** theo NN/g: gợi ý theo tình huống dùng (chat trống), gợi ý tự hoàn thành (khi đang gõ), và câu hỏi tiếp theo (đặt dưới câu trả lời, gắn với nội dung vừa trả lời) ([NN/g](https://www.nngroup.com/articles/prompt-suggestions/)). Shape of AI khuyên tránh câu chung chung và nên cho thấy gợi ý nối với phần nào của câu trả lời ([Shape of AI](https://www.shapeof.ai/patterns/follow-up)). Glean chỉ hỏi lại khi yêu cầu mơ hồ, và luôn cho phép bỏ qua ([Glean](https://docs.glean.com/user-guide/assistant/glean-chat/clarifying-questions)).
- **Skill** theo chuẩn mở Agent Skills: một thư mục có `SKILL.md`, gồm `name`, `description` và phần hướng dẫn. Skill được nạp theo ba mức: agent chỉ thấy tên và mô tả, nạp toàn văn khi việc đang làm khớp, rồi mới mở file đi kèm khi cần ([agentskills.io](https://agentskills.io/), [repo](https://github.com/agentskills/agentskills)). NexusRAG sẽ theo chuẩn này để nhập và xuất được.

## 4. F1 · Gợi ý có căn cứ

### Thiết kế

1. **Sinh ứng viên.** Một lần gọi model, không bật thinking. Đầu vào là câu hỏi, câu trả lời và các đoạn nguồn mà câu trả lời đã truy xuất (chưa trích dẫn cũng được, vì đó là phần người dùng chưa đọc). Model trả về tối đa 5 câu, mỗi câu kèm **id của đúng một đoạn làm căn cứ**.
2. **Cổng kiểm tra.** Không dùng thêm LLM, chạy tất định. Mỗi ứng viên phải qua đủ 5 điều kiện:
   - **Căn cứ tồn tại:** id đoạn có thật, và người hỏi được phép đọc tài liệu chứa đoạn đó (ACL).
   - **Không bịa thực thể:** mọi con số, năm, tên riêng, từ viết tắt trong câu gợi ý phải xuất hiện trong đoạn căn cứ, trong tên tài liệu, hoặc trong cuộc hội thoại.
   - **Tìm thấy được:** chạy chính bộ truy xuất hybrid của hệ thống với câu gợi ý. Đoạn căn cứ, hoặc một đoạn chứa đủ các thực thể trên, phải nằm trong top 8. Như vậy khi người dùng bấm, agent sẽ tìm ra bằng chứng.
   - **Mới:** không trùng câu đã hỏi trong chat, không trùng các gợi ý khác (độ trùng từ ≥ 0.6 thì loại).
   - **Đúng dạng:** 3–20 từ, là câu hỏi, cùng ngôn ngữ với người dùng, không nhắc tới "đoạn", "nguồn" hay id trích dẫn.
3. **Giữ tối đa 3 câu.** Lưu vào tin nhắn (`chat_messages.suggestions`), để tải lại trang không phải sinh lại. Nếu không câu nào qua cổng thì không hiện gì. Không bao giờ thay bằng câu chung chung.
4. **Câu hỏi khởi đầu** (chat trống): lấy mẫu đoạn từ các tài liệu đã sẵn sàng mà người dùng được xem, rồi chạy cùng quy trình. Kết quả lưu theo workspace và theo "dấu vân tay" của tập tài liệu. Thêm hay xóa tài liệu thì sinh lại.
5. **Tab trong ô nhập:** gợi ý chỉ lấy từ kho câu đã qua cổng (câu tiếp theo của câu trả lời mới nhất, câu khởi đầu; sau F2 có thêm bookmark và câu hay dùng). Không gọi LLM theo từng phím gõ, nên không thể bịa và không tốn tiền.
   - Ô trống: hiện chữ mờ là câu gợi ý đầu tiên.
   - Đang gõ: hiện phần còn lại của câu khớp với phần đầu đã gõ.
   - Tab nhận gợi ý, Esc bỏ qua.
6. **Chi phí và độ trễ:** gợi ý được gọi sau khi câu trả lời xong, không làm chậm câu trả lời. Chi phí tính vào budget của workspace (`kind=suggestions`). Có thể tắt bằng `NEXUSRAG_SUGGESTIONS=off`.

### Tiêu chí nghiệm thu

| Chỉ số | Ngưỡng | Cách đo |
|---|---|---|
| Tỉ lệ trả lời được | ≥ 90% | Hỏi thật từng câu gợi ý đã hiển thị. Đạt khi câu trả lời không rơi vào "không tìm thấy" và có ≥ 1 nguồn được trích dẫn |
| Cổng chặn câu bịa | ≥ 95% | Chèn các ứng viên bịa (năm, tên, chỉ số không có trong tài liệu) vào cổng |
| Cổng không chặn nhầm | ≥ 70% | Tỉ lệ ứng viên tốt của model qua được cổng, để vẫn còn gợi ý hiển thị |
| Độ trễ | p50 ≤ 4 s sau khi câu trả lời xong | Đo trên server |
| Chi phí | ≤ 1 lần gọi model mỗi câu trả lời | Usage log |
