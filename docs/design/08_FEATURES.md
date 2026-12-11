# Bước 8 · Nhóm tính năng mới: gợi ý, thư viện câu hỏi, skill, MCP, marketplace

Người dùng yêu cầu ngày 2026-12-11. Làm **từng tính năng một**. Tính năng nào cũng phải có tiêu chí đo trước khi làm, và có số đo thật trước khi coi là xong. Mọi tính năng vẫn phải qua bộ lọc 01 §A: không đặt nút nào chưa có backend thật đứng sau.

## 1. Hiện trạng (kiểm tra code ngày 2026-12-11)

| Tính năng | Hiện có | Ghi chú |
|---|---|---|
| Gợi ý câu hỏi tiếp theo sau mỗi câu trả lời | Không → **có (F1)** | Xem §4 |
| Gợi ý trong ô nhập, nhấn Tab để nhận | Không → **có (F1)** | Xem §4 |
| Gợi ý câu hỏi cho chat mới, dựa trên tài liệu | Không → **có (F1, giao diện v2)** | Giao diện cũ chỉ có 4 câu viết cứng (`ChatPanel.tsx`). Thiết kế 02 S2 đã dự kiến "3 câu hỏi gợi ý dựa trên tài liệu" |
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
2. **Cổng kiểm tra.** Không dùng thêm LLM, chạy tất định. Mỗi ứng viên phải qua đủ 6 điều kiện:
   - **Căn cứ tồn tại:** id đoạn có thật, và người hỏi được phép đọc tài liệu chứa đoạn đó (ACL).
   - **Không bịa thực thể:** mọi con số và năm phải có trong đoạn căn cứ, tên tài liệu, đề mục hoặc cuộc hội thoại. Tên riêng, mã, từ viết tắt được phép lấy thêm từ các đoạn khác đã đưa cho model.
   - **Bám căn cứ:** ít nhất 30% từ nội dung của câu nằm trong đoạn căn cứ.
   - **Tìm thấy được:** chạy bước truy xuất đầu của hệ thống (vector + BM25, gộp RRF) với câu gợi ý. Đoạn căn cứ, hoặc một đoạn chứa đủ các thực thể trên, phải nằm trong top 10. Không dùng bộ truy xuất đầy đủ, vì khi mọi đoạn dưới ngưỡng nó vẫn trả về 3 đoạn đầu, nên không kiểm tra được gì.
   - **Liên quan:** cross-encoder chấm câu gợi ý với bằng chứng tìm được, điểm phải ≥ `NEXUSRAG_MIN_RELEVANCE_SCORE` (0.15).
   - **Mới và đúng dạng:** không trùng câu đã hỏi hay gợi ý khác (độ trùng từ ≥ 0.6 thì loại); 3–30 từ, ≤ 180 ký tự, không nhắc "đoạn", "nguồn" hay id; tối đa 2 câu trên một đoạn căn cứ để gợi ý không dồn vào một chỗ.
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
| Cổng chặn câu bịa | ≥ 95% | Chèn các ứng viên bịa (năm, tên, chỉ số không có trong tài liệu) vào cổng (`test_gate_blocks_fabricated_questions`) |
| Cổng không chặn nhầm | ≥ 70% | Tỉ lệ ứng viên tốt của model qua được cổng, để vẫn còn gợi ý hiển thị |
| Độ trễ | p50 ≤ 4 s sau khi câu trả lời xong | Đo trên server |
| Chi phí | ≤ 1 lần gọi model mỗi câu trả lời | Usage log |

### Kết quả đo (2026-12-11, workspace Helios, 3 tài liệu, model chat Sonnet 5.5)

Cách đo: xóa gợi ý đã lưu của 6 câu trả lời và bộ câu khởi đầu, sinh lại qua API. Sau đó hỏi thật **mọi** câu đã hiển thị và **mọi** câu bị cổng loại, ở chế độ Quick, trong chat mới. Đạt khi không có tín hiệu "không tìm thấy" và có ≥ 1 nguồn được trích dẫn. Script: `f1_measure.py` (scratchpad); tất cả câu trả lời đã được đọc lại bằng tay.

