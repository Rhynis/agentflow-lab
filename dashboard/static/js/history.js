// Agentflow UI: the time window, sessions from the history archive, the per-day chart and the retention note.
"use strict";

// =============================================================== time window
const WINDOWS=["1","6","24","168","720","all","range"]; // hours, everything, or two dates
const DEFAULT_WINDOW="6";
// A saved value that is no longer offered (2, 12) becomes the smallest offered window that covers it.
function validWindow(v){ if (WINDOWS.includes(v)) return v; return +v>0 ? WINDOWS.find(w=>+w>=+v)||"all" : DEFAULT_WINDOW; }
let windowSel=(()=>{ try{ return validWindow(localStorage.getItem("agentflow.win")); }catch{ return DEFAULT_WINDOW; } })();
function dayStart(value,plus=0){ const d=new Date(value+"T00:00:00"); d.setDate(d.getDate()+plus); return Math.max(0,d.getTime()/1000); }
// [since, until] in Unix seconds; until is null when the period has no end.
function period(){
  if (windowSel==="all") return [0,null];
  if (windowSel!=="range") return [Date.now()/1000-windowSel*3600,null];
  const from=$("#from").value, to=$("#to").value;
  return [from?dayStart(from):0, to?dayStart(to,1)-1:null];
}
function inWindow(s,status){
  const [since,until]=period();
  if (windowSel==="range") return (s.last_ts||0)>=since && (until==null||(s.first_ts||0)<=until);
  return (s.last_ts||0)>=since || status==="working";
}
function winLabel(w){ return w==="all"?t("win_all"):w==="range"?t("win_range"):+w>24?t("win_days",{d:w/24}):t("win",{h:w}); }
function fillWindowSelect(){
  $("#window").innerHTML=WINDOWS.map(w=>`<option value="${w}" ${w===windowSel?"selected":""}>${esc(winLabel(w))}</option>`).join("");
  $("#range").hidden=windowSel!=="range";
}
function periodChanged(){ refreshSessionVisibility(); queueList(); loadHistory(); renderDaily(); }
function setWindow(w){ windowSel=w; try{localStorage.setItem("agentflow.win",w);}catch{} fillWindowSelect(); periodChanged(); }
$("#window").onchange = e => setWindow(e.target.value);
$("#from").onchange = $("#to").onchange = periodChanged;

// =============================================================== archived sessions (docs/SESSIONS.md)
let historyAsk=0;
async function loadHistory(){
  const ask=++historyAsk, [since,until]=period();
  let rows;
  try{ const r=await fetch(`/api/history?since=${since}`+(until==null?"":`&until=${until}`)); if(!r.ok) return; rows=await r.json(); }catch{ return; }
  if (ask!==historyAsk) return; // another period was chosen meanwhile
  batching=true; // hundreds of boxes: lay them out once, at the end
  for (const s of rows){ const shown=sessData.get("cc:"+s.id); if (!shown||shown.archived) sessionNode(s); }
  batching=false;
  refreshSessionVisibility(); queueList();
}

// =============================================================== per day chart: one measure at a time
let daily=null, metric="sessions", dailyAsk=0;
const MEASURES={sessions:d=>d.sessions, tokens:d=>d.tokens, cost:d=>d.cost_usd};
const shortPeriod=()=>+windowSel<168; // the chart shows 30 days then: a few hours make no per-day picture
async function renderDaily(){
  if (!$("#pane-history").classList.contains("on")) return;
  const ask=++dailyAsk; let [since,until]=period();
  if (shortPeriod()) since=Date.now()/1000-720*3600;
  const q=new URLSearchParams({since});
  if (until!=null) q.set("until",until);
  for (const k of ["project","model"]) if ($("#h-"+k).value) q.set(k,$("#h-"+k).value);
  let data;
  try{ const r=await fetch("/api/history/daily?"+q); if(!r.ok) return; data=await r.json(); }catch{ return; }
  if (ask!==dailyAsk) return;
  daily=data; paintDaily();
}
function fillChoice(id,all,values){
  const el=$(id), chosen=el.value;
  el.innerHTML=[["",t(all)],...values.map(v=>[v,id==="#h-model"?shortModel(v):v])].map(([v,l])=>`<option value="${esc(v)}">${esc(l)}</option>`).join("");
  el.value=values.includes(chosen)?chosen:"";
}
function paintDaily(){
  if (!daily) return;
  fillChoice("#h-project","h_all_projects",daily.projects); fillChoice("#h-model","h_all_models",daily.models);
  $("#h-range").textContent=t("h_range",{p:shortPeriod()?winLabel("720"):winLabel(windowSel)});
  const value=MEASURES[metric], max=Math.max(0,...daily.days.map(d=>value(d)||0))||1;
  const text=v=>metric==="cost"?money(v):metric==="tokens"?fmtk(v):fmt(v);
  $("#daily").innerHTML = daily.days.length ? daily.days.map(d=>{ const v=value(d);
    return `<div class="day" title="${esc(d.day+": "+(metric==="cost"?money(v):fmt(v)))}"><span class="hint">${esc(d.day)}</span><div>${v?`<i style="width:${Math.max(1,v/max*100)}%"></i>`:""}</div><b>${esc(text(v))}</b></div>`; }).join("")
    : `<div class="empty">${esc(t("h_empty"))}</div>`;
}
$("#h-project").onchange = $("#h-model").onchange = renderDaily;
document.querySelectorAll(".chip[data-m]").forEach(c=>c.onclick=()=>{ metric=c.dataset.m; document.querySelectorAll(".chip[data-m]").forEach(x=>x.classList.toggle("on",x===c)); paintDaily(); });
document.querySelector('.tabs button[data-pane="history"]').addEventListener("click", renderDaily);

// =============================================================== retention note: Claude Code deletes old transcripts
let retention=null;
// dismissed for these values only
const retentionKey=()=>[retention.days??"unset", ...(retention.managed?["managed"]:[]), ...retention.projects.map(p=>`${p.project}=${p.days}`)].join("|");
function retentionText(){
  const {days,managed,projects}=retention, d=days??retention.default;
  if (managed) return [t("ret_managed",{d}), t("ret_history")].join(" ");
  const list=projects.map(p=>`${p.project} (${p.days})`).join(", ");
  return [t(days==null?"ret_unset":"ret_short",{d}), t("ret_desktop"), t("ret_override"), list&&t("ret_projects",{list}),
    d<=retention.default&&t(days==null?"ret_set":"ret_raise"), t("ret_history")].filter(Boolean).join(" ");
}
async function loadRetention(){ try{ retention=await (await fetch("/api/retention")).json(); }catch{ return; } renderRetention(); }
function renderRetention(){
  if (!retention) return;
  let dismissed=null; try{ dismissed=localStorage.getItem("agentflow.retention"); }catch{}
  $("#retention").hidden=!retention.warn||dismissed===retentionKey();
  $("#retention span").textContent=retentionText();
}
$("#retention button").onclick=()=>{ try{ localStorage.setItem("agentflow.retention",retentionKey()); }catch{} $("#retention").hidden=true; };
