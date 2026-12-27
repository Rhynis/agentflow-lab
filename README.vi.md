# agentflow-lab

Theo dõi và điều khiển các AI agent viết code, chạy hoàn toàn trên máy bạn: một bảng trực tiếp
hiện mọi phiên Claude Code và Codex trên máy, một phòng thí nghiệm planner → coder → reviewer mà
bạn đổi luồng bằng cách kéo mũi tên, và một script để phiên planner giao việc cho implementer
chạy headless.

[English](README.md)

## Nó làm gì

- **Thấy mọi phiên, không cần cài gì thêm.** Dashboard đọc dần transcript mà Claude Code
  (`~/.claude/projects`) và Codex (`~/.codex/sessions`) vốn đã ghi: model, effort, token, tool,
  trạng thái. Sub-agent và implementer được giao việc nằm dưới phiên đã tạo ra chúng.
- **Theo dõi một phiên.** Bấm vào một ô: prompt, từng lần gọi tool, lỗi, câu trả lời, token theo
  thời gian, tool dùng nhiều nhất. Phát lại trên bảng hoặc tải về dạng Markdown.
- **Lab đổi luồng được.** Planner, coder, một cổng chạy test bằng code thường và reviewer
  (LangGraph). Kéo hình thoi ở đầu mũi tên sang ô khác để đổi luồng. Mỗi vai chọn model riêng:
  Ollama trên máy, Claude qua gói của bạn (`claude -p`), Anthropic API, hoặc model giả lập miễn phí.
- **Đo chiến lược chia phiên.** `python run.py --compare` chạy cùng một task với planner + reviewer
  chung phiên và với các phiên tách rời, không nhớ, rồi in token theo từng vai.
- **Giao việc headless.** `scripts/dispatch.py` chạy `claude -p` trên một file handoff với danh sách
  lệnh được phép và danh sách cấm cứng (không merge, không force-push, không `rm -rf`), chạy nền, và
  trả về báo cáo JSON liệt kê mọi quyền bị từ chối. Xem [docs/DISPATCH.vi.md](docs/DISPATCH.vi.md).
- **Hộp thư agent.** `scripts/agent_send.py --to Gasbot/planner "…"` thả một tin để phiên đang chạy
  nhận: ngay lập tức trong terminal mở kèm cờ channel, cùng prompt kế tiếp trong VS Code (hook).
  Trả lời quay về qua outbox. Xem [docs/INBOX.vi.md](docs/INBOX.vi.md).
- **Thẻ phiên.** `install_hooks.py --cards` giữ một file nhỏ cho mỗi phiên Claude Code trong
  `~/.agentflow/sessions/`: model, effort, chế độ quyền, surface, dự án/vai, % ngữ cảnh, phiên bản,
  đang mở hay đã đóng. `python3 scripts/agent_sessions.py --open` liệt kê chúng; dashboard hiện chúng.
  Xem [docs/SESSIONS.vi.md](docs/SESSIONS.vi.md).
- **Ước tính chi phí.** Mỗi phiên Claude Code và subagent của nó được quy đổi theo giá niêm yết của API
  từ số token, hiện trên bảng, trong `python3 scripts/agent_cost.py` và trên thẻ phiên. Là ước tính, không
  phải hoá đơn. Xem [docs/COSTS.vi.md](docs/COSTS.vi.md).
- **Lịch sử phiên.** Mặc định Claude Code xoá transcript sau 30 ngày. Dashboard giữ số liệu của mỗi phiên
  (không bao giờ giữ nội dung) trong `~/.agentflow/history.sqlite3`: cửa sổ tới toàn bộ thời gian hoặc theo
  khoảng ngày, biểu đồ theo ngày, và `python3 scripts/agent_sessions.py --since 2026-12-01`.
  Xem [docs/SESSIONS.vi.md](docs/SESSIONS.vi.md).

![Bảng: lab bên trái, các phiên Claude Code và Codex bên phải](docs/screenshot.png)

## Kiến trúc

```
~/.claude/projects/**/*.jsonl ─┐
~/.codex/sessions/**/*.jsonl ──┼─► dashboard/sessions/ (đọc, phân tích) ─┐
scripts/dispatch.py ── POST ───┘                                         ├─► dashboard/server.py ──SSE──► trình duyệt
agentflow/ (lab LangGraph) ── trace.emit() ──────────────────────────────┘    (FastAPI, 127.0.0.1)
```

Graph của lab được dựng từ `flow.json`, nên mũi tên kéo trên trình duyệt đổi luôn lần chạy sau.
Các quyết định và lý do: [docs/adr/](docs/adr/).

## Công nghệ

| Tầng | Lựa chọn | Lý do |
|---|---|---|
| Ngôn ngữ | Python 3.11+ (`mypy --strict`) | Thư viện agent đều là Python |
| Vòng lặp agent | LangGraph | Cạnh có điều kiện khớp 1:1 với luồng kéo thả |
| Model | Ollama, `claude -p`, Anthropic API, model giả lập | Chạy máy, theo gói, qua API, và miễn phí cho test |
| Server | FastAPI + Server-Sent Events, chỉ 127.0.0.1 | Cập nhật một chiều qua HTTP thường |
| Giao diện | JavaScript thuần + SVG, không build, không CDN | Không cần cài gì; CSP chặt |
| Lưu trữ | File (`runs/<id>/trace.jsonl`, `flow.json`) | Một máy thì không cần database |

