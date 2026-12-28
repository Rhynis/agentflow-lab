// Agentflow UI: lab and session events, the activity feed, the follow pane and the session list.
"use strict";

// =============================================================== lab
const LAB_HOME = {start:[110,300],planner:[190,420],coder:[430,420],gate:[660,420],sandbox:[545,560],reviewer:[660,660],end:[300,760]};
function makeLab(){
  ensureNode("lab:start",{kind:"lab",region:"lab",pill:true,nameKey:"start",home:LAB_HOME.start});
  for (const r of ["planner","coder","gate","reviewer"]) ensureNode("lab:"+r,{kind:"lab",region:"lab",glyph:r,nameKey:r,home:LAB_HOME[r]});
  ensureNode("lab:sandbox",{kind:"lab",region:"lab",pill:true,nameKey:"sandbox",home:LAB_HOME.sandbox});
  ensureNode("lab:end",{kind:"lab",region:"lab",pill:true,nameKey:"end",home:LAB_HOME.end});
  ensureNode("owner",{kind:"owner",region:"cc",pill:true,nameKey:"owner",home:[REG.cc.x+REG.cc.w-90,REG.cc.y+34]});
  ensureEdge("lab:coder","lab:sandbox",{kind:"aux"}); ensureEdge("lab:sandbox","lab:gate",{kind:"aux"});
}
// dated and undated ids of one model share a pill, as they share a price
function modelNode(spec){ return ensureNode("model:"+boardModel(spec),{kind:"model",region:"all",pill:true,name:boardModel(spec)}); }
let lastLab=null; const labEvents=[];
// lab tokens and cost by the Claude Code session that made the call ("" when unknown)
const labTotals=new Map(), labCost=new Map();
function addToHeader(e){
  const sid=e.cli_session||"", sum=labTotals.get(sid)||{in:0,out:0,cache:0};
  sum.in+=e.tokens_in||0; sum.out+=e.tokens_out||0; sum.cache+=e.cache_read||0; labTotals.set(sid,sum);
  if (e.cost_usd) labCost.set(sid, (labCost.get(sid)||0)+e.cost_usd);
}
const isShown = sid => { const n=nodes.get("cc:"+sid); return !!n&&!n.hidden; };
// The lamp and the Run button show what the server is doing: a replay of a stored run leaves them alone.
function showRunState(e,lamp,busy){ if (e.replayed) return; setLamp(lamp); $("#run").disabled=busy; }
function onLab(e){
  labEvents.push(e);
  const id = e.node && !["-","router"].includes(e.node) ? "lab:"+e.node : null; const n=id&&nodes.get(id);
  switch(e.kind){
    case "run_start":
      showRunState(e,"run",true); lastLab="lab:start";
      for (const r of ["planner","coder","gate","reviewer"]){ const x=nodes.get("lab:"+r); Object.assign(x,{tin:0,tout:0,cache:0,count:0,meta:""}); x.data.events=[]; setStatus(x,"idle"); }
      for (const k of ["sandbox","end"]){ const x=nodes.get("lab:"+k); x.count=0; x.status="idle"; renderBox(x); }
      for (const ed of edges.values()) if (ed.a.startsWith("lab:")) { ed.count=0; drawEdge(ed); }
      if (e.roles) for (const [role,c] of Object.entries(e.roles)){ const x=nodes.get("lab:"+role); x.meta=boardModel(c.model)+(c.effort?"  "+c.effort:""); renderBox(x); ensureEdge(x.id,modelNode(c.model).id,{kind:"aux"}); }
      feed(e,"Lab",t("f_run")+": "+short(e.task,90)); break;
    case "node_start":
      if(!n) break; if (lastLab && lastLab!==id) pulse(lastLab,id,COL.chalk,850,flowTagBetween(lastLab,id));
      lastLab=id; n.count++; setStatus(n,"working"); break;
    case "llm_call":{
      if(!n) break; const m=modelNode(e.model); pulse(id,m.id,COL.info,600); setTimeout(()=>pulse(m.id,id,COL.info,600), animate?650:0);
      n.tin+=e.tokens_in||0; n.tout+=e.tokens_out||0; n.cache+=e.cache_read||0; renderBox(n);
      if (!e.replayed) addToHeader(e); // a replay shows the past again: it never changes the header totals
      (n.data.events ||= []).push(e);
      feed(e,t(e.node),t("f_llm",{m:shortModel(e.model),s:e.duration_s,a:fmt(e.tokens_in),b:fmt(e.tokens_out),h:e.history_messages})); break;}
    case "tool_call":{
      const ok=e.result?.ok, sb=nodes.get("lab:sandbox"); sb.count++; sb.status=ok?"done":"error"; renderBox(sb);
      pulse("lab:coder","lab:sandbox",COL.chalk,500); setTimeout(()=>pulse("lab:sandbox","lab:gate",ok?COL.go:COL.stop,500), animate?550:0);
      (nodes.get("lab:coder").data.events ||= []).push(e);
      feed(e,t("sandbox"),(ok?t("f_pass"):t("f_fail"))+": "+short(e.result?.stdout||e.result?.stderr,90), ok?"":"bad"); break;}
    case "decision":{
      const txt = e.reason_key ? t("r_"+e.reason_key,{...(e.params||{}),to:t(e.params?.to||"")}) : e.reason;
      const g=nodes.get("lab:gate"); (g.data.events ||= []).push(e);
      feed(e,"Router",txt); break;}
    case "node_end": if(n){ setStatus(n,"done"); if(followId===id) renderFollow(); } break;
    case "run_end":{
      showRunState(e,"go",false); const end=nodes.get("lab:end"); end.count++; end.status=e.outcome==="approved"?"done":"error"; renderBox(end);
      if (lastLab) pulse(lastLab,"lab:end",e.outcome==="approved"?COL.go:COL.stop,850,flowTagBetween(lastLab,"lab:end"));
      const done={o:t(e.outcome),i:e.iterations}; feed(e,"Lab",t("f_end",done));
      if (e.replayed){ toast(t("f_replayed",done)); break; } // no run list reload, no notification
      loadRuns(); toast(t("f_end",done));
      if (!animate) break; notify(t("n_run",{o:t(e.outcome)})); break;}
    case "run_error":
      showRunState(e,"stop",false); for (const r of ["planner","coder","gate","reviewer"]){ const x=nodes.get("lab:"+r); if (x.status==="working") setStatus(x,"error"); }
      feed(e,"Lab",e.error,"bad"); toast(short(e.error,160)); break;
  }
  if (followId && followId===id && e.kind!=="node_end") renderFollow();
  totals();
}
function flowTagBetween(a,b){ const e=[...edges.values()].find(x=>x.kind==="flow"&&x.a===a&&x.b===b); return e? e.flowKey : ""; }

