# Hộp thư agent: nhắn vào một phiên Claude Code đang chạy

[English](INBOX.md)

Thay vì chép tay "nhắn planner Gasbot rằng…" từ phiên này sang phiên khác, mọi tiến trình trên Mac
có thể thả một tin gửi tới một dự án và vai trò; phiên đang ở địa chỉ đó sẽ nhận. Tin nhắn là các
file JSON trong `~/.agentflow` (đổi chỗ bằng `AGENTFLOW_HOME`). Không mở cổng mạng nào.

## Thứ tự giao tin

1. **Socket.** Nếu có đúng một phiên đang sống ở địa chỉ đó, tin được ghi vào socket nhắn tin của phiên
   ([bên dưới](#giao-qua-socket)). Không cần cờ channel.
2. **Hook (dự phòng).** Nếu không, kể cả khi [nhiều phiên dùng chung địa chỉ](#địa-chỉ), tin nằm chờ,
   và hook đưa nó cho phiên kế tiếp ở địa chỉ đó, cùng prompt kế tiếp hoặc khi lượt của phiên kết
   thúc.

Phiên headless (`claude -p`) không bao giờ nhận tin gửi tới địa chỉ vai trò nào ngoài
[vai trò của job](#địa-chỉ), bằng cả hai đường. Session id của nó thì luôn dùng được.

Channel (`agentflow/inbox_channel.py`) vẫn chạy trong terminal mở kèm cờ, nhưng muốn nhận tin trực
tiếp thì không cần nó nữa. Bên nào nhận tin trước thì bên đó giao.

## Mỗi nơi nhận được gì

| Nơi chạy | Có socket đang sống | Không có |
|---|---|---|
| Khung VS Code extension | ngay, kể cả khi đang rảnh | hook (`--inbox`): prompt kế tiếp hoặc cuối lượt |
| Terminal | ngay, kể cả khi đang rảnh | channel (nếu mở kèm cờ) hoặc hook |
| `claude -p` / `scripts/dispatch.py` | giữa các lần gọi tool, khi job đang chạy | không bao giờ, trừ khi hook chạy ở đó |
| Chat claude.ai trong Claude Desktop | không đẩy được gì vào chat: [tool hộp thư](#hộp-thư-claudeai-claude-desktop) đọc và gửi khi có một lượt chạy; watcher hiện thông báo macOS cho bạn | như cột bên |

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
- trong tool `inbox_send` của hộp thư claude.ai ([bên dưới](#hộp-thư-claudeai-claude-desktop)), y như vậy;
- trong `scripts/inbox_bridge.py --watch`, nếu bạn bật. **Tin do phiên claude.ai ghi qua mount của
  desktop app cần cái này**: phiên đó chạy trong máy ảo, không với tới được socket của Mac. Không có
  watcher thì tin chờ hook (hoặc chờ một lần `agent_send.py` sau đó trên Mac tới cùng địa chỉ).
  Watcher cũng là nơi hiện [thông báo](#thông-báo).

```bash
python3 scripts/inbox_bridge.py --watch   # tuỳ chọn; Ctrl-C để dừng
python3 scripts/inbox_bridge.py           # chạy một lượt ngay
```

**Phiên nào nhận.** Bỏ qua các phiên đã kết thúc, và bỏ qua phiên headless với địa chỉ vai trò không
phải [vai trò của job](#địa-chỉ). Phiên được coi là đang sống khi socket của nó qua được các kiểm tra
bên dưới và nhận kết nối; phiên im hơn 12 giờ ("stale" trên dashboard) vẫn được tính. Socket không đạt
thì bỏ qua và ghi log lý do. Một socket được nhiều card ghi lại thì thuộc về card cập nhật gần nhất.
**Địa chỉ có một phiên đang sống thì phiên đó nhận. Có nhiều phiên thì bridge không đoán:** tin nằm chờ
hook, và log ghi tên các phiên. Phiên không có socket không được tính ở đây.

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

**Nhiều phiên có thể dùng chung một địa chỉ.** Mọi phiên trong một repository đều là
`<dự-án>/implementer` nếu không đặt vai trò: khung VS Code không có `AGENTFLOW_ROLE`, một tab mở thêm,
một implementer thứ hai. Khi đó bridge không tự giao tin nào, còn hook đưa mỗi tin cho phiên nào gửi
prompt hoặc kết thúc lượt trước. Muốn nhắn đúng một phiên, **gửi tới session id** của phiên đó (xem
trên dashboard), hoặc **đặt cho mỗi phiên tương tác một vai trò riêng** bằng `AGENTFLOW_ROLE`
([cách đặt](#cài-đặt)). `python3 scripts/agent_sessions.py --open` đánh dấu `(shared)` cho các địa chỉ
như vậy.

**Job có vai trò riêng.** `scripts/dispatch.py` khởi động mỗi job với
`AGENTFLOW_ROLE=job-<tên hand-off>`, nên job làm theo `handoff-89.txt` trong repository này là
`agentflow-lab/job-handoff-89`, còn `handoff-89-fix.txt` cho ra `agentflow-lab/job-handoff-89-fix`.
Ký tự không an toàn cho tên thư mục được đổi thành `-`. Report của job ghi lại vai trò.

**Phiên headless.** `dispatch.py` còn đặt `AGENTFLOW_HEADLESS=1`, và card ghi lại cờ này. Phiên
`claude -p` bạn tự chạy không có cờ; nó được nhận ra qua `entrypoint` trong transcript (surface `sdk`,
gồm cả phiên Agent SDK). Khi transcript chưa có dòng nào, phiên đó vẫn trông như phiên tương tác: hook
có thể đưa tin theo vai trò cho prompt đầu tiên của nó.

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
của channel. Cách nào thì câu trả lời cũng vào `~/.agentflow/outbox/<người-gửi>/`.

### Câu trả lời đánh thức phiên đã gửi

Tin gửi từ trong một phiên Claude Code ghi lại phiên đó ở `from_session`: lấy từ
`CLAUDE_CODE_SESSION_ID`, biến mà Claude Code
[đặt](https://code.claude.com/docs/en/env-vars) cho lệnh Bash, hook và MCP server stdio; nếu không có thì
lấy session card đang mở ghi đúng `CLAUDE_CODE_MESSAGING_SOCKET` của tiến trình này. Trả lời một tin như
vậy thì câu trả lời được ghi vào outbox **và** vào socket của phiên đó, nên phiên được đánh thức. Đúng với
mọi cách trả lời: `agent_send.py --reply-to`, `reply` của channel, `inbox_reply` của hộp thư, và câu trả lời
cho một [yêu cầu dispatch](DISPATCH.vi.md). Vậy một phiên có thể gửi với địa chỉ không ai nghe
(`agentflow-lab/vscode-planner`) mà vẫn được câu trả lời đánh thức.

- Chỉ đúng phiên đã ghi nhận mới nhận, không bao giờ là phiên khác cùng vai trò. Cần hook card, và qua
  đúng các [kiểm tra socket](#giao-qua-socket) như mọi lần giao, với cùng khung lời nhắc: đây là thông tin,
  không cấp quyền nào.
- Job headless chỉ được đánh thức khi câu trả lời gửi tới [vai trò job](#địa-chỉ) của chính nó hoặc
  session id của nó.
- Câu trả lời phải đúng là trả lời tin đó: `--to` của nó là `from` của tin.
- Chỉ thử một lần, lúc câu trả lời được ghi. Phiên đã kết thúc hoặc không tới được thì không thử lại, và
  watcher không đẩy câu trả lời; người trả lời được báo. Vì thế câu trả lời viết **từ mount desktop** (VM
  không tới được socket của Mac) không đánh thức ai.
- Tin không có `from_session` (gửi từ terminal thường hoặc từ chat claude.ai): câu trả lời chỉ vào outbox.
  Muốn đánh thức một phiên thì gửi tới **session id** của nó (`inbox_send`, hoặc `agent_send.py --to <id>`).
- `from_session` do người gửi tự khai, giống `from`.

## Hộp thư claude.ai (Claude Desktop)

Không có cách được hỗ trợ nào để đẩy tin từ Mac vào một chat claude.ai: channel, nhắn giữa các phiên
và Remote Control của Claude Code chỉ tới được phiên Claude Code
([tài liệu Remote Control](https://code.claude.com/docs/en/remote-control), đọc 2026-12-31). Một chat
claude.ai **có thể** đánh thức chat khác, bằng cách cho một lời nhắc gắn với chat đó chạy sớm (phiên
claude.ai đã thử ngày 2026-12-31 lúc 10:48 và 10:49 UTC); cách này không có trong tài liệu và repo không
dùng nó. Nên chiều Mac → claude.ai vẫn cần tới bạn: chat được cấp **tool** để đọc, gửi, trả lời, còn bạn
nhận **thông báo** là có thư đang chờ. Repo không dùng AppleScript hay tự động hoá giao diện Claude
Desktop ([server cộng đồng](https://glama.ai/mcp/servers/dpaluy/mcp-claude-desktop) làm kiểu đó thì gõ
phím thay người và không đọc được trả lời).

### Địa chỉ của chat

Mỗi chat claude.ai có địa chỉ riêng. Liệt kê chúng trong `~/.agentflow/claude_ai.json`, do bạn tự viết:

```json
{"addresses": ["claude-ai", "build-foundation/rules-chat"]}
```

Không có file thì danh sách chỉ gồm `claude-ai`. Tool nào cũng nhận `from`, và `from` phải nằm trong
danh sách; hãy nói cho mỗi chat biết địa chỉ của nó. `owner` không bao giờ được nằm trong đó (kể cả
`<dự-án>/owner`): danh sách có địa chỉ đó, hoặc không đọc được, thì bị từ chối toàn bộ.

**`from` là do chat tự khai.** Một MCP server của Desktop phục vụ mọi chat và không biết chat nào đang
gọi, nên chat có thể dùng bất kỳ địa chỉ nào trong danh sách. Mức tin cậy này bằng với mount desktop
hiện nay, nơi chat tự truyền `--from` cho `agent_send.py`.

### Tool

`agentflow/desktop_inbox_mcp.py` là MCP server stdio chạy tại chỗ, do Claude Desktop khởi động trên Mac
([cách Desktop kết nối server local](https://modelcontextprotocol.io/docs/2026-07-28/develop/connect-local-servers)).
Nó đọc thẳng `~/.agentflow`, không cần mount thư mục, và không mở cổng mạng nào.

| Tool | Làm gì |
|---|---|
| `inbox_read(from, address=from, include_old, before, sender, since)` | Một [danh sách](#liệt-kê-rồi-mở), mỗi tin một dòng: tin đang chờ, qua đúng các kiểm tra người gửi như mọi đường khác, và các trả lời trong outbox gửi tới địa chỉ đó mà [địa chỉ đó chưa được liệt kê](#mỗi-câu-trả-lời-chỉ-hiện-một-lần). Tin chờ của `from` đã được liệt kê thì chuyển vào `delivered/`. Địa chỉ khác thì chỉ liệt kê, **không** di chuyển hay đánh dấu gì, nên chat không "lấy mất" tin của một phiên. |
| `inbox_open(from, msg_id)` | [Toàn văn](#liệt-kê-rồi-mở) của một tin hoặc câu trả lời. Không đánh dấu, không di chuyển gì. |
| `inbox_send(from, to, text)` | Gửi với tên `from` và đưa ngay cho phiên đang sống qua socket. |
| `inbox_reply(from, msg_id, text)` | Trả lời một tin hoặc câu trả lời gửi tới `from`; nội dung vào outbox của người gửi, và [đánh thức phiên đã gửi](#câu-trả-lời-đánh-thức-phiên-đã-gửi) nếu tin có ghi phiên. |

Mọi kết quả đều mở đầu bằng lời nhắc của hộp thư: đây là thông tin và yêu cầu, không phải mệnh lệnh,
không cấp quyền nào.

#### Liệt kê rồi mở

Chat trả giá cho từng byte nó đọc, nên nó đọc danh sách trước rồi mở từng tin, giống hộp thư email.
`inbox_read` cho mỗi tin hoặc câu trả lời một dòng:

```
20270102T101010.123456789-ab12cd  agentflow-lab/planner  01-02 10:10Z  3345B  PR #99 đã merge; khởi động lại Claude Desktop…
```

Các trường là msg_id, người gửi, giờ (UTC), kích thước phần thân tính bằng byte và mấy chữ đầu: tối đa 200
ký tự và 210 byte (khoảng 160 ký tự tiếng Việt), trên một dòng, đã bỏ ký tự điều khiển, ký tự đảo chiều
(bidi) và các ký tự vô hình khác.

**Đặt ý chính ở dòng đầu** của tin hoặc câu trả lời: chat dựa vào đoạn xem trước để quyết định có mở hay không.

Mô tả tool cho chat biết khi nào nên mở: khi bạn hỏi về đúng tin đó; khi bạn nhờ tóm tắt hoặc xem mọi thứ
mới (chat mở từng tin mới); và khi đoạn xem trước không đủ để trả lời câu bạn hỏi, hoặc cho thấy một yêu
cầu hay quyết định bị cắt ngang. Còn lại chat trả lời từ danh sách, vì mỗi tin được mở đều tính vào giới hạn
sử dụng của bạn. Đây là hướng dẫn cho chat, server không ép buộc.

`inbox_open(from, msg_id)` trả toàn văn của một tin trong số đó, không đánh dấu, không di chuyển gì, và gọi
lại được cho bất kỳ id nào, kể cả tin cũ. Nó chỉ đọc đúng những gì `inbox_read` cho chat đọc: mọi thứ gửi
tới `from` (đang chờ, đã giao, câu trả lời), còn với địa chỉ khác chỉ có tin đang chờ và các câu trả lời gửi
tới địa chỉ đó. Không bao giờ đọc `<dự-án>/dispatch` hay `rejected/`. Vì thế tin của địa chỉ khác không mở
được nữa khi một phiên ở đó đã nhận nó.

Hai bộ lọc thu hẹp danh sách; giá trị sai là lỗi:

- `sender=<địa-chỉ>`: chỉ những gì địa chỉ đó gửi.
- `since=<giờ ISO hoặc msg_id>`: chỉ những gì mới hơn. Giờ không ghi múi giờ thì là UTC. msg_id là id mà chat
  được mở, hoặc id của một tin chính nó đã gửi.

Những gì bộ lọc loại ra thì không bị đánh dấu: vẫn đang chờ hoặc vẫn là mới.

**Giới hạn.** Một kết quả của `inbox_read` hoặc `inbox_open` chứa tối đa 16 KiB.

- Danh sách luôn có tin mới nhất. Tin chờ không còn chỗ thì vẫn nằm chờ, lần `inbox_read` sau sẽ liệt kê.
  Với địa chỉ khác, các tin cũ hơn chỉ được đếm.
- `inbox_open` cắt phần thân dài hơn và ghi còn bao nhiêu byte bị bỏ. Hộp thư không hiện được phần còn lại.

#### Mỗi câu trả lời chỉ hiện một lần

Câu trả lời nằm lại trong outbox, nên hộp thư ghi nhớ mỗi chat đã được xem câu nào: mỗi câu một file rỗng
trong `~/.agentflow/notified/<địa-chỉ>/.seen/`, cạnh các file đánh dấu của watcher. Câu đã được liệt kê thì
tính là đã xem. Lần đọc sau chỉ ghi `N older replies; pass include_old to see them`.

- Một danh sách chứa tối đa 20 câu trả lời. Câu mới không vừa thì không bị đánh dấu: kết quả ghi còn bao
  nhiêu, và lần `inbox_read` sau sẽ liệt kê.
- `include_old=true` liệt kê lại các câu trả lời, mới nhất trước, theo cùng giới hạn. Muốn xem các câu cũ
  hơn nữa, kết quả ghi `before=<msg_id>` cần truyền kèm `include_old`, nên câu nào cũng liệt kê lại được, ví
  dụ khi một kết quả bị mất.
- Lần đọc đầu tiên của một địa chỉ liệt kê các câu mới nhất và đếm phần còn lại là cũ: đó là lịch sử.
- Chỉ khi chat đọc địa chỉ của chính nó thì mới đánh dấu. Đánh dấu được ghi sau khi kết quả đã dựng xong.

**`<dự-án>/dispatch` không phải hộp thư.** Đó là nơi nhận [yêu cầu chạy job headless mới](DISPATCH.vi.md).
`inbox_send` chỉ nhận phần thân JSON của một yêu cầu cho địa chỉ này (`handoff`, `branch`, `worktree`, tuỳ
chọn `timeout_min`), và không có gì chạy cho tới khi bạn duyệt, ở terminal hoặc trong
[hộp thoại](DISPATCH.vi.md#hộp-thoại-duyệt); câu trả lời về dưới dạng trả lời gửi tới `from`. `inbox_read` từ chối địa chỉ này, `inbox_reply` không trả lời vào đó được, và nó
không được nằm trong danh sách địa chỉ chat.

```bash
python3 scripts/install_hooks.py --desktop-mcp --dry-run     # xem trước
python3 scripts/install_hooks.py --desktop-mcp               # sao lưu, ghi, kiểm tra lại
python3 scripts/install_hooks.py --desktop-mcp --check       # còn đó không? mất thì exit status 1
python3 scripts/install_hooks.py --desktop-mcp --uninstall
```

Sau đó **thoát hẳn Claude Desktop (Cmd+Q) rồi mở lại**.

- Lệnh ghi `mcpServers["agentflow-mailbox"]` vào
  `~/Library/Application Support/Claude/claude_desktop_config.json` với đường dẫn tuyệt đối tới python
  và server, kèm `AGENTFLOW_HOME` trong `env` (Desktop chỉ truyền vài biến môi trường cho server). Các
  server và khoá khác giữ nguyên giá trị; file được thụt lề lại. Bản sao lưu là
  `claude_desktop_config.json.bak-agentflow-<thời-gian>` cạnh đó.
- Chạy từ **checkout chính**, bằng một python còn ở lại lâu dài (không phải virtualenv bạn sẽ xoá;
  `--python PATH` để chọn python khác). Trình cài đặt cảnh báo cả hai trường hợp.
- Có báo cáo Claude Desktop ghi đè file này và làm mất cả khối `mcpServers`
  ([anthropics/claude-code#37286](https://github.com/anthropics/claude-code/issues/37286); repo này chưa
  tái hiện). Thấy mất tool thì chạy `--check` rồi cài lại.
- Log: `~/Library/Logs/Claude/mcp*.log`.

### Thông báo

`python3 scripts/inbox_bridge.py --watch` hiện thông báo macOS (`osascript … display notification`) cho
mỗi tin hoặc câu trả lời mới gửi tới bất kỳ [địa chỉ claude.ai](#địa-chỉ-của-chat) nào: người gửi, tiêu
đề ("New message for claude-ai" hoặc "Reply for claude-ai") và msg_id. **Không bao giờ có nội dung
tin.** Tin không có trường tiêu đề, nên tiêu đề chỉ cho biết loại thư. Watcher đọc danh sách lúc khởi
động: sửa file thì chạy lại watcher.

```bash
python3 scripts/inbox_bridge.py --watch --notify agentflow-lab/owner   # báo thêm cho địa chỉ này
python3 scripts/inbox_bridge.py --watch --no-notify
```

Mỗi tin chỉ báo một lần, kể cả sau khi khởi động lại (đánh dấu trong `~/.agentflow/notified/`). Ở lần
chạy đầu, tin đã giao hoặc đã nằm trong outbox không được báo; tin đang chờ thì có.

Khi có [policy dispatch](DISPATCH.vi.md#bật-tính-năng-file-policy), watcher còn báo mỗi yêu cầu mở job mới (người gửi,
dự án, id yêu cầu), có thể hiện hộp thoại Approve/Deny cho nó, và trả lời người gửi khi job xong
([chi tiết](DISPATCH.vi.md#watcher-thông-báo-hộp-thoại-trả-lời-khi-job-xong)). Hộp thoại là một cửa sổ của `osascript`,
không phải thông báo: nó hiện dưới danh nghĩa nào và có cần cấp quyền một lần riêng không: **chưa xác nhận**.

**Thiết lập một lần, nếu không có thể chẳng hiện gì.** Theo các báo cáo, macOS tính thông báo của
`osascript` cho **Script Editor**. Khi Script Editor chưa được phép thông báo thì thông báo bị bỏ,
`osascript` vẫn trả exit 0, và Script Editor không xuất hiện trong System Settings → Notifications cho tới
khi chính nó đã đăng một thông báo ([keel#489](https://github.com/rockerlabs/keel/pull/489),
[beeep#67](https://github.com/gen2brain/beeep/issues/67)). Đã gặp trên Mac của chủ repo (2026-12-31):
exit 0, không hiện gì, không có mục Script Editor.

1. Mở Script Editor (`/Applications/Utilities/`).
2. Dán `display notification "test" with title "Agent inbox"` rồi bấm Run.
3. Khi macOS hỏi thì cho phép thông báo.
4. Vào System Settings → Notifications → Script Editor, bật **Banners**.

`--desktop-mcp` in các bước này sau khi cài; nó không bao giờ chạy `osascript`. Làm xong các bước này
banner có hiện trên Mac của chủ repo không: **chưa đo**.

**Bấm vào thông báo kiểu này sẽ mở Script Editor**, không phải Claude Desktop
([báo cáo](https://github.com/GooDAnDReaDY/dsh-plugin-notify/issues/8);
[tài liệu của Apple](https://developer.apple.com/library/archive/documentation/LanguagesUtilities/Conceptual/MacAutomationScriptingGuide/DisplayNotifications.html)
nói điều tương tự về nút Show của thông báo kiểu alert). Đóng nó lại; tin vẫn đọc bằng `inbox_read` và
`inbox_open` như thường.

**Sau đó kiểm tra**, khi watcher đang chạy:

```bash
python3 scripts/agent_send.py --to claude-ai --from agentflow-lab/planner "thử thông báo"
```

Nếu không thấy gì thì `osascript` cũng không báo. Kiểm tra xem có chế độ **Focus** nào đang lọc không, rồi
mục Script Editor ở trên, rồi mục của app terminal bạn dùng
([có một báo cáo](https://github.com/gsd-build/gsd-2/issues/2632) nói terminal gọi lệnh mới là bên cần
quyền). Watcher chạy nền (launchd) có thể không hiện gì
([thảo luận](https://forum.latenightsw.com/t/trying-to-use-terminal-for-display-notification/5068)).

Vì sao không dùng thông báo trình duyệt của dashboard: nó cần server dashboard đang chạy, một tab đang
mở và bạn đã bật; watcher thì vốn đã thấy mọi tin.

### Giới hạn

- **Kéo, không đẩy.** Chat không thấy gì cho tới khi nó có một lượt: bạn gõ, một scheduled task chạy,
  hoặc chat khác cho lời nhắc của nó chạy sớm (không có trong tài liệu, xem ở trên). Server chỉ trả lời
  yêu cầu. Claude Desktop có hiện gì khi một MCP server local tự gửi không:
  **chưa đo**.
- Tool được nạp khi app khởi động; đổi cấu hình thì phải khởi động lại hẳn.
- Claude Desktop có thể hỏi bạn duyệt từng tool ở lần đầu. Đó là quyền của bạn.
- Dashboard không hiện các địa chỉ claude.ai.
- Không xây: bạn có thể tự đặt một [scheduled task của Desktop](https://code.claude.com/docs/en/desktop-scheduled-tasks)
  gọi `inbox_read`. Theo tài liệu đó (đọc 2026-12-31): task local chỉ chạy khi app đang mở và Mac đang
  thức, mỗi lần chạy là một phiên mới và tốn usage của gói, khoảng cách tối thiểu là 1 giờ trên form
  (1 phút khi Claude tự đặt).

### Không có MCP server: qua mount của desktop

Phiên claude.ai cũng có thể chạy lệnh trong máy ảo Linux của desktop app, chỉ thấy các thư mục đã kết
nối. Kết nối `~/.agentflow` (và repo) làm thư mục, rồi chạy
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
~/.agentflow/notified/<địa-chỉ>/                 file rỗng đánh dấu tin watcher đã báo
~/.agentflow/notified/<địa-chỉ>/.seen/           file rỗng đánh dấu trả lời hộp thư claude.ai đã hiện
~/.agentflow/claude_ai.json                      danh sách địa chỉ chat claude.ai của bạn (tuỳ chọn)
```

Một tin: `{"id", "from", "to", "created", "body", "reply_to"}`, thêm `from_session` khi người gửi biết
[phiên của mình](#câu-trả-lời-đánh-thức-phiên-đã-gửi), ghi ra `<id>.json.tmp` rồi đổi tên.

## Khi có trục trặc

- Phiên đang mở mà tin vẫn nằm chờ: chạy `python3 scripts/inbox_bridge.py`; lệnh in lý do từng socket
  không được dùng. Không in gì nghĩa là không card nào ở địa chỉ đó có `socket`: xem
  `python3 scripts/agent_sessions.py --open --json`, và kiểm tra đã cài hook card chưa.
- Channel không nhận được gì: `/mcp` phải liệt kê `agentflow-inbox` ở trạng thái connected. Mở lại
  với `claude --debug ...` rồi đọc `~/.claude/debug/<session-id>.txt`; server ghi
  `listening on inbox/<địa-chỉ> (active=True)`. `active=False` nghĩa là cờ không tới được server.
- Trên MCP runtime v2, nếu channel không đăng ký được, mở phiên với `MCP_PROTOCOL_NEGOTIATION=legacy`.
- Tin bị chuyển vào `rejected/`: đọc file `.reason` của nó.