## Cài đặt trên máy

```bash
git clone https://github.com/Rhynis/agentflow-lab && cd agentflow-lab
python3 -m venv .venv && . .venv/bin/activate     # Python 3.11 trở lên
pip install -r requirements.txt
cp .env.example .env                               # liệt kê đủ mọi biến, biến nào cũng tuỳ chọn

python -m dashboard.server                         # http://127.0.0.1:4317
python scripts/simulate_sessions.py                # terminal khác: phiên giả lập để thử bảng
```

Trên bảng, chọn **Demo (model giả, không tốn gì)** rồi bấm **Chạy**: lần đầu test trượt và quay lại
mà không gọi reviewer, reviewer đòi thêm một test còn thiếu, lần thứ ba được duyệt.

Muốn dùng model thật: [Ollama](https://ollama.com) với `ollama pull qwen3:8b`, và/hoặc lệnh `claude`
đã đăng nhập gói của bạn. Từ terminal:

```bash
DEFAULT_MODEL=fake:demo python run.py                    # miễn phí
python run.py "Write a function that validates IBANs"    # dùng model trong .env
python run.py --compare "…"                              # chung phiên vs tách phiên
```

Mỗi lần chạy ghi `runs/<id>/trace.jsonl` và một file `runs/<id>/report.html` mở độc lập.

**Hook xin quyền (tuỳ chọn).** Transcript không ghi lúc Claude Code đang chờ bạn duyệt. Một hook
`Notification` bổ sung điều đó (ô chuyển màu hổ phách): `python scripts/install_hooks.py --dry-run`,
rồi chạy lại bỏ `--dry-run`; `--uninstall` để gỡ. File settings được sao lưu trước. Codex tự ghi
yêu cầu duyệt vào transcript.

## Kiểm thử

```bash
pip install -r requirements-dev.txt
ruff format --check . && ruff check . && mypy
pytest -q --cov                                  # trượt nếu coverage dưới 80%
python scripts/audit.py                          # pip-audit; lỗ hổng được chấp nhận có hạn
python -m playwright install chromium && pytest -m ui   # dashboard trong trình duyệt thật
```

Test không bao giờ đụng `~/.claude` hay `~/.codex` và không gọi model thật: dùng model giả lập và
một file `claude` giả. Test trình duyệt mở bảng trong Chromium không giao diện, chạy demo,
kéo đổi một mũi tên, theo dõi một phiên và đổi ngôn ngữ; có lỗi console nào là trượt. CI chạy tất cả các lệnh trên, quét secret, và trượt nếu có test bị skip.

## Cấu trúc thư mục

```
agentflow/            lab: graph.py, flow.py, llm.py (provider, phiên, token), trace.py, fake.py
                      inbox.py + inbox_channel.py (hộp thư agent), session_card.py (thẻ phiên); chỉ stdlib
dashboard/server.py   app FastAPI, luồng SSE, các endpoint
dashboard/security.py kiểm tra Host/Origin và security header
dashboard/sessions/   bộ đọc transcript Claude Code và Codex, watcher, xuất Markdown
dashboard/static/     index.html, css/, js/ (i18n, board, panels, main)
scripts/              dispatch.py, install_hooks.py, agent_send.py, inbox_hook.py, session_hook.py,
                      agent_sessions.py, agent_cost.py, simulate_sessions.py
run.py                chạy lab từ terminal
tests/                pytest
docs/                 DISPATCH.md, INBOX.md, SESSIONS.md, COSTS.md, adr/, ảnh chụp
```

## Triển khai

Không có: đây là công cụ chạy trên máy. Server chỉ nghe 127.0.0.1 và từ chối `Host` lạ cùng
`Origin` từ trang khác ([ADR 4](docs/adr/0004-local-server-hardening.md)).

## Riêng tư và an toàn

- Transcript chứa prompt và code của bạn. Không gì rời khỏi máy.
- Lab chạy code do model viết trong một subprocess có giới hạn thời gian. Đó **không** phải sandbox:
  dùng task nhỏ, tự đủ, hoặc chạy lab trong container.
- Định dạng transcript không phải API công khai. Dòng lạ bị bỏ qua thay vì làm sập.

## Lộ trình

- Tracing bằng Arize Phoenix (`PHOENIX=1`): có sẵn hook trong `run.py` nhưng chưa được test; cần
  `pip install arize-phoenix arize-phoenix-otel openinference-instrumentation-langchain`.
- Nhắm macOS và Linux; CI chạy cả hai. Chưa thử Windows.

## Dự án liên quan

- [zoetrope](https://github.com/furkankly/zoetrope): graph trực tiếp, chi tiết của một phiên Claude Code hoặc Codex.
- [agents-observe](https://github.com/simple10/agents-observe): quan sát qua hook, lưu SQLite.

## Giấy phép

MIT. Xem [LICENSE](LICENSE). Thay đổi: [CHANGELOG.md](CHANGELOG.md). Cách làm việc ở repo này:
[WORKFLOW.md](WORKFLOW.md).
