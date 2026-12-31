// Agentflow UI: the event stream, the run controls and start-up. Loaded last.
"use strict";

// =============================================================== stream
let replaying=false, replayLeft=0;
function handle(e){
  if (e.kind==="hello"){ replayLeft=e.replay; animate=replayLeft===0; replaying=replayLeft>0; if(e.flow){ FLOW.flow=e.flow; drawFlow(); } if(e.pricing){ priceInfo=e.pricing; priceNote(); } setLamp("go"); loadHistory(); return; }
  if (e.kind==="flow"){ FLOW.flow=e.flow; drawFlow(); return; }
  if (e.kind==="history"){ loadHistory(); renderDaily(); loadRetention(); return; } // the backfill of old transcripts finished
  if (e.source==="lab") onLab(e); else if (e.source==="claude-code") onCC(e);
  if (replayLeft>0 && --replayLeft===0){ replaying=false; animate=true; setTimeout(fit,60); }
}
function connect(){ const es=new EventSource("/api/stream"); es.onmessage=m=>handle(JSON.parse(m.data)); es.onerror=()=>setLamp("offline"); es.onopen=()=>setLamp("go"); }

// =============================================================== control
let presetsCache=null;
async function loadPresets(){ presetsCache = presetsCache || await (await fetch("/api/presets")).json(); const cur=$("#preset").value;
  $("#preset").innerHTML=Object.entries(presetsCache).map(([k,v])=>`<option value="${k}">${esc(v[lang]||v.vi)}</option>`).join(""); if(cur) $("#preset").value=cur; }
async function loadRuns(){ const r=await (await fetch("/api/runs")).json();
  $("#runs").innerHTML=`<option value="">${esc(t("runs_ph"))}</option>`+r.map(x=>`<option value="${x.run_id}">${x.run_id.slice(9,15)}  ${esc(t(x.outcome||""))}  ${esc(short(x.task,34))}</option>`).join(""); }
$("#run").onclick = async () => { $("#run").disabled=true;
  const res=await fetch("/api/run",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({task:$("#task").value,preset:$("#preset").value})});
  if(!res.ok){ toast(res.status===409?t("busy"):(await res.json()).detail); $("#run").disabled=false; } };
$("#replay").onclick = async () => { const id=$("#runs").value; if(!id) return toast(t("pick_run"));
  const evs=await (await fetch("/api/runs/"+id)).json(); animate=true;
  for (const e of evs){ e.ts=Date.now()/1000; e.replayed=true; onLab(e);await new Promise(r=>setTimeout(r, e.kind==="llm_call"?1000:e.kind==="tool_call"?800:300)); } };
let toastT; function toast(s){ const el=$("#toast"); el.textContent=s; el.classList.add("on"); clearTimeout(toastT); toastT=setTimeout(()=>el.classList.remove("on"),3600); }
setInterval(()=>{ $("#clock").textContent=new Date().toTimeString().slice(0,8); },1000);

// =============================================================== boot
(async () => {
  drawRegions(); makeLab();
  const f=await (await fetch("/api/flow")).json(); FLOW={flow:f.flow,choices:f.choices,def:f.default}; drawFlow();
  applyLang(); applyView(); connect(); loadRetention(); loadRequests(); setTimeout(fit,300);
})();