| Chỉ số | Ngưỡng | Kết quả | Đạt? |
|---|---|---|---|
| Tỉ lệ trả lời được | ≥ 90% | **19/19 = 100%** (16 câu tiếp theo + 3 câu khởi đầu, không trùng). Lần đo đầu: 17/20 = 85%, xem phần "Lỗi tìm thấy" | Đạt |
| Cổng chặn câu bịa | ≥ 95% | **19/20 = 95%** (18 `ungrounded_terms`, 1 `off_basis`). Câu lọt: "How did the 2025 guidance treat Asia-Pacific?", không bịa số liệu, chỉ hỏi chung | Đạt, sát ngưỡng |
| Cổng không chặn nhầm | ≥ 70% | 27 ứng viên được xét, cả 27 đều trả lời được. **22 qua = 81%**. 5 câu bị loại: 3 vì quy tắc "tối đa 2 câu một căn cứ" (chủ ý, để đa dạng), 1 `not_retrievable`, 1 `ungrounded_terms`. Không tính quy tắc đa dạng: 22/24 = 92% | Đạt |
| Độ trễ | p50 ≤ 4 s | 12 lần sinh (2 lượt đo): **p50 6.0 s**, nhanh nhất 4.4 s, chậm nhất 22 s (ngay sau khi khởi động lại server, model embedding và reranker còn đang nạp). Gọi model ~1.9 s; phần kiểm tra trên CPU 2.3–20 s | **Chưa đạt** |
| Chi phí | ≤ 1 lần gọi model mỗi câu trả lời | 1 lần gọi; trung bình **$0.0088** một lần (29 lần, tổng $0.256) | Đạt |
| Câu khởi đầu | | Lần đầu 7.5–8.0 s, lần sau đọc cache 11 ms | |

**Về độ trễ.** Gợi ý chỉ được yêu cầu khi câu trả lời đã xong, và một câu trả lời ở chế độ Quick mất khoảng 25 s. Người dùng đang đọc câu trả lời trong lúc gợi ý được sinh, giao diện hiện dòng "Finding follow-up questions…" thay vì khung trống. Phần chậm là bước kiểm tra chạy tuần tự trên CPU (embedding truy vấn, BM25, cross-encoder cho từng ứng viên). Cổng đã dừng ngay khi đủ 3 câu. Hướng cải thiện khi cần: kiểm tra các ứng viên song song trên session riêng, hoặc dùng reranker trên GPU.

**Lỗi tìm thấy nhờ đo.** Ở lần đo đầu, 3 câu gợi ý có câu trả lời nằm ngay trong tài liệu nhưng agent trả lời "không tìm thấy" (USD 38 triệu cho dây chuyền Gdansk; 41% / 14% NordFreight; thuế quan Mỹ). Nguyên nhân: model gọi `grep` với `context: 3` mà không có `output_mode`, giống `rg -C3`, nhưng công cụ chỉ trả về tên file, nên model gọi lại y hệt đến hết 6 bước. Đây là lỗi của agent, ảnh hưởng mọi câu hỏi chứ không riêng gợi ý. Đã sửa (fd45872): tham số context ngầm chọn chế độ nội dung, và kết quả chỉ có tên file thì nói rõ cách xem dòng khớp. Hỏi lại 3 câu đó, mỗi câu 3 lần: 9/9 trả lời đúng, phần lớn chỉ cần 1 lần gọi công cụ thay vì 6.

**Giao diện** (ảnh trong `build/`):

| | |
|---|---|
| ![Câu khởi đầu](build/13_starters.png) | ![Tab completion](build/14_tab_completion.png) |
| ![Câu tiếp theo](build/15_followups.png) | ![Câu tiếp theo, tối](build/16_followups_dark.png) |

- Câu khởi đầu nằm dưới ô nhập của chat mới; mỗi dòng ghi tài liệu làm căn cứ.
- Câu tiếp theo chỉ hiện dưới câu trả lời mới nhất, sau khi trả lời xong. Bấm vào thì gửi ngay với chế độ đang chọn.
- Ô nhập: ô trống hiện câu gợi ý đầu tiên mờ kèm phím `Tab`. Khi đang gõ, hiện phần còn lại của câu khớp phần đầu, không phân biệt hoa thường. Tab nhận gợi ý, Esc ẩn đi cho đến khi gõ tiếp. Khi không có gợi ý, Tab chuyển focus như bình thường. Trình đọc màn hình đọc câu gợi ý qua `aria-describedby`.
- Đã kiểm bằng Playwright (sáng và tối, 1440 px): Tab, Esc, focus, không có lỗi console. Test: `complete.test.ts` (3 test), `test_suggestions.py` (16 test).
