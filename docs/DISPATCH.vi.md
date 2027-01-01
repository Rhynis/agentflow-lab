# Cho planner tự giao việc cho implementer (headless)

Cách làm phổ biến: phiên planner viết handoff, bạn mở phiên implementer rồi dán
`Read <handoff> and follow it exactly.`, chờ xong lại dán report về cho planner.
`scripts/dispatch.py` làm thay bước chuyển lời đó. Quyền merge vẫn ở bạn.

## 1. Thử tay một lần trước

```bash
cd ~/code/acme-api
git worktree add .worktrees/issue-42 -b fix-issue-42 origin/main   # chỗ làm riêng của implementer
D=~/agentflow-lab/scripts/dispatch.py
H=../handoffs/handoff-42.txt
python $D $H --cwd .worktrees/issue-42 --dry-run   # in lệnh claude sẽ chạy
python $D $H --cwd .worktrees/issue-42 --detach    # chạy nền, in report_path ngay
python $D --status <report_path>                   # tiến độ, xong thì in report đầy đủ
```

### Implementer được làm ở đâu

`--cwd` (mặc định: thư mục hiện tại) được kiểm tra trước khi chạy bất cứ thứ gì, kể cả khi `--dry-run` hay `--resume`.
Bị từ chối khi nó:

1. là **checkout chính** của repo, hoặc thư mục bất kỳ bên trong;
2. đang ở nhánh `main`, hoặc nhánh mặc định mà `origin/HEAD` trỏ tới;
3. có khoảng trắng trong đường dẫn;
4. thuộc một repo mà git không đọc được (ví dụ worktree có repo đã bị chuyển chỗ).

Khi từ chối, script thoát mã 1, không chạy `claude`, không ghi file lock, và in
`{"status": "refused", "is_error": true, "result": "<lý do>", …}`. Trừ khi dry run, nội dung đó cũng được ghi vào report.

Repo không dùng worktree thì thêm `--allow-main-checkout` để bỏ qua mục 1, 2 và 4, không bao giờ bỏ mục 3. Mặc định tắt,
và khi dùng thì report ghi `"allow_main_checkout": true`. Thư mục không thuộc repo git nào thì được chấp nhận.

Lần chạy đầu chép `scripts/dispatch.defaults.json` thành `scripts/dispatch.config.json` (không commit): model, effort, thời gian tối đa, danh sách lệnh được phép và bị
cấm. Sửa cho khớp repo của bạn, ví dụ thêm `"Bash(make eval:*)"` nếu handoff yêu cầu implementer chạy eval.

## 2. Dặn planner

