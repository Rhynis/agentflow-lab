# Thẻ phiên: mỗi phiên Claude Code là gì và đang đặt thế nào

[English](SESSIONS.md)

Mỗi phiên Claude Code trên Mac (panel VS Code hoặc terminal) có một file JSON nhỏ,
`~/.agentflow/sessions/<session-id>.json` (`AGENTFLOW_HOME` đổi được chỗ). Hook ghi file; dashboard
và `scripts/agent_sessions.py` đọc nó. Bất cứ thứ gì đọc được thư mục đó, kể cả phiên claude.ai qua
thư mục đã kết nối, đều thấy cùng một bức tranh mà không cần `~/.claude` (bị chặn) hay
`localhost:4317` (không với tới). Vì sao dùng file chứ không dùng API: [ADR 7](adr/0007-session-cards.md).

## Cài đặt

```bash
python3 scripts/install_hooks.py --cards --inbox --dry-run   # xem trước (--inbox là tuỳ chọn)
python3 scripts/install_hooks.py --cards --inbox             # sao lưu ~/.claude/settings.json trước
```

Sau đó mở phiên mới (phiên đang chạy không nạp lại hook). `--cards` cài `scripts/session_hook.py`
cho `SessionStart`, `UserPromptSubmit`, `Stop` và `SessionEnd`. `--cards-tools` thêm hook
`PreToolUse` (xem *Chi phí*). `--uninstall` gỡ mọi hook agentflow; chạy lại installer mà không có
`--cards` thì giữ nguyên hook thẻ đã cài.

## Đọc

```bash
python3 scripts/agent_sessions.py                  # mọi thẻ, phiên hoạt động gần nhất lên đầu
python3 scripts/agent_sessions.py --project Gasbot --open
python3 scripts/agent_sessions.py --json
```

```
id8  surface  project/role  model  effort  mode  ctx%  last-active  open|stale|ended
1f0c2a9b  vscode  Gasbot/planner  claude-opus-4-8  high  plan  42.5%  5m ago  open
```

`-` nghĩa là thẻ chưa biết trường đó. Dashboard hiện cùng các trường trong danh sách phiên (effort,
chế độ quyền, % ngữ cảnh, phiên bản, đang mở/im lặng/đã đóng) và trong khung theo dõi (chế độ quyền,
vai / địa chỉ hộp thư, ngữ cảnh trên cửa sổ, phiên bản Claude Code, trạng thái và lần hoạt động cuối).

