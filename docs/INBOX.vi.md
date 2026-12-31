# Hộp thư agent: nhắn vào một phiên Claude Code đang chạy

[English](INBOX.md)

Thay vì chép tay "nhắn planner Gasbot rằng…" từ phiên này sang phiên khác, mọi tiến trình trên Mac
có thể thả một tin gửi tới một dự án và vai trò; phiên đang ở địa chỉ đó sẽ nhận. Tin nhắn là các
file JSON trong `~/.agentflow` (đổi chỗ bằng `AGENTFLOW_HOME`). Không mở cổng mạng nào.

## Thứ tự giao tin

1. **Socket.** Nếu có phiên đang sống ở địa chỉ đó, tin được ghi vào socket nhắn tin của phiên
   ([bên dưới](#giao-qua-socket)). Không cần cờ channel.
2. **Hook (dự phòng).** Nếu không, tin nằm chờ, và hook đưa nó cho phiên kế tiếp ở địa chỉ đó, cùng
   prompt kế tiếp hoặc khi lượt của phiên kết thúc.

Channel (`agentflow/inbox_channel.py`) vẫn chạy trong terminal mở kèm cờ, nhưng muốn nhận tin trực
tiếp thì không cần nó nữa. Bên nào nhận tin trước thì bên đó giao.

## Mỗi nơi nhận được gì

| Nơi chạy | Có socket đang sống | Không có |
|---|---|---|
| Khung VS Code extension | ngay, kể cả khi đang rảnh | hook (`--inbox`): prompt kế tiếp hoặc cuối lượt |
| Terminal | ngay, kể cả khi đang rảnh | channel (nếu mở kèm cờ) hoặc hook |
| `claude -p` / `scripts/dispatch.py` | giữa các lần gọi tool, khi job đang chạy | không bao giờ, trừ khi hook chạy ở đó |
| Phiên claude.ai | gửi tin và đọc trả lời qua file (`scripts/agent_send.py`) | như cột bên |

Những gì đã đo trên Mac của chủ repo ngày 2026-12-31 với Claude Code 2.1.358
([issue #84](https://github.com/Rhynis/agentflow-lab/issues/84)): một script thường ghi một dòng vào
socket đã đánh thức **khung VS Code đang rảnh**, không có hộp thoại xin duyệt, và tin được gắn nhãn là
tin từ phiên khác (peer), không phải của người dùng. Job `claude -p` đang bận đã nhận `SendMessage`
có sẵn giữa các lần gọi tool; việc script ghi vào socket của `claude -p` thì chưa đo ở đó.

Đường hook trong khung VS Code đã được kiểm chứng trên Mac của chủ repo (2026-12-22). Đừng ép cờ
development channel vào khung VS Code bằng `claudeCode.claudeProcessWrapper`
([ADR 6](adr/0006-agent-inbox.md#step-5-not-pursued-2026-12-31)).

## Giao qua socket

Claude Code (từ 2.1.224 trên macOS và Linux,
[tài liệu](https://code.claude.com/docs/en/cross-session-messaging)) cấp cho mỗi phiên một Unix socket
và đưa đường dẫn cho hook qua `CLAUDE_CODE_MESSAGING_SOCKET`. Hook session card ghi lại đường dẫn đó
(không bao giờ ghi token), nên **giao qua socket cần hook card**:

```bash
python scripts/install_hooks.py --cards --inbox   # --cards: giao qua socket; --inbox: đường dự phòng
```

Phiên đang mở sẵn sẽ ghi socket ở sự kiện hook kế tiếp (ví dụ prompt kế tiếp).

Bridge (`agentflow/inbox_bridge.py`) chạy:

- trong `scripts/agent_send.py`, ngay sau khi ghi tin, cho đúng địa chỉ đó;
- trong `scripts/inbox_bridge.py --watch`, nếu bạn bật. **Tin do phiên claude.ai ghi qua mount của
  desktop app cần cái này**: phiên đó chạy trong máy ảo, không với tới được socket của Mac. Không có
  watcher thì tin chờ hook (hoặc chờ một lần `agent_send.py` sau đó trên Mac tới cùng địa chỉ).

```bash
python3 scripts/inbox_bridge.py --watch   # tuỳ chọn; Ctrl-C để dừng
python3 scripts/inbox_bridge.py           # chạy một lượt ngay
```

**Phiên nào nhận.** Bỏ qua các phiên đã kết thúc. Trong các phiên còn lại ở địa chỉ đó, phiên có card
cập nhật gần nhất được chọn: đó là phiên vừa làm việc gần nhất. Phiên im hơn 12 giờ ("stale" trên
dashboard) vẫn được tính nếu socket còn sống. Nếu socket đó không qua được kiểm tra hoặc không có ai
nghe, bridge thử card kế tiếp và ghi log lý do. Một socket được nhiều card ghi lại thì thuộc về card
cập nhật gần nhất.

**Kiểm tra trước khi ghi.** Đường dẫn phải là `<gốc>/cc-socks[-<uid>]/<pid>.sock`, với `<gốc>` là
`/tmp`, `/private/tmp`, `/run/user/<uid>`, hoặc `CLAUDE_CODE_TMPDIR` / `XDG_RUNTIME_DIR` mà **bridge**
thấy; là Unix socket mode 0600 trong thư mục 0700, cả hai thuộc user của bạn; pid đang chạy và không
phải tiến trình mới hơn lần cập nhật cuối của card. Một dòng tối đa 256 KiB.

**Không có biên nhận.** Socket không trả lời gì, nên `delivered/` nghĩa là "đã ghi vào socket". Phiên
đang giữ hoặc từ chối tin peer (`crossSessionInbound`), hay job kết thúc trước khi đọc, sẽ để lại một
tin trong `delivered/` mà Claude chưa từng thấy. Không thấy trả lời thì gửi lại từ đó.

## Địa chỉ

- `dự-án/vai-trò`, ví dụ `agentflow-lab/planner`. Dự án là **tên thư mục của bản checkout
  repository**, không phải tên trên GitHub: repository Qiki (`Rhynis/Qiki`) nằm ở
  `~/Projects/Gasbot`, nên planner của nó là `Gasbot/planner`, không phải `qiki/planner`. Worktree
  tính theo repository chính (`.worktrees/i37` của `agentflow-lab` là `agentflow-lab`). Thư mục là
  thư mục phiên **được mở** (`$CLAUDE_PROJECT_DIR` trong hook; thư mục khởi động của channel server),
  nên phiên `cd` vào scratchpad sau đó vẫn giữ địa chỉ. Vai trò lấy từ `AGENTFLOW_ROLE`, mặc định
  `implementer`.
- Một session id của Claude Code, để nhắn đúng một phiên.

Địa chỉ **phân biệt chữ hoa, chữ thường**: `gasbot/planner` là một hộp thư khác với
`Gasbot/planner`, tin gửi vào đó sẽ nằm chờ mãi. Dashboard hiện đúng địa chỉ của từng phiên.

**Nhiều phiên có thể dùng chung một địa chỉ.** Mọi implementer trong một repository đều là
`<dự-án>/implementer` nếu không đặt vai trò, nên hai implementer cùng repo nghe chung một hộp thư.
Phiên nào nhận trước thì được tin, phiên kia không thấy tin đó. Muốn nhắn đúng một phiên, gửi tới
session id của phiên đó (xem trên dashboard), hoặc đặt cho mỗi phiên một vai trò riêng.

Danh sách phiên trên dashboard hiện địa chỉ của từng phiên cùng số tin chờ, đã giao và bị từ chối
(không bao giờ hiện nội dung tin).

## Cài đặt

Muốn giao qua socket và dùng hook làm dự phòng thì chỉ cần bước 3 với `--cards --inbox`. Bước 1 và 2
là cài channel, không bắt buộc.

1. Đăng ký channel server một lần (cấp user, để repo nào cũng dùng được):
   ```bash
   claude mcp add --scope user agentflow-inbox -- python3 ~/Projects/agentflow-lab/agentflow/inbox_channel.py
   ```
   Chỉ đăng ký thì chưa có tác dụng: server chỉ giao tin trong phiên đã bật cờ ở bước 2, các phiên
   khác nó đứng yên để không "nuốt" mất tin.
2. Mở phiên cần nhận tin, **bật riêng cho từng phiên**:
   ```bash
   cd ~/Projects/Gasbot             # địa chỉ: Gasbot/planner
   AGENTFLOW_ROLE=planner claude --dangerously-load-development-channels server:agentflow-inbox
   ```
   Ở cảnh báo "development channels" chọn *I am using this for local development*. Dòng thông báo
   khi khởi động sẽ nói tin từ `server:agentflow-inbox` được đưa thẳng vào phiên. Cờ này không bao
   giờ được ghi vào file cấu hình nào; không bật cờ thì phiên không nhận tin trực tiếp.
   **Cổng khởi động:** server chưa giao tin nào cho tới khi Claude Code đã liệt kê tool của nó và
   thêm 3 giây nữa (nếu tool không bao giờ được liệt kê thì bắt đầu sau 15 + 3 giây). Tin gửi trước
   khi mở phiên vẫn nằm chờ và tới vài giây sau khi phiên mở. Claude Code không xác nhận đã nhận
   channel event, và một tin đẩy vào ngay lúc vừa kết nối đã bị mất. Khi có cổng này, tin gửi trước
   khi mở phiên đã hiện ra sau khi phiên mở (Mac của chủ repo, 2026-12-22, commit 68e76df, Claude
   Code 2.1.355, terminal).
3. Mọi nơi chạy: cài hook rồi mở phiên mới.
   ```bash
   python scripts/install_hooks.py --cards --inbox --dry-run   # xem trước
   python scripts/install_hooks.py --cards --inbox             # sao lưu ~/.claude/settings.json trước khi ghi
   ```
   Không đặt vai trò thì địa chỉ của phiên trong khung VS Code là `<dự-án>/implementer`. Có hai cách đặt:
   - Setting **Environment Variables** của extension (`claudeCode.environmentVariables`, danh sách các
     object `{name, value}`) đặt biến môi trường cho các phiên trong khung chat; hook do phiên chạy
     cũng nhận các biến đó. Ví dụ, trong settings của workspace:
     `"claudeCode.environmentVariables": [{"name": "AGENTFLOW_ROLE", "value": "planner"}]`.
     Sau đó mở một phiên mới trong khung chat.
   - Mở VS Code từ shell có đặt biến: **thoát hẳn VS Code trước** (Cmd+Q), rồi chạy
     `AGENTFLOW_ROLE=planner code ~/Projects/Gasbot`. Nếu VS Code đang chạy, lệnh `code` chỉ chuyển thư
     mục cho cửa sổ đang chạy, môi trường của nó không đổi, nên vai trò không được đặt.

## Gửi tin và đọc trả lời

```bash
python scripts/agent_send.py --to Gasbot/planner "Phase 3.4 đã merge; lên kế hoạch 4.1"
echo "nội dung dài" | python scripts/agent_send.py --to Gasbot/planner --from claude-ai
python scripts/agent_send.py --read-outbox Gasbot/planner   # trả lời do nó gửi hoặc gửi tới nó
```

`--from` mặc định lấy `AGENTFLOW_FROM`, sau đó là `owner`. Qua socket hoặc hook, Claude nhận người
gửi, msg_id, lời nhắc rằng tin không mang quyền hạn nào, và đúng lệnh `agent_send.py --reply-to` để
trả lời. Qua channel, tin hiện thành dòng `← agentflow-inbox: …` và Claude trả lời bằng tool `reply`
của channel. Cách nào thì câu trả lời cũng vào `~/.agentflow/outbox/<người-gửi>/`; câu trả lời không
được đẩy qua socket.

**Từ phiên claude.ai.** Phiên này chạy lệnh trong máy ảo Linux của desktop app, chỉ thấy các thư
mục đã kết nối. Kết nối `~/.agentflow` (và repo) làm thư mục, rồi chạy
`AGENTFLOW_HOME=<.agentflow đã mount> python3 <agentflow-lab đã mount>/scripts/agent_send.py --from claude-ai --to …`
(`ls $HOME/mnt/` cho biết tên mount). Đã kiểm chứng trên Mac của chủ repo (2026-12-22): file ghi qua
mount thuộc đúng user và được chấp nhận. File nào có quyền ghi cho group/others hoặc thuộc user
khác thì bị từ chối, đúng như thiết kế (xem `rejected/*.reason`).
Không bao giờ mount thư mục riêng của [yêu cầu mở job](DISPATCH.vi.md#bật-tính-năng-file-policy) vào máy ảo đó.

## Remote Control là đường của chủ repo

`/remote-control` (CLI và VS Code extension) cho **chính bạn** gõ vào một phiên trên máy từ
claude.ai/code hoặc điện thoại. Dùng nó khi tự mình điều khiển phiên; dùng hộp thư khi một phiên
hay một script cần báo cho phiên khác. Repo này không xây gì cho Remote Control.

## An toàn

- **Channel là một đường prompt injection.** Chỉ file thường, thuộc chính user của bạn, không cho
  group/others ghi, nằm trong thư mục tạo với mode 0700, mới được giao. Symlink, file của user khác,
  JSON hỏng, file trên 64 KiB và tin có `to` không khớp thư mục bị chuyển vào `rejected/` kèm file
  `.reason` và một dòng log (chỉ tên file và lý do).
- **Tin trong hộp thư không mang quyền hạn nào.** Instructions của channel, nội dung hook và nội dung
  qua socket đều nói với Claude rằng tin nhắn là thông tin và yêu cầu từ các phiên khác của bạn: không cấp thêm quyền
  nào phiên chưa có, không bao giờ duyệt một prompt xin quyền đang chờ, và phiên vẫn theo đúng
  `WORKFLOW.md` của mình như thể bạn tự dán nội dung đó. Không có permission relay
  (`claude/channel/permission` không được khai báo), nên không gì đến qua hộp thư trả lời được
  prompt xin quyền.
- **Socket bridge không mở thêm đường vào.** Trên macOS và Linux, Claude Code vốn nhận một dòng từ
  mọi tiến trình của user bạn, có hay không có repo này; user khác không vào được socket. Bridge không
  đọc token nào, chỉ ghi tin đã qua các kiểm tra ở trên vào socket đã qua
  [kiểm tra của nó](#giao-qua-socket).
- **Mỗi tin giao đúng một lần.** Tin được "nhận" bằng cách đổi tên; channel, hook và bridge có thể
  cùng chạy, chỉ bên đổi tên thành công mới giao tin. Bridge nhận tin bằng tên
  `<id>.json.claim.<pid>`, ghi xong mới đổi tên vào `delivered/`, ghi lỗi thì trả về hàng chờ. Tin bị
  một bridge đã chết giữ lại sẽ trở về hàng chờ ở lần đọc kế tiếp; nếu bridge chết sau khi ghi và
  trước lần đổi tên cuối, tin sẽ được giao lần thứ hai.
- Nội dung tin ở lại trên máy này. Dashboard chỉ hiện số lượng và địa chỉ, không hiện nội dung.
- `--dangerously-load-development-channels` là tuỳ chọn bật theo từng phiên; `install_hooks.py`
  không bao giờ thêm nó vào đâu cả.

## Các file

```
~/.agentflow/inbox/<dự-án>/<vai-trò>/<id>.json   tin chờ            (và inbox/<session-id>/)
~/.agentflow/inbox/<địa-chỉ>/<id>.json.claim.<pid>  đang ghi vào socket
~/.agentflow/inbox/<địa-chỉ>/delivered/          đã giao
~/.agentflow/inbox/<địa-chỉ>/rejected/           bị từ chối, kèm <tên>.reason
~/.agentflow/outbox/<địa-chỉ>/<id>.json          trả lời gửi tới <địa-chỉ>
~/.agentflow/sessions/<session-id>.json          phiên đang nghe ở địa chỉ nào, và đường dẫn socket
```

Một tin: `{"id", "from", "to", "created", "body", "reply_to"}`, ghi ra `<id>.json.tmp` rồi đổi tên.

## Khi có trục trặc

- Phiên đang mở mà tin vẫn nằm chờ: chạy `python3 scripts/inbox_bridge.py`; lệnh in lý do từng socket
  không được dùng. Không in gì nghĩa là không card nào ở địa chỉ đó có `socket`: xem
  `python3 scripts/agent_sessions.py --open --json`, và kiểm tra đã cài hook card chưa.
- Channel không nhận được gì: `/mcp` phải liệt kê `agentflow-inbox` ở trạng thái connected. Mở lại
  với `claude --debug ...` rồi đọc `~/.claude/debug/<session-id>.txt`; server ghi
  `listening on inbox/<địa-chỉ> (active=True)`. `active=False` nghĩa là cờ không tới được server.
- Trên MCP runtime v2, nếu channel không đăng ký được, mở phiên với `MCP_PROTOCOL_NEGOTIATION=legacy`.
- Tin bị chuyển vào `rejected/`: đọc file `.reason` của nó.