// =============================================================== Claude Code sessions
let order=0; const sessData=new Map(); // the time window is in history.js
function srcLabel(s){
  const sf={vscode:"src_vscode",cli:"src_cli",sdk:"src_headless"}[s.surface]; if (sf) return t(sf);
  const e=s.entry||"";
  if (/vscode/.test(e)) return t("src_vscode");
  if (e==="sdk-cli"||e==="codex_exec"||/exec|sdk/.test(e)) return t("src_headless");
  if (e==="cli"||/cli/.test(e)) return t("src_cli");
  return s.agent==="codex" ? "Codex" : "";
}
const isHeadless = s => /sdk|exec/.test(s.entry||"");
function sessStatus(s){
  if (s.ended) return "ended";
  if (s.status==="waiting"||s.status==="error") return s.status;
  const age=Date.now()/1000-(s.last_ts||0);
  if (s.status==="working" && age<90) return "working";
  if (age>900) return "stale";
  return isHeadless(s) ? "done" : "idle";
}
function sessionNode(s){
  const id="cc:"+s.id; const fresh=!nodes.has(id);
  const n=ensureNode(id,{kind:"session",region:"cc",glyph:s.parent?"sub":(s.agent==="codex"?"codex":"session"),name:""});
  if (fresh) n.order=order++;
  n.data=s; sessData.set(id,s);
  n.name = (s.parent? "↳ " : "") + (s.worktree ? `${s.project} / ${s.worktree}` : (s.project||"?"));
  n.meta = [s.archived?t("st_archived"):"", boardModel(s.model)+(s.effort?" "+s.effort:""), srcLabel(s)].filter(Boolean).join("  ");
  n.tin=s.usage?.in||0; n.tout=s.usage?.out||0; n.cache=s.usage?.cache_read||0;
  const was=n.hidden; n.status=s.archived?"archived":sessStatus(s); n.hidden = !inWindow(s,n.status);
  n.g.style.display = n.hidden||n.fold ? "none" : "";
  renderBox(n); if (n.fold) renderBox(n.fold); // its count card shows what it is doing
  if (s.model) ensureEdge(id,modelNode(s.model).id,{kind:"aux"});
  if (s.parent && nodes.has("cc:"+s.parent)) ensureEdge("cc:"+s.parent,id,{kind:"link",label:"Task",tag:"sub"});
  if (s.dispatch_from && nodes.has("cc:"+s.dispatch_from)) ensureEdge("cc:"+s.dispatch_from,id,{kind:"link",label:s.dispatch_label||"handoff",tag:"dispatch"});
  if (fresh || was!==n.hidden) layoutAll(); // a card that shows or leaves can change which of its family are folded
  return n;
}
function refreshSessionVisibility(){ batching=true; for (const [id,s] of sessData) sessionNode(s); batching=false; layoutAll(); for (const e of edges.values()) drawEdge(e); totals(); }
setInterval(refreshSessionVisibility, 20000);
function toolNode(name){ return ensureNode("tool:"+name,{kind:"tool",region:"cc",pill:true,name}); }
function onCC(e){
  const s=e.session; if(!s) return; const n=sessionNode(s); queueList(); const a=e.activity; if(!a) { if (followId===n.id) updateStats(); totals(); return; }
  const who=n.name;
  if (a.type==="prompt"){ const from=s.dispatch_from&&nodes.has("cc:"+s.dispatch_from)?"cc:"+s.dispatch_from:"owner"; pulse(from,n.id,from==="owner"?COL.wait:COL.chalk,850,from==="owner"?"":"dispatch"); feed(e,who,t("f_prompt")+": "+short(a.text,110)); }
  else if (a.type==="tool"){ const tn=toolNode(a.tool); if (!a.copy) tn.count++; renderBox(tn); pulse(n.id,tn.id,COL.chalk,600); feed(e,who,t("f_tool")+" "+a.tool+": "+short(a.text,90)); }
  else if (a.type==="result" && a.error){ feed(e,who,t("f_result_err")+": "+short(a.text,110),"bad"); const last=[...(s.tools?Object.keys(s.tools):[])].pop(); if(last) pulse("tool:"+last,n.id,COL.stop,600); }
  else if (a.type==="text"){ if (s.model) pulse(modelNode(s.model).id,n.id,COL.info,600); }
  else if (a.type==="turn_end"){ feed(e,who,t("f_turn")); }
  else if (a.type==="waiting"){ pulse(n.id,"owner",COL.wait,850); feed(e,who,t("f_wait")+": "+short(a.text,90),"warn"); }
  if (followId===n.id){ appendFollow(a); updateStats(); }
  if (a.type==="waiting") notify(t("n_wait",{s:who}));
  if (a.type==="turn_end" && isHeadless(s)) notify(t("n_done",{s:who}));
  totals();
}

