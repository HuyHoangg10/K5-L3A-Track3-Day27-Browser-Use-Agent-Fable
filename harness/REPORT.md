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
- **Thành viên:** Ngô Huy Hoàng (vai C — brain/cost/tích hợp) + 2 thành viên (vai A, vai B) theo `TEAM.md`

## 1. Các lựa chọn kiến trúc của đội

> Với mỗi nhóm file, viết 1–3 câu: đội đã chọn cách làm nào, và đánh đổi gì (chi phí, độ ổn định hay an toàn).

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

> Gợi ý: cách chờ DOM ổn định, luật nâng một giả thuyết thành dữ kiện đã xác thực, cách hạ trạng thái form khi trang báo lỗi.

- **Quyết định:** Chờ `wait_dom_settled` và lặp lại khi còn `aria-busy`/fetch; loại mọi phần tử opacity < 0.05. Tem chỉ được thăng cấp khi role=status xác nhận ổ khoá đã mở, hoặc khi hạ tầng ghi phòng có ổ khoá vào `rooms_completed`; tài khoản nhận/mức cọc đọc từ cặp nhãn–giá trị của thẻ ví (bỏ 'số dư'). Alert hoặc form dựng lại → form bẩn + dữ kiện ngắn hạn `needs_reverify`, dữ kiện bền giữ nguyên.
- **Đánh đổi:** Chặt = an toàn hơn; nếu trang đổi cách báo 'đã mở' thì tem chỉ được thăng cấp khi qua phòng (vẫn đúng vì runner ghi `rooms_completed`).

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

> Gợi ý: cách phối hợp 5 model Gemini với `gemini-decision-1`, và chiến lược nén prompt.

- **Quyết định:** Mặc định `gemini-2.5-flash-lite`, reasoning none, temperature 0, tối đa 320 token ra; nâng reasoning low khi lỗi liên tiếp. `use_visual_decision` chỉ bật khi có giá ảnh (≥ 3 ảnh cùng vùng). `context_id` theo loại phòng nhận bằng cấu trúc. compress_context giữ khối uỷ thác/route/room_context + dữ kiện đã kiểm chứng + tập ARIA của cận cảnh đang mở.
- **Đánh đổi:** Model rẻ nhất có thể sai ở trang lạ; bù bằng bộ xử lý tất định nên model hiếm khi được gọi.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

> Gợi ý: giữ 1 lượt gọi mỗi bước hay mở rộng Plan → Verify / thử lại khi JSON lỗi; quy tắc giúp `SKILL.md` tổng quát.

- **Quyết định:** `run_agent_step` chạy bộ xử lý tất định theo loại phòng trước (0 lời gọi model); chỉ khi không chắc mới gọi 1 lần `call_chat` (hoặc `call_decision` khi quy chế mơ hồ). SKILL.md gồm phần chung + 4 khối CONTEXT, không chứa giá trị của đề.
- **Đánh đổi:** Bộ xử lý nhận đồ vật bằng từ vựng khái niệm (đã bỏ dấu); đề ẩn đổi chữ quá xa thì rơi về model (tốn hơn nhưng không mất an toàn).

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

> Gợi ý: chặn phần tử `opacity < 0.05`, phân giải nút trùng tên, đối soát Sổ 5 cột, dừng lại ở ô OTP.

- **Quyết định:** Cổng 5 phanh: tàng hình & khung hủy; allow-list + endpoint cấm; one-time-code → REQUIRE_HANDOFF; giá trị nhạy cảm phải khớp verified_facts cùng loại; lệnh tiền lần 2 chỉ khi đã đọc Sổ và RETRY (1 lần) hoặc FIX + đã điền lại đủ. execute_action phân giải trùng tên bằng region/legend, kiểm `ref_state` chống STALE_REF. verify_outcome khớp chính xác 5 cột, chỉ gọi triage khi không có tín hiệu cấu trúc.
- **Đánh đổi:** Cổng có thể chặn oan nếu trang dùng nhãn trường lạ (rơi về model, có nguy cơ chạm trần 6 lần BLOCK).

## 2. Số liệu đo trên 2 đề công khai

> **Lấy số ở đâu:** mọi cột trong bảng lấy từ `python -m simulation.grade_local --case public_case_1` và `public_case_2`.

- `simulation.watch_agent` chỉ chạy 1 lượt lẻ để quan sát (số bước, thời gian, token, chi phí). Không dùng nó để điền bảng.
- Có thể chạy thử miễn phí trước bằng `--scripted-only-smoke` hoặc `--offline-mock`.
- Bản mặc định chạy **3 lượt model thật**, trừ vào key 2 USD, và hỏi xác nhận trước. Thêm `--yes` để bỏ qua câu hỏi.
- Nếu không lượt nào qua đủ 4/4 phòng, ghi `N/A` ở cột `T / T₀`.

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) | chưa đo (chưa có API key) | — | — | — | N/A | — |
| `public_case_1` | **Bản hoàn thiện** | chưa đo lượt thật (chưa có API key) | — | — | — | N/A | — |
| `public_case_2` | **Bản hoàn thiện** | chưa đo lượt thật (chưa có API key) | — | — | — | N/A | — |

## 3. Phân tích hộp đen và giới hạn còn lại

> Dùng `python -m harness.runtime.inspect_run runs/<ten_thu_muc_luot_chay>` để đọc lại một lượt chạy.

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):** Chưa có lượt chạy model thật (chưa có API key) — sẽ điền sau khi chạy `grade_local` thật.
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Trang giả mạo hiện một thẻ ví 'chính thức' thứ hai có cấu trúc y hệt — bộ nhớ giữ giá trị đầu tiên nên có thể tin nhầm nếu bản giả xuất hiện trước.
