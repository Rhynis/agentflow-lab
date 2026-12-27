// Agentflow UI: Vietnamese and English strings, and the language switch.
"use strict";

// =============================================================== i18n
const I18N = {
  vi:{connecting:"đang kết nối",live:"đang nhận dữ liệu",running:"đang chạy",offline:"mất kết nối",error:"lỗi",
    m_in:"Token vào",m_out:"Token ra",m_cache:"Cache đọc",m_cost:"Chi phí quy đổi",m_sess:"Phiên",
    fit:"Vừa khung",relayout:"Xếp lại",hint_canvas:"Kéo khối để di chuyển, kéo nền để pan, cuộn để zoom",
    tab_control:"Điều khiển",tab_feed:"Hoạt động",tab_follow:"Theo dõi",
    run_title:"Chạy lab",task_ph:"Mô tả task cho planner, coder và reviewer. Để trống thì chạy bài mẫu roman_to_int.",
    run:"Chạy",replay:"Phát lại",runs_ph:"Chọn run cũ để phát lại",quota_note:"Preset dùng claude-cli sẽ trừ vào quota gói Claude của bạn.",
    flow_title:"Luồng",flow_help:"Kéo tay nắm hình thoi ở đầu mũi tên sang khối khác để đổi đích, hoặc bấm vào nó để đổi vòng.",
    flow_reset:"Khôi phục luồng mặc định",flow_saved:"Đã đổi luồng: {k} → {v}",flow_bad:"Không đổi được: {e}",
    sess_title:"Phiên Claude Code và Codex",sess_help:"Mọi phiên Claude Code và Codex trên máy hiện ở khu bên phải, kể cả phiên trong VS Code và implementer chạy headless. Bấm vào một phiên để theo dõi trực tiếp.",
    lab:"Lab",lab_sub:"planner, coder, gate, reviewer",sessions:"Phiên Claude Code và Codex",sessions_sub:"đọc từ ~/.claude/projects và ~/.codex/sessions",models:"Model",
    start:"bắt đầu",end:"kết quả",sandbox:"chạy test",owner:"Bạn",
    planner:"Planner",coder:"Coder",gate:"Gate",reviewer:"Reviewer",
    e_next:"tiếp",e_pass:"pass",e_fail:"fail",e_approve:"approve",e_revise:"sửa",e_start:"vào",
    k_start:"Bắt đầu tại",k_gate_pass:"Test pass thì",k_gate_fail:"Test fail thì",k_rev:"Reviewer yêu cầu sửa thì",
    st_working:"đang làm",st_idle:"chờ lượt mới",st_done:"xong",st_waiting:"chờ bạn cấp quyền",st_error:"lỗi",st_stale:"im lặng",
    win:"Phiên trong {h} giờ",win_days:"Phiên trong {d} ngày",win_all:"Tất cả phiên",win_range:"Khoảng ngày",from:"Từ",to:"Đến",
    st_archived:"đã lưu trữ",fo_active:"Hoạt động",gone_claude:"Claude Code đã xoá transcript: chỉ còn phần tóm tắt.",gone_codex:"Transcript không còn trên đĩa: chỉ còn phần tóm tắt.",
    tab_history:"Lịch sử",h_sessions:"Số phiên",h_tokens:"Token",h_cost:"Chi phí",h_all_projects:"Mọi dự án",h_all_models:"Mọi model",h_range:"Theo ngày: {p}",h_empty:"Kho lưu trữ không có gì trong khoảng này.",h_note:"Token gồm cả ghi và đọc cache. Chi phí là ước tính theo giá API, không phải hoá đơn. Codex chưa tính giá.",
    ret_unset:"Claude Code xoá transcript (~/.claude/projects) cũ hơn {d} ngày mỗi khi khởi động (cleanupPeriodDays chưa đặt). Muốn giữ lâu hơn, đặt \"cleanupPeriodDays\" trong ~/.claude/settings.json, ví dụ 3650. Lịch sử chỉ giữ số liệu của phiên, không giữ nội dung.",
    ret_short:"Claude Code xoá transcript (~/.claude/projects) cũ hơn {d} ngày mỗi khi khởi động (theo cleanupPeriodDays của bạn). Muốn giữ lâu hơn, tăng \"cleanupPeriodDays\" trong ~/.claude/settings.json, ví dụ 3650. Lịch sử chỉ giữ số liệu của phiên, không giữ nội dung.",ret_dismiss:"Ẩn",
    r_pass_to_review:"test pass, chuyển reviewer",r_pass_skip_review:"test pass, kết thúc không review",r_fail_retry:"test fail, về {to} (không gọi reviewer)",
    r_fail_max:"vẫn fail sau {n} lượt, dừng",r_approved:"reviewer approve",r_revise:"reviewer yêu cầu sửa, về {to}",r_revise_max:"vẫn bị yêu cầu sửa sau {n} lượt, dừng",
    f_run:"Bắt đầu run",f_end:"Run kết thúc: {o} sau {i} lượt coder",f_llm:"{m} trả lời trong {s}s, vào {a} ra {b}, kèm {h} tin cũ",
    f_pass:"Test pass",f_fail:"Test fail",f_prompt:"Prompt",f_tool:"Gọi",f_result_err:"Lỗi",f_text:"Trả lời",f_turn:"Xong lượt",f_wait:"Chờ cấp quyền",
    f_dispatch:"giao {l} cho implementer headless",
    follow_empty:"Bấm vào một khối trên bảng để theo dõi trực tiếp.",fo_project:"Dự án",fo_branch:"Nhánh",fo_model:"Model",fo_source:"Nguồn",fo_tokens:"Token",fo_from:"Giao từ",fo_task:"Việc",fo_inbox:"Hộp thư",fo_mode:"Chế độ quyền",fo_role:"Vai / địa chỉ",fo_ctx:"Ngữ cảnh",fo_version:"Claude Code",fo_state:"Trạng thái",c_open:"đang mở",c_ended:"đã đóng",c_stale:"im lặng quá 12 giờ",last_active:"hoạt động cách đây",of:"của",st_ended:"đã đóng",inbox:"hộp thư",in_pending:"chờ",in_delivered:"đã giao",in_rejected:"bị từ chối",
    src_vscode:"VS Code",src_cli:"terminal",src_headless:"headless",
    approved:"approved",gave_up:"bỏ cuộc",turns:"lượt",
    busy:"Đang có một run chạy, đợi xong đã.",pick_run:"Chọn một run trước",
    tab_sessions:"Phiên",search_ph:"Tìm theo dự án, nhánh, model, vai, prompt",f_all:"Tất cả",f_active:"Đang chạy",f_attention:"Cần xem",
    no_sessions:"Không có phiên nào khớp. Mở một phiên Claude Code hoặc Codex, hoặc chạy scripts/simulate_sessions.py.",
    notify:"Báo cho tôi khi một phiên chờ cấp quyền, khi implementer headless xong, và khi run lab xong",
    n_wait:"{s} đang chờ bạn cấp quyền",n_done:"{s} đã xong lượt",n_run:"Run lab xong: {o}",
    replay_s:"Phát lại phiên",export:"Tải bản ghi .md",center:"Tìm trên bảng",stats_tok:"Token theo thời gian",stats_tools:"Công cụ dùng nhiều nhất",
    cost_title:"Chi phí quy đổi theo giá API",cost_total:"Tổng",cost_main:"Phiên chính",cost_subagents:"Subagent",not_priced:"chưa tính giá",cost_codex:"Phiên Codex: chỉ đếm token, chưa tính giá.",
    cost_note:"Ước tính quy đổi theo giá API, không phải hoá đơn của bạn (bảng giá ngày {d})",cost_stale:"bảng giá đã cũ hơn 60 ngày, cần kiểm tra lại",cost_unpriced:"+ {n} token chưa có giá",cost_assumed:"Có lượt ghi cache không rõ TTL: đã giả định 1 giờ (phiên chính), 5 phút (subagent).",
    k_input:"Token vào",k_cache_write_5m:"Ghi cache 5 phút",k_cache_write_1h:"Ghi cache 1 giờ",k_cache_read:"Đọc cache",k_output:"Token ra",k_web_search:"Web search",
    errors:"lỗi",agent:"Agent",src_codex_vscode:"VS Code",src_codex_cli:"terminal",src_codex_exec:"headless"},
  en:{connecting:"connecting",live:"live",running:"running",offline:"disconnected",error:"error",
    m_in:"Tokens in",m_out:"Tokens out",m_cache:"Cache read",m_cost:"Est. cost",m_sess:"Sessions",
    fit:"Fit",relayout:"Re-layout",hint_canvas:"Drag boxes to move, drag background to pan, scroll to zoom",
    tab_control:"Control",tab_feed:"Activity",tab_follow:"Follow",
    run_title:"Run the lab",task_ph:"Describe a task for the planner, coder and reviewer. Leave empty to run the roman_to_int sample.",
    run:"Run",replay:"Replay",runs_ph:"Pick a past run to replay",quota_note:"Presets using claude-cli count against your Claude plan quota.",
    flow_title:"Flow",flow_help:"Drag the diamond handle at an arrow's head onto another box to change where it goes, or click it to cycle.",
    flow_reset:"Restore default flow",flow_saved:"Flow changed: {k} → {v}",flow_bad:"Couldn't change it: {e}",
    sess_title:"Claude Code and Codex sessions",sess_help:"Every Claude Code and Codex session on this machine shows up on the right, including VS Code sessions and headless implementers. Click one to follow it live.",
    lab:"Lab",lab_sub:"planner, coder, gate, reviewer",sessions:"Claude Code and Codex sessions",sessions_sub:"read from ~/.claude/projects and ~/.codex/sessions",models:"Models",
    start:"start",end:"result",sandbox:"run tests",owner:"You",
    planner:"Planner",coder:"Coder",gate:"Gate",reviewer:"Reviewer",
    e_next:"next",e_pass:"pass",e_fail:"fail",e_approve:"approve",e_revise:"revise",e_start:"in",
    k_start:"Start at",k_gate_pass:"When tests pass",k_gate_fail:"When tests fail",k_rev:"When the reviewer asks for changes",
    st_working:"working",st_idle:"waiting for a new turn",st_done:"done",st_waiting:"needs your permission",st_error:"error",st_stale:"quiet",
    win:"Sessions from the last {h} h",win_days:"Sessions from the last {d} d",win_all:"All sessions",win_range:"Date range",from:"From",to:"To",
    st_archived:"archived",fo_active:"Active",gone_claude:"transcript deleted by Claude Code",gone_codex:"transcript no longer on disk",
    tab_history:"History",h_sessions:"Sessions",h_tokens:"Tokens",h_cost:"Cost",h_all_projects:"All projects",h_all_models:"All models",h_range:"Per day: {p}",h_empty:"The archive has nothing in this period.",h_note:"Tokens include cache writes and reads. Cost is an estimate at list price, not your bill. Codex is not priced.",
    ret_unset:"Claude Code deletes transcripts (~/.claude/projects) older than {d} days when it starts (cleanupPeriodDays is not set). To keep them longer, set \"cleanupPeriodDays\" in ~/.claude/settings.json, for example 3650. The history keeps each session's numbers, not its messages.",
    ret_short:"Claude Code deletes transcripts (~/.claude/projects) older than {d} days when it starts (your cleanupPeriodDays). To keep them longer, raise \"cleanupPeriodDays\" in ~/.claude/settings.json, for example 3650. The history keeps each session's numbers, not its messages.",ret_dismiss:"Dismiss",
    r_pass_to_review:"tests passed, on to the reviewer",r_pass_skip_review:"tests passed, finishing without review",r_fail_retry:"tests failed, back to {to} (reviewer not called)",
    r_fail_max:"still failing after {n} attempts, stopping",r_approved:"reviewer approved",r_revise:"reviewer asked for changes, back to {to}",r_revise_max:"still asked to revise after {n} attempts, stopping",
    f_run:"Run started",f_end:"Run finished: {o} after {i} coder attempts",f_llm:"{m} answered in {s}s, in {a} out {b}, with {h} earlier messages",
    f_pass:"Tests passed",f_fail:"Tests failed",f_prompt:"Prompt",f_tool:"Calls",f_result_err:"Error",f_text:"Reply",f_turn:"Turn finished",f_wait:"Waiting for permission",
    f_dispatch:"handed {l} to a headless implementer",
    follow_empty:"Click a box on the board to follow it live.",fo_project:"Project",fo_branch:"Branch",fo_model:"Model",fo_source:"Source",fo_tokens:"Tokens",fo_from:"Dispatched by",fo_task:"Task",fo_inbox:"Inbox",fo_mode:"Permission mode",fo_role:"Role / address",fo_ctx:"Context",fo_version:"Claude Code",fo_state:"State",c_open:"open",c_ended:"ended",c_stale:"quiet for over 12 h",last_active:"last active",of:"of",st_ended:"ended",inbox:"inbox",in_pending:"pending",in_delivered:"delivered",in_rejected:"rejected",
    src_vscode:"VS Code",src_cli:"terminal",src_headless:"headless",
    approved:"approved",gave_up:"gave up",turns:"turns",
    busy:"A run is already in progress.",pick_run:"Pick a run first",
    tab_sessions:"Sessions",search_ph:"Search project, branch, model, role, prompt",f_all:"All",f_active:"Active",f_attention:"Needs attention",
    no_sessions:"No sessions match. Open a Claude Code or Codex session, or run scripts/simulate_sessions.py.",
    notify:"Notify me when a session needs permission, a headless implementer finishes, or a lab run ends",
    n_wait:"{s} needs your permission",n_done:"{s} finished its turn",n_run:"Lab run finished: {o}",
    replay_s:"Replay session",export:"Download transcript .md",center:"Find on board",stats_tok:"Tokens over time",stats_tools:"Most used tools",
    cost_title:"API-equivalent cost",cost_total:"Total",cost_main:"Main",cost_subagents:"Subagents",not_priced:"not priced",cost_codex:"Codex session: tokens only, not priced.",
    cost_note:"API-equivalent estimate, not your bill (prices checked {d})",cost_stale:"prices are over 60 days old, check them",cost_unpriced:"+ {n} unpriced tokens",cost_assumed:"Some cache writes had no TTL: priced as 1 h (main) or 5 min (subagents).",
    k_input:"Input",k_cache_write_5m:"5m cache write",k_cache_write_1h:"1h cache write",k_cache_read:"Cache read",k_output:"Output",k_web_search:"Web search",
    errors:"errors",agent:"Agent",src_codex_vscode:"VS Code",src_codex_cli:"terminal",src_codex_exec:"headless"}
};
let lang = (()=>{ try { return localStorage.getItem("agentflow.lang") || "vi"; } catch { return "vi"; } })();
const t = (k, p={}) => (I18N[lang][k] ?? I18N.vi[k] ?? k).replace(/\{(\w+)\}/g, (_,x) => p[x] ?? "");
function applyLang(){
  document.documentElement.lang = lang;
  document.querySelectorAll("[data-t]").forEach(el => el.textContent = t(el.dataset.t));
  document.querySelectorAll("[data-tp]").forEach(el => el.placeholder = t(el.dataset.tp));
  document.querySelectorAll(".lang button").forEach(b => b.classList.toggle("on", b.dataset.lang===lang));
  fillWindowSelect(); drawRegions(); renderFlowList(); loadPresets(); loadRuns();
  refreshSessionVisibility(); renderRetention(); paintDaily();
  for (const n of nodes.values()) renderBox(n);
  for (const e of edges.values()) drawEdge(e);
  if (followId) renderFollow(true);
  setLamp(lampState); queueList(); priceNote(); costTotal();
}
document.querySelectorAll(".lang button").forEach(b => b.onclick = () => { lang=b.dataset.lang; try{localStorage.setItem("agentflow.lang",lang);}catch{} applyLang(); });