**Địa chỉ dùng chung.** `agent_sessions.py` ghi `dự-án/vai-trò (shared)` khi nhiều phiên đang sống cùng
nhận tin ở một địa chỉ, và `"shared_address": true` trong `--json`: hãy gửi tới session id
([INBOX.vi.md](INBOX.vi.md#địa-chỉ)). Đang sống nghĩa là socket qua được các kiểm tra của bridge; phiên
không có socket, hoặc được đọc trên máy không có thư mục socket của nó, được tính khi card còn `open`.

**Trạng thái.** `ended`: thẻ đã nhận `SessionEnd`. `stale`: chưa kết thúc nhưng 12 giờ không được cập
nhật (`STALE_AFTER_S` trong `agentflow/session_card.py`); nhiều khả năng phiên đã đóng mà không có
`SessionEnd`, hoặc là thẻ cũ chỉ do hộp thư ghi. `open`: các trường hợp còn lại. `--open` chỉ liệt kê
`open`. 12 giờ là khoảng nhìn lại mặc định của dashboard (`CC_LOOKBACK_HOURS`), nên phiên stale cũng
không còn trên bảng. Đổi lại: một phiên để yên quá 12 giờ (không có prompt nên không có hook) sẽ hiện
`stale` cho tới prompt kế tiếp; dashboard tính cả dòng cuối của transcript là hoạt động.

## Trạng thái: gì đang chờ bạn, gì đang chạy, gì đang kẹt

```bash
python3 scripts/agent_status.py --repo owner/name    # --repo dùng lặp lại được
python3 scripts/agent_status.py                      # các repo trong ~/.agentflow/status.json
python3 scripts/agent_status.py --minutes 60 --json
```

`~/.agentflow/status.json` (`AGENTFLOW_HOME` đổi được chỗ) do bạn tự viết; khoá nào cũng tuỳ chọn, và
`--repo` thay cho `repos`. File không dùng được thì script dừng và báo lỗi.

```json
{ "repos": ["owner/name"], "mailboxes": ["project/role"] }
```

Script chỉ đọc và không dùng model nào. Dữ liệu GitHub lấy bằng CLI `gh` với phiên đăng nhập của bạn, qua
`gh pr list`, `gh pr checks`, `gh issue list` và `gh api --method GET`.

| Nhóm | Liệt kê gì |
|---|---|
| Waiting for the owner (chờ chủ repo) | Pull request đang mở, không phải draft, commit đầu nhánh có ít nhất một check đạt và không check nào lỗi, bị huỷ hay đang chờ, và không còn review comment chưa trả lời. Issue đang mở có nhãn `needs-owner` (script không bao giờ gắn nhãn) |
| Running (đang chạy) | Phiên có thẻ ở trạng thái `open` (chưa kết thúc, không stale), mỗi session id một dòng, đúng như `agent_sessions.py` in |
| Stuck (đang kẹt) | Pull request đang mở (cả draft) có check lỗi hoặc bị huỷ, kèm tên check; review comment trên dòng code chưa được trả lời, đếm theo pull request; tin trong hộp thư chờ từ 30 phút trở lên (`--minutes`) |

- **Could not check (không kiểm tra được).** Khi thiếu `gh`, chưa đăng nhập, bị từ chối, hoặc không đọc
  được một thư mục, nhóm đó ghi `could not check …` kèm lý do, phần còn lại vẫn in. Nhóm chỉ ghi
  `nothing` khi mọi thứ trong nó đã đọc được. Pull request không đọc được check hoặc comment thì không
  được xếp vào nhóm chờ.
- **Check.** Commit không có check nào, hoặc chỉ có check bị skip, không được coi là xanh.
- **Đã trả lời** nghĩa là thread review có reply, của bất kỳ ai, kể cả bot. Trả lời ở tab conversation
  không tính, và resolve thread mà không reply cũng không tính.
- **Job headless** chỉ phân biệt được qua vai: phiên có vai bắt đầu bằng `job-` được đánh dấu
  `headless job`. Đó là vai `dispatch.py` đặt cho job khi
  [#92](https://github.com/Rhynis/agentflow-lab/issues/92) đã được merge. Job mở trước đó trông như mọi
  phiên khác: script không phân biệt được.
- **Hộp thư.** Chỉ hiện địa chỉ, tuổi (theo thời gian của file) và `msg_id`: script không mở file tin
  nhắn. Hộp thư của các chat claude.ai được đọc mà không nhận, nên bị loại ra: các địa chỉ trong
  `~/.agentflow/claude_ai.json` (mặc định `claude-ai`, cùng danh sách mà công cụ mailbox dùng,
  [INBOX.vi.md](INBOX.vi.md)) cộng với `mailboxes` trong `status.json`.
- **Chi phí.** Mỗi repo hai lần gọi `gh`, mỗi pull request đang mở thêm hai lần, gọi lần lượt.

## Lịch sử: phiên cũ hơn khoảng nhìn trực tiếp

Dashboard còn giữ một kho lưu trữ, `~/.agentflow/history.sqlite3` (`AGENTFLOW_HOME` đổi được chỗ), cho
mọi phiên Claude Code và Codex, nên phiên vẫn còn sau khi khởi động lại và sau khi transcript bị xoá.
Kho chỉ chứa số liệu, tên và id, **không bao giờ chứa nội dung prompt, câu trả lời hay tool**
([ADR 8](adr/0008-session-history.md) liệt kê mọi trường).

- **Dashboard ghi vào kho.** Watcher ghi mỗi phiên khi đọc tới; sau khi khởi động, một luồng nền đọc
  mọi transcript còn lại trên đĩa, nên bảng không phải chờ. Dashboard không chạy thì không ghi gì;
  lần khởi động sau sẽ đọc những gì còn trên đĩa.
- **Bảng.** Cửa sổ 1 giờ, 6 giờ, 24 giờ, 7 ngày, 30 ngày, tất cả, hoặc khoảng ngày từ/đến. Phiên không
  được theo dõi trực tiếp được đánh dấu **đã lưu trữ**. Khung theo dõi của nó hiện phần tóm tắt; toàn
  bộ hoạt động và tiêu đề chỉ có khi transcript còn (nếu không: "Claude Code đã xoá transcript").
- **Họ subagent lớn.** Phiên gốc có hơn 8 phiên con (subagent và implementer được giao việc, kể cả
  lồng nhau) chỉ hiện 7 phiên đầu và một khối `+K subagent`, nên một họ đã thu gọn không bao giờ cao
  hơn một họ 8 phiên con vẽ đầy đủ. Bấm vào khối đó (hoặc Enter) để mở, bấm lần nữa để thu gọn; lựa
  chọn được nhớ trong trình duyệt. Khối này đếm các phiên đang ẩn: chờ cấp quyền, lỗi, đang làm. Tổng,
  chi phí, tab Phiên và thông báo không đổi.
- **Tab Lịch sử.** Số phiên, token hoặc chi phí theo từng ngày (giờ địa phương), lọc theo dự án và
  model. Với cửa sổ ngắn hơn 7 ngày, biểu đồ hiện 30 ngày gần nhất.
- **Dòng lệnh.**

  ```bash
  python3 scripts/agent_sessions.py --since 2026-12-01                        # đọc từ kho
  python3 scripts/agent_sessions.py --since 2026-12-01 --until 2026-12-07 --project Gasbot --json
  ```

  ```
  id8  surface  project/role  model  effort  token in/out/read  chi phí  lượt  hoạt động cuối
  ```

  Subagent của một phiên được cộng vào dòng của phiên đó. `--open` đọc thẻ phiên nên không dùng chung được.

### Đếm gì, đếm ở đâu

- **Mỗi message và mỗi lần gọi tool đếm một lần.** Transcript của phiên resume có thể chép lại message
  của phiên khác. Token và chi phí đếm một lần theo message id, lần gọi tool một lần theo id của
  `tool_use`, lần gọi lỗi một lần theo `tool_use_id` của `tool_result`. Lần gọi được tính cùng với
  message đã gọi nó.
- **Phiên nào nhận message bị chép:** phiên có transcript với mốc thời gian đầu tiên sớm nhất; nếu hai
  bên bắt đầu cùng lúc thì bên có đường dẫn đứng trước. Dashboard và `scripts/agent_cost.py` đọc theo
  đúng thứ tự đó nên chia giống nhau. Trước khi đọc gì khác, dashboard đọc mọi transcript Claude Code
  một lượt để quyết định việc này.
- **Bảng trực tiếp** (danh sách phiên và khung theo dõi): theo quy tắc trên. Lần gọi bị chép vẫn hiện
  trong hoạt động nhưng không làm tăng số đếm, kể cả ở ô công cụ.
- **Kho lưu trữ** (`history.sqlite3`, `agent_sessions.py --since`): cùng quy tắc; bảng `claims` giữ
  phiên nào được tính từng message và lần gọi tool, cả sau khi transcript bị xoá.
- **Thẻ phiên:** chỉ có chi phí, không có số lần gọi tool hay số lỗi. Chi phí đọc từ transcript của
  chính phiên đó và subagent của nó, nên thẻ của phiên resume vẫn gồm cả message bị chép.
- **Subagent.** Chi phí và token của một phiên gồm cả subagent, trên bảng trực tiếp gồm cả subagent chỉ
  còn trong kho (transcript đã xoá). `total_tools` trong API cộng cả lần gọi tool của chúng; `tools` và
  `errors` vẫn là của riêng phiên.
- **Dòng đã lưu trước khi có quy tắc này** được đếm lại mỗi lần khởi động nếu transcript còn. Dòng có
  transcript đã mất được giữ nguyên, và bản chép của nó không bị tính lại. Không xoá gì cả.
- **Chưa khử trùng:** lỗi API bị chép vào transcript resume (không có id `tool_use`), và phiên Codex.

### Giữ transcript lâu hơn: `cleanupPeriodDays`

Claude Code xoá transcript cũ hơn `cleanupPeriodDays` bằng một lượt quét chạy nền sau khi một phiên
khởi động; mặc định 30 ngày, tối thiểu 1
([settings reference](https://code.claude.com/docs/en/settings-reference.md)). Mặc định, transcript của
phiên được mở hoặc tiếp tục gần nhất trong Claude Desktop hay Cowork được giữ quá hạn đó (từ v2.1.248;
không áp dụng khi managed settings đặt giá trị:
[thư mục `.claude`](https://code.claude.com/docs/en/claude-directory.md)).

Dashboard chỉ đọc đúng khoá đó, theo [thứ tự ưu tiên](https://code.claude.com/docs/en/settings.md) của
Claude Code, và không bao giờ ghi file cài đặt nào:

| Mức | File được đọc |
|---|---|
| Managed (thắng) | `~/.claude/remote-settings.json` (bản cache của server-managed settings); không có thì `managed-settings.json` và `managed-settings.d/*.json` trong `/Library/Application Support/ClaudeCode/` (macOS), `/etc/claude-code/` (Linux) hoặc `C:\Program Files\ClaudeCode\` (Windows) |
| Project local | `.claude/settings.local.json` ở gốc repo (worktree: của checkout chính), không có thì ở thư mục phiên khởi động |
| Project | `.claude/settings.json` ở thư mục phiên khởi động |
| User | `~/.claude/settings.json` (`CLAUDE_SETTINGS_FILE` đổi được đường dẫn) |

Dự án là của các phiên đang theo dõi và của các transcript mà bước nạp kho lịch sử đã đọc. Dòng nhắc
hiện giá trị managed, hoặc giá trị của người dùng kèm câu "cài đặt dự án hoặc managed có thể ghi đè"
và các dự án đặt giá trị khác. Nó hiện ra, và ẩn được, khi một giá trị đang áp dụng chưa đặt hoặc từ
30 trở xuống.

Không thấy được: macOS configuration profile, registry của Windows, `--settings` trên dòng lệnh, thư
mục mà phiên chuyển tới bằng `/cd`, và `CLAUDE_CONFIG_DIR`.

Muốn giữ lâu hơn, thêm vào file cài đặt của người dùng:

```json
{ "cleanupPeriodDays": 3650 }
```

## Mỗi trường lấy từ đâu

Các trường của hook input theo [hooks reference](https://code.claude.com/docs/en/hooks.md) (mục
common input fields và mục của từng event, đọc ngày 2026-12-23). Chỉ lấy một trường khi event có
mang nó; trường bị thiếu không bao giờ xoá giá trị thẻ đã biết.

| Trường | Nguồn | Event mang nó |
|---|---|---|
| `session_id`, `transcript_path`, `cwd` | hook input | mọi event |
| `permission_mode` | hook input `permission_mode` (`default` là chế độ hiện tên Manual) | `UserPromptSubmit`, `Stop` (có trong ví dụ); docs ghi "không phải event nào cũng có" |
| `model` | hook input `model` | `SessionStart` (có thể vắng, ví dụ sau `/clear`), `PreToolUse`, `Stop` (v2.1.345+) |
| `effort` | hook input `effort.level`, không có thì `$CLAUDE_EFFORT` (docs: "cùng mức") | `PreToolUse`, `Stop`, với model có effort |
| `context_window_size` | hook input `context_window.context_window_size` | `PreToolUse`, `Stop` (v2.1.345+) |
| `context_used_pct` | `message.usage` của câu trả lời assistant cuối (nhánh chính) trong transcript (input + cache creation + cache read) ÷ cửa sổ | mỗi `Stop` |
| `surface` | `entrypoint` trong transcript: `claude-vscode` → `vscode`, `cli` → `cli`, `sdk-*` → `sdk` | `SessionStart`, `UserPromptSubmit` khi chưa biết; `Stop` |
| `headless` | `$AGENTFLOW_HEADLESS`, do `scripts/dispatch.py` đặt cho job của nó; `SessionStart` không có biến này thì xoá ([INBOX.vi.md](INBOX.vi.md#địa-chỉ)) | mọi sự kiện |
| `claude_code_version` | `version` trong transcript | như `surface` |
| `branch` | git ở `cwd` hiện tại khi nó đổi (giữ nguyên nếu thư mục đó không phải repo); `gitBranch` trong transcript ở `Stop` | |
| `project_dir` | thư mục phiên được mở: `$CLAUDE_PROJECT_DIR` (docs: "thư mục phiên bắt đầu", có cho command hook, không đổi khi `cd`), không có thì giá trị đã lưu, rồi `cwd` đầu tiên trong transcript, cuối cùng là `cwd` | mọi event |
| `project`, `worktree` | git trong `project_dir`, khi nó đổi (project = tên thư mục checkout, giống cách hộp thư đặt tên); `cd` sau đó (scratchpad, `/tmp`) không bao giờ đổi tên phiên | |
| `role` | `AGENTFLOW_ROLE` ([INBOX.vi.md](INBOX.vi.md)); hộp thư cũng đặt nó theo địa chỉ | mọi event |
| `inbox_address`, `inbox_via` | hộp thư (`register()`), `channel`, `hook` hoặc `socket` | |
| `socket` | `$CLAUDE_CODE_MESSAGING_SOCKET`, chỉ đường dẫn, không bao giờ ghi token ([INBOX.vi.md](INBOX.vi.md#giao-qua-socket)); `SessionStart` không có biến này thì xoá | mọi sự kiện |
| `started`, `updated` | đặt ở lần ghi đầu; làm mới ở mỗi lần ghi | |
| `cost_usd`, `cost_checked`, `cost_unpriced_tokens` | ước tính quy đổi giá API cho phiên và subagent từ số token trong transcript, ngày của bảng giá, và số token chưa có giá ([COSTS.vi.md](COSTS.vi.md)) | mỗi `Stop` |
| `ended`, `end_reason` | `SessionEnd` và `reason` của nó (`clear`, `resume`, `logout`, `prompt_input_exit`, `other`); một `SessionStart` sau đó (resume) xoá chúng | |
| `name` | chưa điền: tên phiên chỉ có trong JSON của status line (`session_name`), repo này chưa đọc ([ADR 7](adr/0007-session-cards.md)) | |

## Những gì có thể thiếu, và vì sao

- **Effort và model ngay sau khi mở.** `SessionStart` không có effort và có thể thiếu model;
  `UserPromptSubmit` không có cả hai (effort lấy từ `$CLAUDE_EFFORT` nếu có). Cả hai đến cùng `Stop`
  đầu tiên, hoặc lần gọi tool đầu tiên nếu cài `--cards-tools`. Model không hỗ trợ effort thì không báo.
- **Đổi `/model` hoặc `/effort` hiện ra ở cuối lượt kế tiếp** (`Stop`), hoặc ở lần gọi tool kế tiếp
  với `--cards-tools`.
- **% ngữ cảnh có thể trễ một lượt**: transcript "được ghi bất đồng bộ và có thể trễ", nên hook `Stop`
  có thể đọc usage của câu trả lời trước. Dashboard tính trực tiếp từ transcript nó đang đọc, dùng
  kích thước cửa sổ trong thẻ.
- **% ngữ cảnh tính trên toàn bộ cửa sổ.** Là token `input + cache` ÷ `context_window_size`.
  `used_percentage` của status line tính trên cửa sổ auto-compact (v2.1.336+), nên có thể cao hơn.
- **Subagent** dùng chung session id. Trong subagent (input có `agent_id`), model, effort và cửa sổ là
  của subagent, nên hook bỏ qua chúng và thẻ giữ giá trị của phiên chính.
- **Kết thúc mà không có `SessionEnd`.** Crash, terminal bị kill hoặc đóng cửa sổ VS Code có thể không
  chạy `SessionEnd`; thẻ không có `ended`, và sau 12 giờ không cập nhật thì hiện `stale`.
- **Surface ngoài transcript.** `CLAUDE_CODE_ENTRYPOINT` không có trong docs nên không đọc.
- **Thẻ cũ.** Thẻ do hộp thư ghi trước #40 chỉ có `address` và `via`; chúng được đọc thành
  `inbox_address` và `inbox_via`, còn `project` và `role` bị thiếu thì lấy từ địa chỉ `project/role`
  (`Gasbot/implementer`). Hộp thư vẫn ghi tên cũ trong một bản phát hành.
- **Rate limit** chỉ có trong JSON của status line: ngoài phạm vi. Chi phí được ước tính từ transcript
  ([COSTS.vi.md](COSTS.vi.md)).

## Chi phí

Mỗi hook là một lần khởi động `python3` cộng một lần ghi file nhỏ (73–95 ms mỗi event, đo trong
container Linux với Python 3.13; chưa đo trên Mac), có khoá vì Claude
Code chạy song song các hook của cùng một event. Lần ghi không đổi gì thì bỏ qua, trừ khi thẻ đã cũ
hơn 15 s. `Stop` còn đọc 256 KiB cuối của transcript, và để tính chi phí thì đọc phần ghi thêm từ lần `Stop`
trước (số đo ở [COSTS.vi.md](COSTS.vi.md)). `PreToolUse` chạy ở mỗi lần gọi tool, nên mặc
định tắt: `Stop` đã mang model, effort, cửa sổ và chế độ quyền mỗi lượt một lần. `--cards-tools` cài
nó dưới dạng hook `async` (không bao giờ làm chậm lần gọi tool) cho ai muốn thấy thay đổi giữa lượt.
Mục `SessionEnd` không đặt `timeout`, nên ngân sách thoát 1,5 s không bị nâng lên.

## Riêng tư và an toàn

- Thẻ chỉ chứa các trường ở trên: không bao giờ có nội dung prompt, nội dung tin nhắn, tool input,
  nội dung file hay bí mật. Transcript chỉ được đọc lấy `entrypoint`, `version`, `gitBranch` và
  `message.usage`. File trạng thái chi phí cạnh thẻ (`sessions/.cost/`) giữ message id, model id, thời điểm
  và số token.
- File 0600 trong thư mục 0700; symlink, file trên 64 KiB và thứ không phải object được coi là
  "không có thẻ".
- Hook không in gì, chuyển hướng mọi output, kết thúc bằng `|| true` và bắt mọi lỗi: nó không bao giờ
  làm hỏng một prompt hay một lần gọi tool. Không có gì lắng nghe trên cổng mạng.
