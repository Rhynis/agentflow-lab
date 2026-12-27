# Chi phí: một phiên đáng giá bao nhiêu theo giá niêm yết của API

[English](COSTS.md)

Dashboard, `scripts/agent_cost.py` và session card hiện **ước tính quy đổi theo giá API** cho các phiên
Claude Code, tính ngay trên máy từ số token trong transcript. **Đây không phải hoá đơn của bạn.** Gói Pro
và Max tính theo hạn mức sử dụng, không tính theo token.

## Công thức

Với mỗi request (một message id; transcript lặp lại nó theo từng content block nhưng chỉ tính một lần):

```
chi phí = ( input          * giá input
          + cache_write_5m * giá ghi cache 5 phút
          + cache_write_1h * giá ghi cache 1 giờ
          + cache_read     * giá đọc cache
          + output         * giá output ) / 1.000.000
        + số web search * $10 / 1.000
```

- Giá tính bằng USD trên một triệu token, nằm trong [`agentflow/pricing.json`](../agentflow/pricing.json),
  lấy từ [trang giá](https://platform.claude.com/docs/en/about-claude/pricing.md) vào ngày ghi ở
  `checked`. Lúc chạy không gọi mạng; quá 60 ngày thì dashboard và CLI cảnh báo.
- **Haiku 5.5** có hai bậc giá, chọn theo từng request dựa trên toàn bộ prompt (input + ghi cache + đọc
  cache): đến 100.000 token là bậc thấp, từ 100.001 là bậc cao.
- **Đổi model giữa phiên**: mỗi request tính theo giá model của chính nó.
- **Ghi cache** được tách theo `usage.cache_creation.ephemeral_5m_input_tokens` và
  `ephemeral_1h_input_tokens`. Nếu không có phần tách, phiên chính tính 1 giờ và subagent tính 5 phút
  ([mặc định của gói subscription](https://code.claude.com/docs/en/prompt-caching.md)), và con số được
  đánh dấu là giả định. Dùng API key hoặc usage credits thì mặc định của phiên chính là 5 phút, nên con số
  giả định sẽ cao hơn thực tế.
- **Fast mode** (`usage.speed` = `fast`): giá input và output fast của model, nhân thêm hệ số cache.
  **Chỉ chạy ở Mỹ** (`usage.inference_geo` = `us`): giá token nhân 1,1.
- **Model chưa có giá** (hoặc request fast mà bảng không có giá fast): token hiện là chưa tính giá, không
  bao giờ hiện $0.

## Ví dụ

Một request Opus 5.6: 1.000 input, ghi cache 5 phút 2.000, ghi cache 1 giờ 3.000, đọc cache 10.000,
output 500. Giá mỗi triệu token: 4, 5, 8, 0,20, 20.

```
1.000*4 + 2.000*5 + 3.000*8 + 10.000*0,20 + 500*20
= 4.000 + 10.000 + 24.000 + 2.000 + 10.000 = 50.000  ->  $0,05
```

## Xem ở đâu

- **Dashboard.** Mỗi phiên: tổng, phiên chính, subagent, theo model và theo loại token. Đầu trang cộng các
  phiên đang hiện (tính cả phiên, không chỉ trong khung giờ đã chọn) cùng các lượt gọi lab chưa nằm trong
  phiên nào. `+ ?` nghĩa là còn token chưa có giá. Phiên Codex chỉ hiện token.
- **Dòng lệnh.** Đọc mọi transcript còn trên đĩa, không chỉ phiên gần đây:

  ```bash
  python3 scripts/agent_cost.py                                   # theo phiên
  python3 scripts/agent_cost.py --project Gasbot --by day
  python3 scripts/agent_cost.py --since 2026-12-01 --until 2026-12-24 --by model --json
  python3 scripts/agent_cost.py --session 1f0c2a9b                # id hoặc phần đầu của id
  ```

  Ngày tính theo giờ máy; `--until` chỉ ghi ngày thì tính cả ngày đó.
- **Session card** (`install_hooks.py --cards`): `cost_usd` (phiên chính và subagent), `cost_checked` và
  `cost_unpriced_tokens`, cập nhật khi `Stop`. Hook chỉ đọc phần mới ghi thêm (vị trí đọc và số token lưu
  ở `~/.agentflow/sessions/.cost/`) và dừng sau 1,5 giây; khi chưa đọc kịp thì không ghi chi phí, nên card
  không bao giờ hiện tổng dở dang. Transcript được ghi bất đồng bộ, nên card có thể chậm một lượt.
  `cost_usd` để trống khi không tính được giá cho request nào.

  Đo trên transcript giả lập, Python 3.9 trong container Linux (chưa đo trên Mac): `Stop` đầu tiên 0,29 s
  với 20 MiB và 1,01 s với 100 MiB; với 300 MiB cần hai lần `Stop`, mỗi lần khoảng 2 s; `Stop` sau đó khi
  không có gì mới là 0,11 s, 0,33 s và 1,28 s.

Cả ba dùng chung một bộ hàm (`agentflow/transcripts.py`, `agentflow/pricing.py`).

## Chưa tính, hoặc chưa kiểm chứng

- **Chưa đối chiếu với transcript thật.** Tài liệu API có `usage.speed`, `usage.inference_geo` và
  `usage.server_tool_use.web_search_requests`; việc Claude Code có ghi chúng vào transcript thì không có
  tài liệu. Thiếu trường nào thì tính là tốc độ thường, định tuyến global, không có web search.
- **Request có thể không nằm trong transcript**, ví dụ đặt tên phiên, tóm tắt khi compact, gợi ý prompt,
  hoặc lượt gọi phụ phía sau web search và web fetch. Nếu vậy con số này sẽ thấp hơn `/usage`.
- **Subagent** được đọc từ `<session-id>/subagents/`, đúng
  [chỗ có trong tài liệu](https://code.claude.com/docs/en/sub-agents.md), và từ các dòng `isSidechain`
  kiểu cũ. Tài liệu không nói workflow agent và teammate của agent team ghi ở đâu.
- Advisor, thời gian code execution, giảm giá batch, giá riêng qua `modelPricing`, model id và giá của các
  cloud provider, và model không có trong bảng.
- Phiên Codex: chỉ có token.
- Claude Code xoá transcript cũ (`cleanupPeriodDays`, mặc định 30 ngày), nên các ngày cũ sẽ biến mất khỏi
  `agent_cost.py`. Kho lịch sử của dashboard vẫn giữ chúng ([SESSIONS.vi.md](SESSIONS.vi.md)).