Dán đoạn hướng dẫn tiếng Anh trong [DISPATCH.md](DISPATCH.md#2-tell-the-planner-about-it) vào phần planner của
WORKFLOW.md (hoặc CLAUDE.md, AGENTS.md). Rồi cho phép planner chạy script mà không hỏi mỗi lần, trong
`.claude/settings.local.json` của repo:

```json
{ "permissions": { "allow": ["Bash(python ~/agentflow-lab/scripts/dispatch.py:*)"] } }
```

Phải dùng `--detach` vì tool Bash của Claude Code có giới hạn thời gian mỗi lệnh, còn implementer có thể chạy lâu hơn nhiều.

## 3. Implementer được làm gì

- `--permission-mode acceptEdits`: sửa file trong repo không cần duyệt.
- `--permission-prompts none`: thứ gì lẽ ra phải hỏi sẽ **tự bị từ chối**, không treo chờ.
- `--allowedTools …`: danh sách `allow`, cộng với những gì `.claude/settings*.json` của repo đã cho phép.
- `--disallowedTools …`: `gh pr merge`, force push, `reset --hard`, `git clean`, `rm -rf`, `sudo`, xoá worktree
  hay nhánh. Danh sách này thắng mọi thứ khác.

Mọi lần bị từ chối nằm trong `permission_denials` của report để planner biết.

### Địa chỉ hộp thư của job

Mỗi job nhận `AGENTFLOW_ROLE=job-<tên hand-off>` và `AGENTFLOW_HEADLESS=1` trong môi trường, bất kể vai trò
của phiên đã dispatch. `handoff-89.txt` trong `agentflow-lab` nghe ở `agentflow-lab/job-handoff-89`; lượt
sửa với `handoff-89-fix.txt` ở `agentflow-lab/job-handoff-89-fix`. Report có trường `role`, `--dry-run`
cũng in ra. Tin gửi tới `<dự-án>/implementer` hay một vai trò tương tác khác không bao giờ tới job: dùng
địa chỉ job hoặc session id của nó ([INBOX.vi.md](INBOX.vi.md#địa-chỉ)).

## 4. Cho phiên khác xin mở job

Một phiên khác (ví dụ chat claude.ai) có thể xin máy Mac mở một implementer headless. **Yêu cầu không bao giờ tự chạy
việc**: chủ repo duyệt, trong terminal hoặc trong [hộp thoại](#hộp-thoại-duyệt) (phải tự bật), không có chế độ tự
duyệt.

### Vì sao có cổng duyệt

[#90](https://github.com/Rhynis/agentflow-lab/issues/90) tóm tắt nghiên cứu mà người viết issue đọc ngày 2026-12-31
(chưa đọc lại khi viết đoạn này): chữ được đọc như dữ liệu vẫn có thể bị làm theo như lệnh, job không người trông làm
xong trước khi ai kịp xem, chỗ agent chuyển việc cho agent là điểm yếu, và các bộ lọc chống injection đã bị vượt qua.
Vì vậy tin nhắn chỉ là thông tin, không bao giờ là sự cho phép ([ADR 6](adr/0006-agent-inbox.md)), và mỗi job cần một
người đồng ý. Đường dẫn các nguồn: [bản tiếng Anh](DISPATCH.md#why-there-is-a-gate).

### Bật tính năng: file policy

Policy, các yêu cầu và audit log nằm trong một thư mục riêng, không nằm trong `~/.agentflow` (thư mục mà chat có thể
được cấp):

- macOS: `~/Library/Application Support/agentflow-private`
- hệ khác: `$XDG_CONFIG_HOME/agentflow-private`, hoặc `~/.config/agentflow-private`
- `AGENTFLOW_PRIVATE_HOME` (đường dẫn tuyệt đối) thay cho cả hai. Đặt giống nhau cho `dispatch_requests.py` và
  dashboard.

**Không bao giờ mount thư mục này, hay thư mục chứa nó, vào máy ảo của desktop app, cũng không kết nối cho chat.**
`list` tạo thư mục với mode 0700. Không có `dispatch-policy.json` trong đó thì tính năng tắt. File phải là file thường,
thuộc về bạn, mode 0600. Tính năng cũng tắt và báo lỗi khi thư mục mở cho người dùng khác, hoặc nằm trong
`AGENTFLOW_HOME`, `~/.agentflow`, bản checkout agentflow-lab đang chạy script (chạy từ một linked worktree thì tính cả
worktree đó và checkout chính), hay một thư mục handoff hoặc repo dự án ghi trong policy.

```bash
python scripts/dispatch_requests.py list   # tạo thư mục
P="$HOME/Library/Application Support/agentflow-private"
"${EDITOR:-vi}" "$P/dispatch-policy.json"  # theo ví dụ trong bản tiếng Anh, với đường dẫn của bạn
chmod 600 "$P/dispatch-policy.json"
```

Ví dụ và các khoá: [bản tiếng Anh](DISPATCH.md#turn-it-on-the-policy).

### Gửi và quyết định

Yêu cầu là một tin gửi tới `<project>/dispatch` (`<project>` là một khoá trong `projects`), nội dung JSON gồm
`handoff`, `branch`, `worktree` và tuỳ chọn `timeout_min`; thêm trường khác là bị từ chối.

```bash
python3 scripts/agent_send.py --from claude-ai --to agentflow-lab/dispatch \
  '{"handoff": "/Users/you/.../handoffs/handoff-91.txt", "branch": "docs-typo", "worktree": "typo", "timeout_min": 30}'
python scripts/dispatch_requests.py list          # đọc yêu cầu mới, hiện các yêu cầu đang chờ; không chạy gì
python scripts/dispatch_requests.py approve <id>  # hiện yêu cầu, bắt gõ lại id
python scripts/dispatch_requests.py deny <id> --reason "chưa phải lúc"
```

Yêu cầu được đọc bởi `list` và bởi [watcher](#watcher-thông-báo-hộp-thoại-trả-lời-khi-job-xong). Cả hai chép từng yêu
cầu từ hộp thư vào thư mục riêng, và việc quyết định diễn ra ở đó. Gõ lại id là đủ để xác nhận: đường dẫn handoff được
hiện ra cùng, không phải gõ. Tab Điều khiển của dashboard chỉ để xem, không có nút bấm.

`<project>/dispatch` là địa chỉ dành riêng: hook, channel và socket bridge không bao giờ đưa tin của nó cho phiên nào,
viết hoa hay thường đều vậy. Chỉ `list` và watcher đọc.

Yêu cầu không qua kiểm tra bị chuyển vào `inbox/<project>/dispatch/rejected/` kèm file `.reason`. Đường dẫn handoff
được giải symlink rồi mới xét có nằm trong thư mục cho phép không. Nội dung handoff được băm sha256; đổi trước lúc
duyệt thì yêu cầu bị từ chối.

Khi duyệt: `git fetch origin`, tạo `<repo>/.worktrees/<worktree>` trên nhánh mới từ `origin/main` (nhánh hoặc thư mục
đã có thì từ chối), tạo `.venv` và cài requirements nếu có, rồi gọi
`dispatch.py <handoff> --cwd <worktree> --detach` (thêm `--timeout-min` khi yêu cầu có `timeout_min`). Không bao giờ
thêm `--allow`. Job đọc bản sao handoff chụp lúc duyệt, nằm trong `dispatch-requests/handoffs/<id>/` của thư mục riêng;
report nằm cạnh nó.

Người gửi nhận trả lời trong `~/.agentflow/outbox/<người gửi>/`: `started` kèm đường dẫn report, hoặc `rejected`,
`denied`, `failed` kèm lý do. Chat không mở được đường dẫn đó vì nó nằm trong thư mục riêng. Job đã chạy thì có
[trả lời lần hai](#watcher-thông-báo-hộp-thoại-trả-lời-khi-job-xong) khi xong.

`dispatch-requests/audit.jsonl` trong thư mục riêng ghi từng yêu cầu, quyết định (giờ, tài khoản hệ điều hành, nơi quyết
định: `"terminal": "interactive"` hoặc `"via": "dialog"`; không ghi tên tự xưng) và job.

### Watcher: thông báo, hộp thoại, trả lời khi job xong

`python3 scripts/inbox_bridge.py --watch` ([INBOX.vi.md](INBOX.vi.md)) làm thêm các việc này, khi có policy:

- **Đọc yêu cầu mới**, giống `list`. Yêu cầu được kiểm tra ngay lúc tới, nên yêu cầu tới khi đã chạm trần thì bị từ chối
  ngay lúc đó.
- **Thông báo cho bạn** mỗi yêu cầu mới đang chờ: người gửi, dự án và id yêu cầu, không gì khác, mỗi yêu cầu một lần. Đó
  là thông báo macOS như thông báo hộp thư, cần cùng [thiết lập một lần](INBOX.vi.md#thông-báo). `--no-notify` để tắt.
- **Hiện [hộp thoại](#hộp-thoại-duyệt)** khi policy yêu cầu.
- **Trả lời người gửi khi job xong**: một tin `status: finished`, `exit_status` (đúng của `dispatch.py`: 1 khi report ghi
  `is_error`, còn lại 0), `report_path`, và `pr_url` khi dòng `PR:` của report, hoặc địa chỉ PR duy nhất trong đó, cho
  biết. Tin này [đánh thức phiên đã gửi](INBOX.vi.md#câu-trả-lời-đánh-thức-phiên-đã-gửi). Job duyệt ở terminal cũng được
  trả lời. Watcher không chạy thì trả lời được gửi ở lần chạy sau. Job chết mà không ghi report thì không có trả lời lần
  hai: xem bằng `list --all`.

Cập nhật xong thì khởi động lại watcher đang chạy.

### Hộp thoại duyệt

Mặc định tắt. Trong `dispatch-policy.json`:

```json
"approve_dialog": true,
"approve_dialog_timeout_min": 10
```

Chỉ `true` mới bật. Số phút (mặc định 10, tối đa 1440) là thời gian hộp thoại hiện; số không dùng được thì hộp thoại
tắt. Hộp thoại hiện người gửi, dự án, nhánh, tên file handoff và 12 ký tự đầu của sha256, với hai nút **Deny** (mặc định,
cũng là phím Esc) và **Approve**. Nó không hiện nội dung handoff: đọc file trước khi duyệt.

- Bấm nút làm đúng việc của `approve` hoặc `deny`, qua cùng các kiểm tra, kể cả hash của handoff. Deny ở đây không gửi lý
  do.
- Hết giờ không trả lời, có lỗi, hoặc không có phiên đồ hoạ: yêu cầu vẫn đang chờ, lý do được ghi log, và bạn quyết định
  ở terminal. Mỗi yêu cầu chỉ hiện hộp thoại một lần, kể cả sau khi khởi động lại.
- Mỗi lúc một hộp thoại, watcher vẫn giao tin trong khi chờ. Sau **Approve**, hộp thoại kế tiếp chờ tới khi job đã chạy.
  Nếu bấm xong mà bị từ chối (ví dụ chạm trần) thì watcher chỉ ghi log.
- Tắt watcher khi hộp thoại còn hiện thì bấm vào nó không có tác dụng.
- Watcher phải chạy trong phiên đồ hoạ bạn đang đăng nhập (terminal, `nohup` từ terminal, hoặc LaunchAgent, không phải
  LaunchDaemon) và bằng **Python 3.11 trở lên**: job bạn duyệt được khởi động bằng python đó và thừa hưởng biến môi
  trường của watcher (`PATH`, `ANTHROPIC_API_KEY`).
- Cửa sổ do `/usr/bin/osascript` tạo (`display dialog`, không điều khiển app nào khác). macOS hiện nó dưới tên nào
  (osascript, Script Editor hay System Events), nó có nổi lên trên cùng không, và có cần cấp quyền một lần không:
  **chưa xác nhận** trên Mac.
- Tiến trình nào qua được bộ lọc người gửi đều làm hộp thoại hiện lên được, mỗi yêu cầu hợp lệ một lần.

### Cổng duyệt không làm được gì

- Terminal và việc gõ lại id chặn được nhầm lẫn và việc một phiên khác lạm dụng tuỳ tiện. Chúng **không** chặn được
  một tiến trình quyết tâm chạy dưới cùng tài khoản của bạn: nó có thể giả terminal, gọi thẳng hàm Python, hoặc sửa
  file. Tool Bash của một phiên Claude Code được cho là không có terminal nên planner không duyệt được; chưa đo.
- Hộp thoại cần một cú bấm, nhưng **tiến trình có quyền Accessibility bấm được nút đó**. Kiểm tra app nào đang có quyền
  này (System Settings → Privacy & Security → Accessibility) trước khi bật hộp thoại. Watcher chỉ nhận câu trả lời từ
  tiến trình `osascript` do nó khởi động, không bao giờ từ file hay tin nhắn.
- Tên người gửi là tự khai (`agent_send.py --from`). `senders` là bộ lọc, không phải xác thực.
- Thư mục riêng chặn được chat chỉ có các thư mục chia sẻ, không chặn được tài khoản của bạn. Mọi tiến trình chạy dưới
  tên bạn, kể cả job headless hay phiên được phép ghi ngoài thư mục của nó, đều sửa được policy, yêu cầu đang chờ, bản
  sao handoff trước khi job đọc, và audit log (code chỉ ghi nối thêm, không có gì bảo vệ). Đọc kỹ những gì `approve`
  hiện ra.
- Chat ghi được vào bản checkout agentflow-lab đã kết nối thì sửa được script bạn chạy để duyệt, và
  `scripts/dispatch.config.json` mà job tuân theo. Khi chat dùng tool MCP của #89 thì không cần mount cả `~/.agentflow`
  nữa: tối đa chỉ `inbox/` và `outbox/` ([INBOX.vi.md](INBOX.vi.md)).
- Hash chỉ cho biết handoff không đổi, không cho biết nó an toàn: đọc nó trước khi duyệt.

### Giới hạn

- Chỉ chạy tại máy, chỉ Mac. Việc trên cloud có
  [API `/fire` của routines](https://platform.claude.com/docs/en/api/claude-code/routines-fire): theo #90, mỗi lần gọi
  là một phiên cloud mới, token riêng cho từng routine, 30 lần/giờ mỗi routine, không đọc được file trên Mac. Ở đây
  không làm.
- Job dùng tài khoản Claude của bạn. Đăng nhập hết hạn trong khoảng 2027-01-05 đến 2027-01-08
  ([ADR 9](adr/0009-cross-session-messaging.md)). `claude -p` dùng `ANTHROPIC_API_KEY` nếu biến này được đặt, và job
  thừa hưởng biến môi trường của terminal bạn duyệt, hoặc của watcher nếu duyệt bằng hộp thoại. Planner đã thấy `apiKeySource: none` ngày 2026-12-31 trong sự kiện
  init của các lần chạy `claude -p` trên Mac của chủ repo.
- `max_concurrent` chỉ đếm job mở theo cách này; job được tính đến khi có report hoặc quá timeout 5 phút (`timeout_min` của yêu cầu, không có thì `max_timeout_min`). `daily_cap`
  đếm số lần duyệt trong ngày (giờ máy).
- Job lỗi vẫn để lại nhánh và worktree đã tạo.
- Phiên có vai `dispatch` không nhận được gì ở `<project>/dispatch`; gửi theo session id của nó vẫn tới.

## Giới hạn

- Mỗi lần dispatch là một phiên mới, dùng chung quota gói Claude với các phiên khác.
- `--status` chỉ đọc file: planner phải tự hỏi lại, không được báo khi implementer xong.
- Report chỉ đáng tin bằng implementer viết nó. Planner vẫn phải tự kiểm tra lại.
