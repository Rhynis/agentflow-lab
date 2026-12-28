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

## Giới hạn

- Mỗi lần dispatch là một phiên mới, dùng chung quota gói Claude với các phiên khác.
- `--status` chỉ đọc file: planner phải tự hỏi lại, không được báo khi implementer xong.
- Report chỉ đáng tin bằng implementer viết nó. Planner vẫn phải tự kiểm tra lại.