// =============================================================== totals / lamp / feed
function totals(){
  let i=0,o=0,c=0,ns=0;
  for (const n of nodes.values()) if (n.kind==="session" && !n.hidden){ i+=n.tin; o+=n.tout; c+=n.cache; ns++; }
  for (const [sid,lab] of labTotals) if (!isShown(sid)){ i+=lab.in; o+=lab.out; c+=lab.cache; } // a shown session already holds its tokens
  $("#m-in").textContent=fmt(i); $("#m-out").textContent=fmt(o); $("#m-cache").textContent=fmt(c); $("#m-sess").textContent=ns;
  costTotal();
}

// =============================================================== cost (docs/COSTS.md): an estimate at list price, never a bill
let priceInfo=null;
function money(v){ return v==null ? t("not_priced") : v>0&&v<0.001 ? "<$0.001" : "$"+v.toFixed(3); }
function priceNote(){
  const el=$("#pricenote"); if(!el||!priceInfo) return;
  el.textContent=t("cost_note",{d:priceInfo.checked})+(priceInfo.stale?" · "+t("cost_stale"):"");
  el.classList.toggle("warnnote",!!priceInfo.stale);
}
// Header: every visible session with its subagents, plus lab calls that none of those sessions already contains.
function costTotal(){
  let sum=0, priced=false, unpriced=0; const counted=new Set();
  for (const n of nodes.values()){
    if (n.kind!=="session"||n.hidden) continue; const s=n.data;
    if (s.parent&&isShown(s.parent)) continue; // its parent's total includes it
    const c=s.cost; if(!c) continue; unpriced+=c.unpriced_tokens||0;
    if (c.total!=null){ sum+=c.total; priced=true; counted.add(s.id); }
  }
  for (const [sid,usd] of labCost) if (!counted.has(sid)){ sum+=usd; priced=true; }
  const el=$("#m-cost"); el.textContent=priced ? money(sum)+(unpriced?" + ?":"") : "—";
  el.closest(".meter").dataset.extra=unpriced ? t("cost_unpriced",{n:fmt(unpriced)}) : "";
}
function costBlock(s){
  const title=`<h4><span tabindex="0" data-help="cost.title">${esc(t("cost_title"))}</span></h4>`;
  if (s.agent==="codex") return title+`<div class="hint">${esc(t("cost_codex"))}</div>`;
  const c=s.cost; if(!c||(c.total==null&&!c.unpriced_tokens)) return "";
  const row=(k,v,help)=>`<span tabindex="0" data-help="${help}">${esc(k)}</span><div>${esc(v)}</div>`;
  let rows=row(t("cost_total"),money(c.total),c.unpriced_tokens?"cost.total cost.unpriced":"cost.total");
  if (!s.parent && (c.subagents!=null||c.subagent_tokens_unpriced)) rows+=row(t("cost_main"),money(c.main),"cost.main")+row(t("cost_subagents"),money(c.subagents),"cost.subagents");
  for (const [m,v] of Object.entries(c.by_model||{})) rows+=row(shortModel(m), money(v.cost_usd)+(v.unpriced_tokens?"  "+t("cost_unpriced",{n:fmt(v.unpriced_tokens)}):""), "cost.by_model");
  if (c.total!=null) for (const [k,v] of Object.entries(c.by_kind||{})) if (v) rows+=row(t("k_"+k),money(v),"cost."+k);
  const notes=[[c.assumed_ttl?t("cost_assumed"):"","cost.assumed"], [priceInfo?t("cost_note",{d:priceInfo.checked}):"","view.pricenote"]].filter(([x])=>x);
  return title+`<div class="kv">${rows}</div>${notes.map(([x,help])=>`<div class="hint" tabindex="0" data-help="${help}">${esc(x)}</div>`).join("")}`;
}
let lampState="connecting";
function setLamp(s){ lampState=s; const el=$("#lamp"); el.className="lamp "+({go:"go",run:"run",stop:"stop"}[s]||""); el.querySelector("span").textContent=t({go:"live",run:"running",stop:"error",offline:"offline"}[s]||"connecting"); }
const feedEl=$("#pane-feed");
function feed(e,who,text,cls=""){
  const d=document.createElement("div"); d.className="item";
  d.innerHTML=`<div class="t">${hhmm(e.ts||e.activity?.ts)}</div><div class="${cls}"><span class="who">${esc(who)}</span>${esc(text)}</div>`;
  d.onclick=()=>{ const id = e.source==="claude-code" ? "cc:"+e.session.id : (e.node&&e.node!=="router"&&e.node!=="-" ? "lab:"+e.node : "lab:gate"); const n=nodes.get(id); if(n) select(n); };
  feedEl.prepend(d); while (feedEl.children.length>500) feedEl.lastChild.remove();
}

