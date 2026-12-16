# Hộp thư agent: nhắn vào một phiên Claude Code đang chạy

[English](INBOX.md)

Thay vì chép tay "nhắn planner Qiki rằng…" từ phiên này sang phiên khác, mọi tiến trình trên Mac
có thể thả một tin gửi tới một dự án và vai trò; phiên đang ở địa chỉ đó sẽ nhận. Tin nhắn là các
file JSON trong `~/.agentflow` (đổi chỗ bằng `AGENTFLOW_HOME`). Không mở cổng mạng nào.

## Mỗi nơi nhận được gì

| Nơi chạy | Nhận tin | Cách |
|---|---|---|
| Terminal, mở kèm cờ channel | ngay khi đang rảnh; lượt kế tiếp nếu đang bận | channel (`agentflow/inbox_channel.py`) |
| Khung VS Code extension | cùng prompt kế tiếp, hoặc khi lượt hiện tại kết thúc | hook (`--inbox`), xem [ADR 6](adr/0006-agent-inbox.md) |
| `claude -p` / `scripts/dispatch.py` | không bao giờ (channel không nạp ở chế độ này) | handoff đã mang nội dung |
| Phiên claude.ai | gửi tin và đọc trả lời qua file | `scripts/agent_send.py` |

VS Code extension có nạp được development channel hay không thì **tài liệu không nói và chưa được
kiểm chứng**; [ADR 6](adr/0006-agent-inbox.md) ghi các bước thử. Trước khi có kết quả, hook là
đường đi cho VS Code. Một khung VS Code đang rảnh sẽ không bị đánh thức bởi tin nhắn.

## Địa chỉ

- `dự-án/vai-trò`, ví dụ `qiki/planner`. Dự án là tên git repository chứa thư mục của phiên;
  worktree tính theo repository chính (`.worktrees/i37` của `agentflow-lab` là `agentflow-lab`).
  Vai trò lấy từ `AGENTFLOW_ROLE`, mặc định `implementer`.
- Một session id của Claude Code, để nhắn đúng một phiên.

Danh sách phiên trên dashboard hiện địa chỉ của từng phiên cùng số tin chờ, đã giao và bị từ chối
(không bao giờ hiện nội dung tin).

## Cài đặt

1. Đăng ký channel server một lần (cấp user, để repo nào cũng dùng được):
   ```bash
   claude mcp add --scope user agentflow-inbox -- python3 ~/Projects/agentflow-lab/agentflow/inbox_channel.py
   ```
   Chỉ đăng ký thì chưa có tác dụng: server chỉ giao tin trong phiên đã bật cờ ở bước 2, các phiên
   khác nó đứng yên để không "nuốt" mất tin.
2. Mở phiên cần nhận tin, **bật riêng cho từng phiên**:
   ```bash
   cd ~/Projects/qiki
   AGENTFLOW_ROLE=planner claude --dangerously-load-development-channels server:agentflow-inbox
   ```
   Ở cảnh báo "development channels" chọn *I am using this for local development*. Dòng thông báo
   khi khởi động sẽ nói tin từ `server:agentflow-inbox` được đưa thẳng vào phiên. Cờ này không bao
   giờ được ghi vào file cấu hình nào; không bật cờ thì phiên không nhận tin trực tiếp.
3. VS Code (và làm lưới an toàn cho mọi nơi): cài hook rồi mở phiên mới.
   ```bash
   python scripts/install_hooks.py --inbox --dry-run   # xem trước
   python scripts/install_hooks.py --inbox             # sao lưu ~/.claude/settings.json trước khi ghi
   ```
   Vai trò của phiên trong khung VS Code lấy từ môi trường lúc mở VS Code
   (`AGENTFLOW_ROLE=planner code .`); không đặt thì địa chỉ là `<dự-án>/implementer`.

## Gửi tin và đọc trả lời

```bash
python scripts/agent_send.py --to qiki/planner "Phase 3.4 đã merge; lên kế hoạch 4.1"
echo "nội dung dài" | python scripts/agent_send.py --to qiki/planner --from claude-ai
python scripts/agent_send.py --read-outbox qiki/planner     # trả lời do nó gửi hoặc gửi tới nó
```

