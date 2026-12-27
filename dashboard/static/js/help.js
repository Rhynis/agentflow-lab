// Agentflow UI: the explanation tooltip and the "?" legend. Both read HELP and HELP_UI (i18n.js).
// Any element with data-help="group.name" (several keys separated by spaces) shows a tooltip on hover
// and on keyboard focus.
"use strict";

const tip=$("#tip"), legend=$("#legend");
const HOVER_MS=350, LEAVE_MS=150, GAP=8;
let tipFor=null;      // the element the tooltip describes
let dismissed=null;   // closed with Esc or a click: stays closed until the pointer leaves it
let tipFocus=null;    // where keyboard focus was, to restore it when a pane is redrawn
let showTimer=0, hideTimer=0;

const helpUi = k => HELP_UI[lang][k];
const helpOf = node => node instanceof Element ? node.closest("[data-help]") : null;
const helpFill = s => s.replaceAll("{checked}", priceInfo?.checked || "?");

function helpEl(tag, text, cls){
  const e=document.createElement(tag); e.textContent=text; if(cls) e.className=cls; return e;
}

// One explanation: name, what it is, then how / source / note.
function explain(key){
  const [name,what,how,source,note]=HELP[lang][key].map(helpFill);
  const box=document.createElement("div"); box.className="help-entry"; box.dataset.key=key;
  box.append(helpEl("b",name), helpEl("p",what));
  for (const [label,text] of [["how",how],["source",source],["note",note]]){
    const p=helpEl("p",""); p.append(helpEl("span",helpUi(label)+": ","help-label"), text); box.append(p);
  }
  return box;
}

// Beside the side panel when there is room, else below the element, else above; always inside the viewport.
function placeTip(){
  if (!tipFor) return;
  const a=tipFor.getBoundingClientRect(), vw=document.documentElement.clientWidth, vh=document.documentElement.clientHeight;
  if (!a.width && !a.height) return hideTip(); // the element is hidden now
  tip.style.maxHeight=""; tip.style.left=tip.style.top="0px";
  const w=tip.offsetWidth; let h=tip.offsetHeight, x, y;
  const clamp=(v,max)=>Math.max(GAP,Math.min(v,max));
  const side=tipFor.closest("aside")?.getBoundingClientRect();
  if (side && side.left >= w+2*GAP){ x=side.left-w-GAP; y=clamp(a.top, vh-h-GAP); }
  else {
    const below=vh-a.bottom-2*GAP, above=a.top-2*GAP, under=h<=below || below>=above;
    h=Math.min(h, Math.max(80, under?below:above)); tip.style.maxHeight=h+"px";
    x=clamp(a.left+a.width/2-w/2, vw-w-GAP); y=clamp(under ? a.bottom+GAP : a.top-GAP-h, vh-h-GAP);
  }
  tip.style.left=x+"px"; tip.style.top=y+"px";
}

function showTip(target){
  clearTimeout(showTimer); clearTimeout(hideTimer);
  if (!target.isConnected) return;
  if (tipFor && tipFor!==target) tipFor.removeAttribute("aria-describedby");
  tipFor=target;
  const extra=target.dataset.extra;
  tip.replaceChildren(...target.dataset.help.split(" ").map(explain), ...(extra?[helpEl("p",extra,"help-extra")]:[]));
  // over the board the tooltip lets the pointer through, so it can never block a drag, a pan or a click
  tip.classList.toggle("through", !!target.closest("#graph"));
  tip.hidden=false; tip.scrollTop=0;
  target.setAttribute("aria-describedby","tip");
  placeTip();
}

// Hides what is on screen; a tooltip still waiting to appear (the pointer moved on) stays scheduled.
function hideTip(){
  clearTimeout(hideTimer);
  tipFor?.removeAttribute("aria-describedby");
  tipFor=null; tip.hidden=true;
}
function cancelTip(){ clearTimeout(showTimer); hideTip(); }

document.addEventListener("pointerover", ev => {
  if (tip.contains(ev.target)) return clearTimeout(hideTimer);
  const target=helpOf(ev.target);
  if (!target || ev.buttons || target===dismissed) return;
  clearTimeout(showTimer);
  if (target===tipFor) return clearTimeout(hideTimer);
  showTimer=setTimeout(()=>showTip(target), HOVER_MS);
});
document.addEventListener("pointerout", ev => {
  if (ev.pointerType==="touch") return; // a tap keeps the tooltip until the next tap elsewhere
  const from=tip.contains(ev.target) ? tip : helpOf(ev.target), to=ev.relatedTarget;
  if (!from || (to && (from.contains(to) || tip.contains(to)))) return;
  if (from===dismissed) dismissed=null;
  clearTimeout(showTimer); clearTimeout(hideTimer);
  hideTimer=setTimeout(hideTip, LEAVE_MS);
});
document.addEventListener("pointerdown", ev => {
  tipFocus=null;
  if (tip.contains(ev.target)) return;
  const target=helpOf(ev.target);
  if (ev.pointerType==="touch"){ if (target!==tipFor) hideTip(); return; }
  dismissed=target; cancelTip();
}, true);
document.addEventListener("focusin", ev => {
  const target=helpOf(ev.target);
  tipFocus=null;
  if (!target || target!==ev.target || !target.matches(":focus-visible")) return;
  tipFocus={node:target, help:target.dataset.help, pane:target.closest(".pane")?.id};
  dismissed=null; showTip(target);
});
document.addEventListener("focusout", ev => { if (ev.target===tipFor) hideTip(); });
document.addEventListener("keydown", ev => {
  if (ev.key!=="Escape") return;
  if (tip.hidden) return clearTimeout(showTimer);
  ev.preventDefault(); dismissed=tipFor; cancelTip();
}, true);
document.addEventListener("wheel", ev => { if (!tip.contains(ev.target)) cancelTip(); }, {capture:true, passive:true});
document.addEventListener("scroll", ev => { if (ev.target!==tip) placeTip(); }, true);
window.addEventListener("resize", placeTip);

// The side panes are redrawn while a session runs: move the tooltip (and keyboard focus) to the new element.
new MutationObserver(() => {
  if (tipFocus && !tipFocus.node.isConnected && document.activeElement===document.body){
    const again=document.querySelector(`#${tipFocus.pane} [data-help="${tipFocus.help}"]`);
    if (again) again.focus({focusVisible:true, preventScroll:true});
  }
  if (tipFor && !tipFor.isConnected) hideTip();
}).observe($("aside"), {childList:true, subtree:true});

// =============================================================== legend: every explanation on one page
function paintLegend(){
  const head=helpEl("div","","help-head"), close=helpEl("button",helpUi("close"),"btn");
  close.id="legend-close"; close.onclick=()=>legend.close();
  head.append(helpEl("h2",helpUi("title")), close);
  const parts=[head]; let group="";
  for (const key of Object.keys(HELP[lang])){
    const g=key.split(".")[0];
    if (g!==group){ group=g; parts.push(helpEl("h3",helpUi("g_"+g))); }
    parts.push(explain(key));
  }
  legend.replaceChildren(...parts);
}

// Called by applyLang(): the texts that do not come from data-t.
function paintHelp(){
  $("#help-btn").setAttribute("aria-label",helpUi("open"));
  document.querySelectorAll("[data-ht]").forEach(e => e.textContent=HELP[lang][e.dataset.help][0]);
  $("#keys-title").textContent=helpUi("keys")+":";
  if (legend.open) paintLegend();
  if (tipFor) showTip(tipFor);
}
$("#help-btn").onclick = () => { cancelTip(); paintLegend(); legend.showModal(); legend.scrollTop=0; };