// =============================================================== follow pane
let followId=null;
// Explanation of each row of the follow pane, by its label key.
const FOLLOW_HELP={fo_task:"follow.task",agent:"follow.agent",fo_project:"follow.project",fo_branch:"follow.branch",
  fo_model:"follow.model follow.effort",fo_active:"follow.active",fo_mode:"follow.mode",fo_role:"follow.role",fo_ctx:"follow.ctx",
  fo_version:"follow.version",fo_state:"follow.state",fo_from:"follow.from",fo_inbox:"list.inbox",fo_tokens:"follow.tokens"};
function select(n){
  if (n.kind==="fold") return setFamilyOpen(n.data.root.id, !n.data.open); // a count card opens and folds its family
  const prev=followId; followId=n.id; if (prev&&nodes.get(prev)) renderBox(nodes.get(prev)); renderBox(n);
  followActs=[]; showPane("follow"); renderFollow(true); queueList();
}
async function renderFollow(refetch){
  const n=nodes.get(followId), pane=$("#pane-follow"); if(!n) return;
  const kv=(k,v,help=FOLLOW_HELP[k])=> v ? `<span tabindex="0" data-help="${help}">${esc(t(k))}</span><div>${esc(v)}</div>` : "";
  let head=`<div class="follow-head"><h3>${esc(nodeName(n))}</h3><div class="hint"><span tabindex="0" data-help="list.status">${esc(t("st_"+n.status))}</span></div><div class="kv">`;
  if (n.kind==="session"){ const s=n.data; const from=s.dispatch_from&&nodes.get("cc:"+s.dispatch_from);
    head+=kv("fo_task",s.title)+kv("agent",(s.agent==="codex"?"Codex":"Claude Code")+(srcLabel(s)?"  "+srcLabel(s):""))+kv("fo_project",s.cwd||[s.project,s.worktree].filter(Boolean).join(" / "))+kv("fo_branch",s.branch)+kv("fo_model",[s.model,s.effort].filter(Boolean).join("  "))
      +kv("fo_active",s.archived?[s.first_ts,s.last_ts].map(x=>new Date(x*1000).toLocaleString(lang==="vi"?"vi-VN":"en-US")).join(" – "):"")
      +kv("fo_mode",s.permission_mode)+kv("fo_role",[s.role,s.inbox?.address].filter(Boolean).join("  "))+kv("fo_ctx",ctxLabel(s,true))+kv("fo_version",s.version)+kv("fo_state",stateLabel(s))
      +kv("fo_from",from?from.name+"  ("+(s.dispatch_label||"")+")":"")+kv("fo_inbox",s.inbox?inboxLabel(s.inbox):"")+kv("fo_tokens",`${fmt(n.tin)} / ${fmt(n.tout)}  cache ${fmt(n.cache)}  ${s.usage?.turns||0} ${t("turns")}`+(s.errors?`  ${s.errors} ${t("errors")}`:""));
    head+=`</div><div class="actions"><button class="btn" id="a-center">${esc(t("center"))}</button><button class="btn" id="a-replay">${esc(t("replay_s"))}</button><a class="btn" id="a-export" download href="/api/sessions/${encodeURIComponent(s.id)}/export.md">${esc(t("export"))}</a></div></div><div class="stats" id="stats"></div>`; }
  else { const lab=n.kind==="lab"; head+=kv("fo_model",n.meta,lab?"lab.meta":"node.model")+kv("fo_tokens",(n.tin||n.tout)?`${fmt(n.tin)} / ${fmt(n.tout)}`:"",lab?"lab.tokens":"node.tokens")+`</div></div>`; }
  head+=`<div class="tl" id="tl"></div>`;
  pane.innerHTML=head;
  if (n.kind==="session"){
    $("#a-center").onclick=()=>centerOn(n); $("#a-replay").onclick=()=>replaySession(n);
    if (refetch){ const d=await (await fetch("/api/sessions/"+encodeURIComponent(n.data.id))).json(); if (followId!==n.id) return; followActs=d.activity||[];
      if (d.session?.archived){ n.data=d.session; sessData.set(n.id,d.session); return renderFollow(false); } } // its title and "transcript still there" come with the detail
    followActs.slice(-150).forEach(a=>appendFollow(a,true));
    if (n.data.archived&&!n.data.transcript){ $("#a-replay").hidden=true; $("#tl").innerHTML=`<div class="empty">${esc(t(n.data.agent==="codex"?"gone_codex":"gone_claude"))}</div>`; }
    updateStats();
  } else (n.data.events||[]).slice(-80).forEach(ev=>appendFollow(labToAct(ev)));
}
let followActs=[];
function updateStats(){
  const n=nodes.get(followId), el=$("#stats"); if(!n||!el||n.kind!=="session") return;
  const pts=followActs.filter(a=>a.tok!=null).map(a=>[a.ts,a.tok]);
  let spark="";
  if (pts.length>1){ const x0=pts[0][0], x1=pts[pts.length-1][0]||x0+1, y1=Math.max(...pts.map(p=>p[1]))||1, W2=340, H2=44;
    const P=pts.map(([x,y])=>[(x-x0)/Math.max(1,x1-x0)*W2, H2-2-(y/y1)*(H2-6)]);
    const d="M"+P.map(p=>p[0].toFixed(1)+" "+p[1].toFixed(1)).join(" L");
    spark=`<h4><span tabindex="0" data-help="follow.chart">${esc(t("stats_tok"))}</span>  <span class="hint">${fmtk(y1)}</span></h4><svg class="spark" viewBox="0 0 ${W2} ${H2}" preserveAspectRatio="none"><path class="area" d="${d} L${W2} ${H2} L0 ${H2} Z"/><path d="${d}"/></svg>`; }
  const tools=Object.entries(n.data.tools||{}).sort((a,b)=>b[1]-a[1]).slice(0,6), max=tools[0]?.[1]||1;
  const bars=tools.length?`<h4><span tabindex="0" data-help="follow.tools">${esc(t("stats_tools"))}</span></h4><div class="bars">${tools.map(([k,v])=>`<span>${esc(k)}</span><i style="width:${Math.max(4,v/max*100)}%"></i><span class="hint">${v}</span>`).join("")}</div>`:"";
  const cost=costBlock(n.data);
  el.innerHTML=cost+spark+bars; el.style.display=(cost||spark||bars)?"":"none";
}
function centerOn(n){ if (n.fold) setFamilyOpen(n.fold.data.root.id,true); view.k=Math.max(view.k,1); view.x=W/2-n.x*view.k; view.y=H/2-n.y*view.k; applyView(); }
async function replaySession(n){
  const acts=followActs.length?followActs:[]; if(!acts.length) return;
  const t0=acts[0].ts, span=Math.max(1,acts[acts.length-1].ts-t0), scale=Math.min(1,15/span); animate=true;
  for (let i=0;i<acts.length;i++){ const a=acts[i], s=n.data;
    if (a.type==="prompt") pulse(s.dispatch_from&&nodes.has("cc:"+s.dispatch_from)?"cc:"+s.dispatch_from:"owner",n.id,COL.wait,500);
    else if (a.type==="tool"){ const tn=toolNode(a.tool); pulse(n.id,tn.id,COL.chalk,450); }
    else if (a.type==="text"&&s.model) pulse(modelNode(s.model).id,n.id,COL.info,450);
    else if (a.type==="result"&&a.error) pulse(n.id,"owner",COL.stop,450);
    const next=acts[i+1]; if(next) await new Promise(r=>setTimeout(r, Math.min(1200, Math.max(120,(next.ts-a.ts)*1000*scale))));
  }
}
function labToAct(e){
  if (e.kind==="llm_call") return {type:"llm",ts:e.ts,text:`${shortModel(e.model)}  ${e.duration_s}s  ${fmt(e.tokens_in)} / ${fmt(e.tokens_out)}`,prompt:e.prompt,reply:e.response,reasoning:e.reasoning};
  if (e.kind==="tool_call") return {type:e.result.ok?"pass":"fail",ts:e.ts,text:short(e.result.stdout||e.result.stderr,90),code:e.code,out:(e.result.stdout||"")+"\n"+(e.result.stderr||"")};
  return {type:"decision",ts:e.ts,text:e.reason_key?t("r_"+e.reason_key,{...(e.params||{}),to:t(e.params?.to||"")}):e.reason};
}
function appendFollow(a, fromFetch){
  const tl=$("#tl"); if(!tl||!a) return;
  if (!fromFetch && nodes.get(followId)?.kind==="session") followActs.push(a);
  const lab={prompt:t("f_prompt"),tool:a.tool||t("f_tool"),result:a.error?t("f_result_err"):"ok",text:t("f_text"),turn_end:t("f_turn"),waiting:t("f_wait"),llm:"LLM",pass:t("f_pass"),fail:t("f_fail"),decision:"Router"}[a.type]||a.type;
  const cls = (a.type==="result"&&a.error)||a.type==="fail" ? "bad" : a.type==="waiting" ? "warn" : "";
  const body = [a.prompt&&`<pre>${esc(a.prompt)}</pre>`, a.reasoning&&`<pre>${esc(a.reasoning)}</pre>`, a.reply&&`<pre>${esc(a.reply)}</pre>`, a.code&&`<pre>${esc(a.code)}</pre>`, a.out&&`<pre>${esc(a.out)}</pre>`,
    a.input&&`<pre>${esc(JSON.stringify(a.input,null,2))}</pre>`, (a.type==="text"||a.type==="prompt"||a.type==="result")&&a.text&&`<pre>${esc(a.text)}</pre>`].filter(Boolean).join("");
  const d=document.createElement("details");
  d.innerHTML=`<summary><span class="hint">${hhmm(a.ts)}</span><span class="${cls}"><span class="k">${esc(lab)}</span>${esc(short(a.text,120))}</span></summary>${body}`;
  tl.prepend(d);
}
function showPane(p){ document.querySelectorAll(".tabs button").forEach(b=>b.classList.toggle("on",b.dataset.pane===p)); document.querySelectorAll(".pane").forEach(x=>x.classList.toggle("on",x.id==="pane-"+p)); }
document.querySelectorAll(".tabs button").forEach(b=>b.onclick=()=>{ showPane(b.dataset.pane); if(b.dataset.pane==="sessions") renderList(); });

