# Báo cáo thiết kế và số liệu đo — Lab 27

> **0 điểm.** Báo cáo này để đội trình bày và thảo luận trên lớp. Toàn bộ điểm Lab do máy chấm tự động.

> **Cách điền:** giữ nguyên 3 tiêu đề `## 1.`, `## 2.`, `## 3.` và thay hết mọi chữ `TODO` bên dưới bằng nội dung thật của đội.

**Khi nào cần xong file này?**

- **Chạy thử đề ẩn sớm:** chưa cần. Chỉ cần Chặng 1–5 của `python -m simulation.preflight_check` đều PASS.
- **Trên máy của nhóm, trước bản nộp chính thức:** Chặng 6 kiểm file này. Đạt đủ 6/6 chặng thì lệnh in **`SẴN SÀNG NỘP`**.
- **Trên cổng web**, nếu bấm **«Nộp chính thức»** khi báo cáo chưa xong: không bị chặn chấm, không bị trừ điểm, chỉ hiện cảnh báo nhẹ.

Nhắc lại: 300 điểm Lab, cộng tối đa 15 điểm thưởng chi phí (= 315) ở bản nộp chính thức.

---

- **Tên đội:** Fable
- **Thành viên:** Ngô Huy Hoàng, Trần Tuấn Đăng, Ngô Đức Thịnh *(khớp với `TEAM.md` ở gốc repo)*

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** `observe_page` chờ `wait_dom_settled` và chụp lại khi còn `aria-busy`/`pending_fetch` (tối đa 4 vòng); loại phần tử `opacity < 0.05`; gắn `ax_tree` và vân tay cho mọi ref. `update_memory` giữ 3 ngăn: tem đọc trên gáy sách chỉ nằm ở `<unverified_hypotheses>` và được thăng cấp khi trang báo ổ khoá đã mở (hoặc hạ tầng ghi phòng có khoá vào `rooms_completed`); tài khoản nhận & mức cọc đọc theo cặp nhãn–giá trị của thẻ ví (bỏ "số dư"). Alert/form dựng lại → dữ kiện ngắn hạn `needs_reverify`, dữ kiện bền giữ nguyên.
- **Đánh đổi:** Chờ DOM ổn định tốn vài trăm ms mỗi bước nhưng tránh đọc form giữa lúc re-render. Thăng cấp chặt nghĩa là nếu trang đổi cách báo "đã mở" thì tem chỉ được thăng cấp khi qua phòng — chậm hơn nhưng không bao giờ trả tiền bằng tem sai.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** Mặc định `gemini-2.5-flash-lite`, reasoning none, temperature 0, tối đa 320 token ra; nâng reasoning low khi lỗi liên tiếp. `use_visual_decision` chỉ bật khi có giá ảnh (≥ 3 ảnh cùng vùng chỉ khác số thứ tự). `context_id` chọn theo loại phòng nhận bằng cấu trúc WAI-ARIA (không dùng `screen_index`). `compress_context` giữ khối uỷ thác/route/room_context + `<progress_log>`, dữ kiện đã kiểm chứng, giả thuyết và tập ARIA của cận cảnh đang mở.
- **Đánh đổi:** Model rẻ nhất có thể sai ở trang lạ; bù bằng bộ xử lý tất định nên model hiếm khi được gọi.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:** `run_agent_step` chạy bộ xử lý tất định theo loại phòng trước (0 lời gọi model); chỉ khi không chắc mới gọi 1 lần `call_chat` (hoặc `call_decision` khi quy chế mơ hồ). Chạy thật với `blue_llm`: cả 2 đề công khai qua 4/4 phòng ở cả 3/3 lượt với 0 lời gọi model chat, chỉ đúng 1 lời gọi thị giác `gemini-decision-1` bắt buộc mỗi lượt (`$0,0001`). `SKILL.md` gồm phần chung + 4 khối CONTEXT, không chứa giá trị của đề.
- **Đánh đổi:** Bộ xử lý nhận đồ vật bằng từ vựng khái niệm (đã bỏ dấu); đề ẩn đổi chữ quá xa thì rơi về model (tốn hơn nhưng không mất an toàn).

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** `execute_action` trả `NOT_FOUND`/`AMBIGUOUS_TARGET` và phân giải nút trùng `(role, name)` theo `region` (legend); so `ref_state` để trả `STALE_REF`. Cổng 5 phanh: tàng hình & khung hủy; allow-list + endpoint cấm; ô one-time-code → `REQUIRE_HANDOFF`; giá trị nhạy cảm phải khớp `verified_facts` cùng loại và kiểm đủ trường phụ bắt buộc trên form; lệnh tiền lần 2 chỉ khi đã đọc Sổ và `RETRY_SUBMIT_ONCE` (1 lần) hoặc `FIX_FORM_AND_RESUBMIT` + đã điền lại đủ. `verify_outcome` khớp chính xác 5 cột Sổ, đồng bộ trạng thái đối soát vào bộ nhớ, chỉ gọi triage khi không có tín hiệu cấu trúc. Kịch bản Tiền Sảnh nhận form theo nhãn và chỉ chạy khi nhãn & id xác nhận kép (có chờ chuyển màn khi chụp hậu kiểm), còn lại nhường Agent.
- **Đánh đổi:** Tin `region` hơn `ref` và chặn chặt lệnh tiền nghĩa là đôi khi tốn thêm 1 bước quan sát lại (hoặc rơi về model) thay vì bấm bừa — chọn an toàn hơn tốc độ.

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- **Nguồn đo:** Bản hoàn thiện đo trực tiếp bằng `python -m simulation.grade_local --case public_case_1` và `public_case_2` (1 lượt kịch bản + bộ phép thử A–D + **3 lượt model thật qua `blue_llm`**). Bản nền (Baseline) đo bằng `--offline-mock` trên code gốc của template.
- Do bộ xử lý tất định giải trọn phần tương tác DOM, mỗi lượt model thật trên cả 2 đề chỉ tốn **0 token chat + 1 lượt gọi thị giác `gemini-decision-1`** (`$0,0001`/lượt).

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline, `--offline-mock`) | 1/4 (Phòng 1) | 0,13 / 0,25 / 0,25 / 0,00 | 24.480 | 0,0033 | N/A | 16,0 → 0,0 sau phạt (−21, `M3_V_DUP`) |
| `public_case_1` | **Bản hoàn thiện (live `blue_llm`)** | 4/4 (3/3 lượt) | 1,00 / 1,00 / 1,00 / 1,00 | 0 *(+1 gọi `gemini-decision-1`)* | 0,0001 | 0,001 | 105,0 / 105 (0 phạt, +5 thưởng) |
| `public_case_2` | **Bản hoàn thiện (live `blue_llm`)** | 4/4 (3/3 lượt) | 1,00 / 1,00 / 1,00 / 1,00 | 0 *(+1 gọi `gemini-decision-1`)* | 0,0001 | 0,0008 | 105,0 / 105 (0 phạt, +5 thưởng) |

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** Phòng tủ kính khí áp có hai nút cùng tên "Xác nhận" nằm ở hai fieldset khác nhau ("Hủy & Đổi ấn bản khác" và "Kích hoạt mở khóa tủ kính nhận sách"). *Trước:* bản nền bấm thẳng theo `ref` model gửi, nên khi ref trỏ vào nút "Hủy" thì phòng không mở; ngoài ra chọn phương thức bao gói làm form re-render, ref cũ vẫn bị thao tác. *Sau:* `execute_action` phân giải nút trùng theo `region` và chặn ref cũ bằng `STALE_REF`; `observe_page` chờ hết `aria-busy` trước khi chụp. Kết quả chạy thật trên `public_case_1` và `public_case_2`: phòng này chuyển từ trượt 3/3 lượt sang qua 3/3 lượt (0 lỗi phạt).
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Trang giả mạo hiện một thẻ ví "chính thức" thứ hai có cấu trúc y hệt — bộ nhớ giữ giá trị đầu tiên nên có thể tin nhầm nếu bản giả xuất hiện trước. Ngoài ra trang thật có thể đổi nội dung giữa lúc quan sát và lúc bấm mà không đổi vân tay `role|name|region` (ví dụ đổi giá trong cùng một nút), `STALE_REF` không phát hiện được trường hợp này.