`--from` mặc định lấy `AGENTFLOW_FROM`, sau đó là `owner`. Trong phiên terminal, tin hiện thành
dòng `← agentflow-inbox: …`; Claude trả lời bằng tool `reply` của channel, ghi vào
`~/.agentflow/outbox/<người-gửi>/`. Trong phiên dùng hook, Claude nhận kèm đúng lệnh
`agent_send.py --reply-to` để trả lời, và câu trả lời vào cùng outbox đó.

**Từ phiên claude.ai.** Phiên này chạy lệnh trong máy ảo Linux của desktop app, chỉ thấy các thư
mục đã kết nối. Kết nối `~/.agentflow` (và repo) làm thư mục, rồi chạy
`AGENTFLOW_HOME=<.agentflow đã mount> python3 <agentflow-lab đã mount>/scripts/agent_send.py --from claude-ai --to …`
(`ls $HOME/mnt/` cho biết tên mount). Chưa kiểm chứng: nếu file ghi qua mount có quyền ghi cho
group/others hoặc thuộc user khác, hộp thư sẽ từ chối, đúng như thiết kế (xem `rejected/*.reason`).

## Remote Control là đường của chủ repo

`/remote-control` (CLI và VS Code extension) cho **chính bạn** gõ vào một phiên trên máy từ
claude.ai/code hoặc điện thoại. Dùng nó khi tự mình điều khiển phiên; dùng hộp thư khi một phiên
hay một script cần báo cho phiên khác. Repo này không xây gì cho Remote Control.

## An toàn

- **Channel là một đường prompt injection.** Chỉ file thường, thuộc chính user của bạn, không cho
  group/others ghi, nằm trong thư mục tạo với mode 0700, mới được giao. Symlink, file của user khác,
  JSON hỏng, file trên 64 KiB và tin có `to` không khớp thư mục bị chuyển vào `rejected/` kèm file
  `.reason` và một dòng log (chỉ tên file và lý do).
- **Tin trong hộp thư không mang quyền hạn nào.** Instructions của channel và nội dung hook đều nói
  với Claude rằng tin nhắn là thông tin và yêu cầu từ các phiên khác của bạn: không cấp thêm quyền
  nào phiên chưa có, không bao giờ duyệt một prompt xin quyền đang chờ, và phiên vẫn theo đúng
  `WORKFLOW.md` của mình như thể bạn tự dán nội dung đó. Không có permission relay
  (`claude/channel/permission` không được khai báo), nên không gì đến qua hộp thư trả lời được
  prompt xin quyền.
- **Mỗi tin giao đúng một lần.** Tin được "nhận" bằng cách đổi tên vào `delivered/`; channel và hook
  có thể cùng chạy, chỉ bên đổi tên thành công mới giao tin.
- Nội dung tin ở lại trên máy này. Dashboard chỉ hiện số lượng và địa chỉ, không hiện nội dung.
- `--dangerously-load-development-channels` là tuỳ chọn bật theo từng phiên; `install_hooks.py`
  không bao giờ thêm nó vào đâu cả.

## Các file

```
~/.agentflow/inbox/<dự-án>/<vai-trò>/<id>.json   tin chờ            (và inbox/<session-id>/)
~/.agentflow/inbox/<địa-chỉ>/delivered/          đã giao
~/.agentflow/inbox/<địa-chỉ>/rejected/           bị từ chối, kèm <tên>.reason
~/.agentflow/outbox/<địa-chỉ>/<id>.json          trả lời gửi tới <địa-chỉ>
~/.agentflow/sessions/<session-id>.json          phiên đang nghe ở địa chỉ nào
```

Một tin: `{"id", "from", "to", "created", "body", "reply_to"}`, ghi ra `<id>.json.tmp` rồi đổi tên.

## Khi có trục trặc

- Terminal không nhận được gì: `/mcp` phải liệt kê `agentflow-inbox` ở trạng thái connected. Mở lại
  với `claude --debug ...` rồi đọc `~/.claude/debug/<session-id>.txt`; server ghi
  `listening on inbox/<địa-chỉ> (active=True)`. `active=False` nghĩa là cờ không tới được server.
- Trên MCP runtime v2, nếu channel không đăng ký được, mở phiên với `MCP_PROTOCOL_NEGOTIATION=legacy`.
- Tin bị chuyển vào `rejected/`: đọc file `.reason` của nó.