// =============================================================== session cards (docs/SESSIONS.md)
function ctxLabel(s,long){ if (s.context_used_pct==null) return ""; return `${s.context_used_pct}%`+(long&&s.context_window_size?` ${t("of")} ${fmtk(s.context_window_size)}`:""); }
function stateLabel(s){
  const last=s.card_updated?Date.parse(s.card_updated)/1000:s.last_ts; const ago=last?Math.round((Date.now()/1000-last)/60):null;
  const when=ago==null?"":`  ${t("last_active")} ${ago<1?"<1":ago} min`;
  return s.ended ? `${t("c_ended")}${s.end_reason?" ("+s.end_reason+")":""}${when}` : (s.card_state?t("c_"+s.card_state)+when:""); }
function cardLine(s){ return [s.effort,s.permission_mode,ctxLabel(s),s.version?"v"+s.version:"",s.card_state?t("c_"+s.card_state):""].filter(Boolean).join("  "); }

// =============================================================== sessions list
// Agent inbox (docs/INBOX.md): the address a session listens on and its message counts. Never message bodies.
function inboxLabel(b){ return `${t("inbox")} ${b.address||b.session}: ${b.pending} ${t("in_pending")} · ${b.delivered} ${t("in_delivered")} · ${b.rejected} ${t("in_rejected")}`; }
let listFilter="all", listQueued=false;
function rowCost(s){ if (s.agent==="codex") return t("not_priced"); const c=s.cost; if(!c||(c.total==null&&!c.unpriced_tokens)) return "—"; return money(c.total)+(c.total!=null&&c.unpriced_tokens?" + ?":""); }
function queueList(){ if(listQueued) return; listQueued=true; requestAnimationFrame(()=>{ listQueued=false; renderList(); }); }
function renderList(){
  const el=$("#slist"); if(!el) return;
  const q=($("#q").value||"").toLowerCase();
  const rows=[...nodes.values()].filter(n=>n.kind==="session").filter(n=>{
    const s=n.data;
    if (s.archived&&n.hidden) return false; // the archive is listed for the chosen period only
    if (listFilter==="claude"&&s.agent!=="claude") return false;
    if (listFilter==="codex"&&s.agent!=="codex") return false;
    if (listFilter==="active"&&n.status!=="working") return false;
    if (listFilter==="attention"&&!["waiting","error"].includes(n.status)&&!s.errors) return false;
    if (q && ![s.project,s.worktree,s.branch,s.model,s.title,s.cwd,s.role,s.permission_mode,s.surface].join(" ").toLowerCase().includes(q)) return false;
    return true; }).sort((a,b)=>(b.data.last_ts||0)-(a.data.last_ts||0));
  el.innerHTML = rows.length ? rows.map(n=>{ const s=n.data; const ago=Math.round((Date.now()/1000-(s.last_ts||0))/60);
    return `<div class="row2 ${n.id===followId?"sel":""}" data-id="${esc(n.id)}"><i class="l ${n.status}" data-help="list.status"></i><div><div class="nm" data-help="list.name">${esc(n.name)}<span class="tag">${s.agent==="codex"?"Codex":"Claude"}</span>${s.archived?`<span class="tag" data-help="list.archived">${esc(t("st_archived"))}</span>`:""}</div><div class="sub" data-help="list.title">${esc(short(s.title||s.last||"",70))}</div><div class="sub" data-help="list.meta">${esc([shortModel(s.model),s.branch,srcLabel(s)].filter(Boolean).join("  "))}</div>${cardLine(s)?`<div class="sub" data-help="list.card">${esc(cardLine(s))}</div>`:""}${s.inbox?`<div class="sub" data-help="list.inbox">${esc(inboxLabel(s.inbox))}</div>`:""}</div><div class="rt"><div data-help="list.tokens">${fmtk(n.tin+n.tout)}</div><div data-help="list.cost">${esc(rowCost(s))}</div><div data-help="list.ago">${ago<1?"<1":ago} min</div></div></div>`; }).join("")
    : `<div class="empty">${esc(t("no_sessions"))}</div>`;
  el.querySelectorAll(".row2").forEach(r=>r.onclick=()=>{ const n=nodes.get(r.dataset.id); if(n){ if(n.hidden) setWindow(WINDOWS.find(w=>+w*3600>=Date.now()/1000-(n.data.last_ts||0))||"all"); centerOn(n); select(n); } });
}
$("#q").addEventListener("input", renderList);
document.querySelectorAll(".chip[data-f]").forEach(c=>c.onclick=()=>{ listFilter=c.dataset.f; document.querySelectorAll(".chip[data-f]").forEach(x=>x.classList.toggle("on",x===c)); renderList(); });

let notifyOn=(()=>{ try{ return localStorage.getItem("agentflow.notify")==="1"; }catch{ return false; } })();
$("#notify").checked=notifyOn;
$("#notify").onchange=async e=>{ notifyOn=e.target.checked;
  if (notifyOn && "Notification" in window && Notification.permission!=="granted"){ notifyOn=(await Notification.requestPermission())==="granted"; e.target.checked=notifyOn; }
  try{ localStorage.setItem("agentflow.notify",notifyOn?"1":"0"); }catch{} };
function notify(text){ if(!notifyOn||!animate||!("Notification" in window)||Notification.permission!=="granted") return; try{ new Notification("Agentflow",{body:text,silent:false}); }catch{} }
