// Agentflow UI: pending requests for new headless jobs (docs/DISPATCH.md). Read only: deciding is done in a terminal or the watcher's dialog.
"use strict";

const REQUESTS_MS=5000;
let dispatchRequests=null;
async function loadRequests(){
  try{ const r=await fetch("/api/dispatch-requests"); if(!r.ok) return; dispatchRequests=await r.json(); }catch{ return; }
  renderRequests();
}
function requestRow(r){
  const file=String(r.handoff??"").split("/").pop();
  return `<div class="req" title="${esc(r.handoff)}"><b>${esc(r.branch)}</b> · ${esc(r.project)} · ${esc(t("req_from"))} ${esc(r.sender)}<br>`
    +`<span class="hint">${esc(file)} · ${esc(r.id)}</span></div>`;
}
function renderRequests(){
  if (!dispatchRequests) return;
  const {enabled,error,unread,pending}=dispatchRequests;
  $("#requests").hidden=!enabled&&!error; // no policy: the feature is off and says nothing
  const notes=[error&&t("req_error",{e:error}), unread&&t("req_unread",{n:unread}), enabled&&!pending.length&&t("req_none")].filter(Boolean);
  $("#req-list").innerHTML=pending.map(requestRow).join("")+notes.map(n=>`<p>${esc(n)}</p>`).join("");
}
setInterval(loadRequests, REQUESTS_MS);
