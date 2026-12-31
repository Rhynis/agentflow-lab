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

## 4. Cho phiên khác xin mở job

Một phiên khác (ví dụ chat claude.ai) có thể xin máy Mac mở một implementer headless. **Yêu cầu không bao giờ tự chạy
việc**: chủ repo duyệt trong terminal, không có chế độ tự duyệt.

### Vì sao có cổng duyệt

[#90](https://github.com/Rhynis/agentflow-lab/issues/90) tóm tắt nghiên cứu mà người viết issue đọc ngày 2026-12-31
(chưa đọc lại khi viết đoạn này): chữ được đọc như dữ liệu vẫn có thể bị làm theo như lệnh, job không người trông làm
xong trước khi ai kịp xem, chỗ agent chuyển việc cho agent là điểm yếu, và các bộ lọc chống injection đã bị vượt qua.
Vì vậy tin nhắn chỉ là thông tin, không bao giờ là sự cho phép ([ADR 6](adr/0006-agent-inbox.md)), và mỗi job cần một
người đồng ý. Đường dẫn các nguồn: [bản tiếng Anh](DISPATCH.md#why-there-is-a-gate).

### Bật tính năng: file policy

Không có `~/.agentflow/dispatch-policy.json` thì tính năng tắt. File phải là file thường, thuộc về bạn, mode 0600
(`chmod 600`); khác đi thì tính năng tắt và báo lỗi. Ví dụ và các khoá:
[bản tiếng Anh](DISPATCH.md#turn-it-on-the-policy).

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

Không có gì tự đọc yêu cầu và không có thông báo: bạn phải chạy `list`. Tab Điều khiển của dashboard chỉ để xem, không
có nút bấm.

Yêu cầu không qua kiểm tra bị chuyển vào `inbox/<project>/dispatch/rejected/` kèm file `.reason`. Đường dẫn handoff
được giải symlink rồi mới xét có nằm trong thư mục cho phép không. Nội dung handoff được băm sha256; đổi trước lúc
duyệt thì yêu cầu bị từ chối.

Khi duyệt: `git fetch origin`, tạo `<repo>/.worktrees/<worktree>` trên nhánh mới từ `origin/main` (nhánh hoặc thư mục
đã có thì từ chối), tạo `.venv` và cài requirements nếu có, rồi gọi
`dispatch.py <handoff> --cwd <worktree> --detach` (thêm `--timeout-min` khi yêu cầu có `timeout_min`). Không bao giờ
thêm `--allow`. Job đọc bản sao handoff chụp lúc duyệt, nằm trong `~/.agentflow/dispatch-requests/handoffs/<id>/`.

Người gửi nhận trả lời trong `~/.agentflow/outbox/<người gửi>/`: `started` kèm đường dẫn report, hoặc `rejected`,
`denied`, `failed` kèm lý do. Job xong không có trả lời lần hai.
`~/.agentflow/dispatch-requests/audit.jsonl` ghi từng yêu cầu, quyết định (giờ, tài khoản hệ điều hành, từ terminal
tương tác; không ghi tên tự xưng) và job.

### Cổng duyệt không làm được gì

- Terminal và việc gõ lại id chặn được nhầm lẫn và việc một phiên khác lạm dụng tuỳ tiện. Chúng **không** chặn được
  một tiến trình quyết tâm chạy dưới cùng tài khoản của bạn: nó có thể giả terminal, gọi thẳng hàm Python, hoặc sửa
  file. Tool Bash của một phiên Claude Code được cho là không có terminal nên planner không duyệt được; chưa đo.
- Tên người gửi là tự khai (`agent_send.py --from`). `senders` là bộ lọc, không phải xác thực.
- Thứ gì ghi được vào `~/.agentflow` thì sửa được policy, yêu cầu đang chờ, bản sao handoff trước khi job đọc, và cả
  audit log. Trong đó có chat claude.ai đã kết nối thư mục `~/.agentflow` như [INBOX.vi.md](INBOX.vi.md) mô tả.
- Hash chỉ cho biết handoff không đổi, không cho biết nó an toàn: đọc nó trước khi duyệt.

### Giới hạn

- Chỉ chạy tại máy, chỉ Mac. Việc trên cloud có
  [API `/fire` của routines](https://platform.claude.com/docs/en/api/claude-code/routines-fire): theo #90, mỗi lần gọi
  là một phiên cloud mới, token riêng cho từng routine, 30 lần/giờ mỗi routine, không đọc được file trên Mac. Ở đây
  không làm.
- Job dùng tài khoản Claude của bạn. Đăng nhập hết hạn trong khoảng 2027-01-05 đến 2027-01-08
  ([ADR 9](adr/0009-cross-session-messaging.md)). `claude -p` dùng `ANTHROPIC_API_KEY` nếu biến này được đặt, và job
  thừa hưởng biến môi trường của terminal bạn duyệt. #90 cho biết `apiKeySource: none` trên máy chủ repo; chưa kiểm
  tra lại.
- `max_concurrent` chỉ đếm job mở theo cách này; job được tính đến khi có report hoặc quá timeout 5 phút (`timeout_min` của yêu cầu, không có thì `max_timeout_min`). `daily_cap`
  đếm số lần duyệt trong ngày (giờ máy).
- Job lỗi vẫn để lại nhánh và worktree đã tạo.
- Đừng đặt phiên nào có vai `dispatch`: nó sẽ nhận các yêu cầu như tin thường.

## Giới hạn

- Mỗi lần dispatch là một phiên mới, dùng chung quota gói Claude với các phiên khác.
- `--status` chỉ đọc file: planner phải tự hỏi lại, không được báo khi implementer xong.
- Report chỉ đáng tin bằng implementer viết nó. Planner vẫn phải tự kiểm tra lại.
