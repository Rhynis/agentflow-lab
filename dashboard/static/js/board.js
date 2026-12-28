// Agentflow UI: the SVG board (nodes, edges, pan/zoom, drag) and the editable lab flow.
"use strict";

// =============================================================== helpers
const $ = (s, el=document) => el.querySelector(s);
const NS = "http://www.w3.org/2000/svg";
const S = (tag, attrs={}, parent) => { const e=document.createElementNS(NS,tag); for (const k in attrs) e.setAttribute(k,attrs[k]); if (parent) parent.appendChild(e); return e; };
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const fmt = n => (n||0).toLocaleString(lang==="vi"?"vi-VN":"en-US");
const fmtk = n => { n=n||0; const u=n>=1e6?[1e6,"M"]:n>=1e3?[1e3,"k"]:[1,""]; return (u[0]===1?n:(n/u[0]).toFixed(n/u[0]<10?1:0)).toLocaleString(lang==="vi"?"vi-VN":"en-US")+u[1]; };
const short = (s,n=80) => { s=String(s??"").replace(/\s+/g," ").trim(); return s.length>n ? s.slice(0,n-1)+"…" : s; };
const hhmm = ts => new Date((ts||Date.now()/1000)*1000).toTimeString().slice(0,8);
const shortModel = m => String(m||"").replace(/^claude-cli:|^ollama:|^anthropic:/,"").replace(/^claude-/,"");
const boardModel = m => shortModel(m).replace(/-\d{8}(?=\[|$)/,""); // on the board only; the date as pricing.model_key reads it
const W = 1500, H = 880;
const COL = {go:"#4cc38a",wait:"#f2b84b",stop:"#e5534b",info:"#6fa8dc",chalk:"#dce4ea",fog:"#8a9ba8"};

// glyphs drawn in a 18x18 box
const GLYPH = {
  planner:"M3 15 L9 3 L15 15 L9 11 Z",
  coder:"M7 4 L2 9 L7 14 M11 4 L16 9 L11 14",
  gate:"M6 2 H12 V16 H6 Z M9 6 m-1.6 0 a1.6 1.6 0 1 0 3.2 0 a1.6 1.6 0 1 0 -3.2 0 M9 12 m-1.6 0 a1.6 1.6 0 1 0 3.2 0 a1.6 1.6 0 1 0 -3.2 0",
  reviewer:"M8 8 m-5 0 a5 5 0 1 0 10 0 a5 5 0 1 0 -10 0 M12 12 L16 16",
  session:"M3 5 L7 9 L3 13 M9 14 H15",
  sub:"M4 4 V10 H14 M10 6 L14 10 L10 14",
  codex:"M9 2 L15.5 5.5 V12.5 L9 16 L2.5 12.5 V5.5 Z M6.5 7.5 L9 9 L6.5 10.5 M10 11 H12",
};

// =============================================================== svg layers
const svg = $("#graph");
const gView = S("g",{},svg);
const gRegion = S("g",{},gView), gTrack = S("g",{},gView), gLabel = S("g",{},gView), gDot = S("g",{},gView), gBox = S("g",{},gView), gHandle = S("g",{},gView);
const REG = {lab:{x:20,y:180,w:760,h:660}, cc:{x:810,y:180,w:670,h:660}};
const CC_MIN = {w:REG.cc.w, h:REG.cc.h}; // layoutAll grows the sessions region past this to hold what it places
function drawRegions(){
  gRegion.innerHTML="";
  for (const [k,r] of Object.entries(REG)){
    S("rect",{x:r.x,y:r.y,width:r.w,height:r.h,rx:14,class:"region"},gRegion);
    S("text",{x:r.x+18,y:r.y+28,class:"region-title"},gRegion).textContent = t(k==="lab"?"lab":"sessions");
    S("text",{x:r.x+18,y:r.y+46,class:"region-sub"},gRegion).textContent = t(k==="lab"?"lab_sub":"sessions_sub");
  }
  S("text",{x:22,y:62,class:"region-title"},gRegion).textContent = t("models");
}

// =============================================================== view: pan / zoom / persist
const view = {x:0,y:0,k:1};
const applyView = () => { gView.setAttribute("transform",`translate(${view.x},${view.y}) scale(${view.k})`); $("#zl").textContent=Math.round(view.k*100)+"%"; };
const svgPt = (cx,cy,el=svg) => { const p=svg.createSVGPoint(); p.x=cx; p.y=cy; return p.matrixTransform(el.getScreenCTM().inverse()); };
function zoomAt(f,cx,cy){ const k=Math.min(3,Math.max(.3,view.k*f)), r=k/view.k; view.x=cx-(cx-view.x)*r; view.y=cy-(cy-view.y)*r; view.k=k; applyView(); }
svg.addEventListener("wheel", e => { e.preventDefault(); const p=svgPt(e.clientX,e.clientY); zoomAt(Math.exp(-e.deltaY*.0015),p.x,p.y); }, {passive:false});
$("#zin").onclick = () => zoomAt(1.2,W/2,H/2);
$("#zout").onclick = () => zoomAt(1/1.2,W/2,H/2);
// The part of the stage below the toolbar, as two corners in viewBox units. Measured on each call: the toolbar wraps.
function visibleStage(){ const r=svg.getBoundingClientRect(); return [svgPt(r.left,$(".toolbar").getBoundingClientRect().bottom), svgPt(r.right,r.bottom)]; }
// Fits the board into the viewBox. If the toolbar would cover it, or it is too big even at the smallest zoom, or it is
// taller in shape than the viewBox and the visible stage shows it larger, fits it into the visible stage instead.
// A side that still cannot fit starts at the left or top edge (#59); otherwise it is centred.
function fit(){ const b=gView.getBBox(); if(!b.width) return;
  const pad=30;
  const at=(lo,hi,start,len)=>(len*view.k > hi-lo-2*pad ? lo+pad : (lo+hi-len*view.k)/2) - start*view.k;
  const into=(a,z)=>{ view.k=Math.min(2,Math.max(.3,Math.min((z.x-a.x-2*pad)/b.width,(z.y-a.y-2*pad)/b.height)));
    view.x=at(a.x,z.x,b.x,b.width); view.y=at(a.y,z.y,b.y,b.height); };
  into({x:0,y:0},{x:W,y:H});
  const [a,z]=visibleStage();
  const larger = b.height*W > b.width*H && Math.min((z.x-a.x-2*pad)/b.width,(z.y-a.y-2*pad)/b.height) > view.k;
  if (larger || view.y+b.y*view.k < a.y || b.width*view.k > W || b.height*view.k > H) into(a,z);
  applyView(); }
$("#fit").onclick = fit;
const POS_KEY="agentflow.pos.v2"; let saved={}; try{ saved=JSON.parse(localStorage.getItem(POS_KEY)||"{}"); }catch{}
const persist = () => { try{ localStorage.setItem(POS_KEY,JSON.stringify(saved)); }catch{} };
$("#relayout").onclick = () => { saved={}; persist(); for (const n of nodes.values()) n.pinned=false; layoutAll(); setTimeout(fit,50); };

// =============================================================== nodes
const nodes = new Map();
const BOX = {w:190,h:64}, PILL={h:30};
function ensureNode(id, o){
  let n = nodes.get(id); if (n) return n;
  n = {id, kind:o.kind, region:o.region, pill:!!o.pill, glyph:o.glyph, nameKey:o.nameKey, name:o.name||"", meta:"", tok:"",
       status:"idle", count:0, tin:0, tout:0, cache:0, x:o.x||0, y:o.y||0, home:o.home||null, pinned:false, data:{}};
  if (saved[id]){ n.x=saved[id][0]; n.y=saved[id][1]; n.pinned=true; } else if (o.home){ n.x=o.home[0]; n.y=o.home[1]; }
  const g = S("g",{class:"box"+(n.pill?" pill":""),tabindex:0},gBox);
  n.g=g; n.frame=S("rect",{class:"frame"},g);
  if (!n.pill){
    n.sig=S("circle",{class:"sig",r:5},g);
    n.gl=S("path",{class:"glyph",d:GLYPH[n.glyph]||GLYPH.session},g);
    n.nameEl=S("text",{class:"name"},g); n.metaEl=S("text",{class:"meta"},g); n.tokEl=S("text",{class:"tok"},g); n.countEl=S("text",{class:"count"},g);
  } else { n.nameEl=S("text",{class:"name","text-anchor":"middle","dominant-baseline":"central"},g); }
  g.addEventListener("pointerenter",()=>focusNode(n)); g.addEventListener("pointerleave",()=>focusNode(null));
  g.addEventListener("keydown",e=>{ if(e.key==="Enter") select(n); });
  helpNode(n); nodes.set(id,n); renderBox(n);
  if (!n.pinned && !n.home) layoutAll(); else place(n);
  return n;
}
// Which explanation (help.js) a box and each of its lines show.
function helpNode(n){
  const lab=n.kind==="lab";
  n.g.dataset.help = lab ? "lab."+n.id.slice(4) : "node."+n.kind;
  if (n.pill) return;
  n.sig.dataset.help="list.status"; n.countEl.dataset.help="lab.count";
  n.metaEl.dataset.help = lab ? "lab.meta" : "node.meta";
  n.tokEl.dataset.help = lab ? "lab.tokens" : "node.tokens";
}
function nodeName(n){ return n.nameKey ? t(n.nameKey) : n.name; }
function size(n){ if (!n.pill) return {w:BOX.w,h:BOX.h}; const w=Math.max(70, nodeName(n).length*7.2+28); return {w,h:PILL.h}; }
function renderBox(n){
  const fold=n.kind==="fold"; if (fold) describeCount(n);
  const {w,h}=size(n); n.w=w; n.h=h;
  n.frame.setAttribute("x",-w/2); n.frame.setAttribute("y",-h/2); n.frame.setAttribute("width",w); n.frame.setAttribute("height",h); n.frame.setAttribute("rx", n.pill? h/2 : 6);
  if (n.pill){ n.nameEl.textContent = nodeName(n) + (n.count? `  ${n.count}`:""); }
  else {
    n.sig.setAttribute("cx",w/2-14); n.sig.setAttribute("cy",-h/2+14);
    n.gl.setAttribute("transform",`translate(${-w/2+12},${-h/2+12})`);
    n.nameEl.setAttribute("x",-w/2+38); n.nameEl.setAttribute("y",-h/2+25); n.nameEl.textContent = short(nodeName(n),19);
    n.metaEl.setAttribute("x",-w/2+38); n.metaEl.setAttribute("y",-h/2+41); n.metaEl.textContent = short(n.meta,28);
    n.tokEl.setAttribute("x",-w/2+38); n.tokEl.setAttribute("y",-h/2+56); n.tokEl.textContent = (n.tin||n.tout) ? `${fmtk(n.tin)} / ${fmtk(n.tout)}` + (n.cache?`   cache ${fmtk(n.cache)}`:"") : "";
    n.countEl.setAttribute("x",w/2-12); n.countEl.setAttribute("y",h/2-10); n.countEl.textContent = n.count ? "×"+n.count : "";
  }
  n.g.setAttribute("class", "box"+(n.pill?" pill":"")+(fold?" fold":"")+" s-"+n.status+(n.id===followId?" selected":"")+(n.status==="working"?" active":""));
  n.g.setAttribute("aria-label", nodeName(n)+" "+(fold?n.meta:t("st_"+n.status)));
}
function place(n){ n.g.setAttribute("transform",`translate(${n.x},${n.y})`); for (const e of edgesOf(n.id)) drawEdge(e); }
function setStatus(n,s){ n.status=s; renderBox(n); }

// Session cards. A block is a root session followed by its descendants; a card is [node, column, y below the first].
// A short board has three blocks per band, one column each.
function banded(blocks){
  const cards=[]; let top=0;
  for (let i=0;i<blocks.length;i+=3){
    const band=blocks.slice(i,i+3);
    band.forEach((blk,c)=>blk.forEach((n,r)=>cards.push([n,c,top+r*100])));
    top += Math.max(...band.map(b=>b.length))*100 + 20;
  }
  return {cards,height:top};
}
// cols columns: a block longer than rows wraps into several, and each block takes the highest free place.
function packed(blocks,cols,rows){
  const free=Array(cols).fill(0), cards=[];
  for (const blk of blocks){
    const w=Math.min(cols,Math.ceil(blk.length/rows)), h=Math.ceil(blk.length/w);
    const tops=free.slice(0,cols-w+1).map((_,c)=>Math.max(...free.slice(c,c+w))), top=Math.min(...tops), c=tops.indexOf(top);
    blk.forEach((n,i)=>cards.push([n,c+Math.floor(i/h),top+(i%h)*100]));
    free.fill(top+h*100+20,c,c+w);
  }
  return {cards,height:Math.max(...free)};
}
const TALL=1220; // the height of one column of 12 cards: a board up to this keeps the banded look
function sessionCards(blocks){
  const short=banded(blocks); if (short.height<=TALL) return short.cards;
  // the fewest columns that keep the whole drawing about as wide, in proportion, as the viewBox, or as the visible
  // stage where that is taller in shape
  const [a,z]=visibleStage(), shape=Math.max(H/W,(z.y-a.y)/(z.x-a.x));
  for (let cols=3;;cols++){
    const rows=Math.floor(((REG.cc.x+cols*215)*shape-(REG.cc.y+115))/100), tall=packed(blocks,cols,rows);
    if (tall.height<=rows*100+20) return tall.cards;
  }
}

// automatic placement for dynamic nodes
let batching=false; // true while many nodes are added: the caller lays them out once
function layoutAll(){
  if (batching) return;
  // model pills: one top row while the widest pill fits the spacing, else wrapped into rows that grow upwards
  const models=[...nodes.values()].filter(n=>n.kind==="model"&&!n.pinned);
  const cols=Math.floor((W-240)/(Math.max(0,...models.map(n=>n.w))+12))+1, rows=Math.ceil(models.length/cols);
  const step=Math.min(230,(W-240)/Math.max(1,Math.min(cols,models.length)-1));
  models.forEach((n,i)=>{ n.x=120+(i%cols)*step; n.y=rows>1 ? 146-(rows-1-Math.floor(i/cols))*36 : 110; place(n); });
  // sessions: one block per root session, its implementers and subagents right after it
  const ss=[...nodes.values()].filter(n=>n.kind==="session"&&!n.hidden);
  const ids=new Set(ss.map(n=>n.id.slice(3)));
  const parentOf=n=>{ const p=n.data.parent||n.data.dispatch_from; return p&&ids.has(p)?p:null; };
  const kids=n=>ss.filter(c=>parentOf(c)===n.id.slice(3)).sort((a,b)=>a.order-b.order);
  const blocks=ss.filter(n=>!parentOf(n)).sort((a,b)=>a.order-b.order).map(root=>{ const out=[]; const walk=n=>{ out.push(n); kids(n).forEach(walk); }; walk(root); return out; });
  // right and bottom: the far edges of the cards' slots. A pinned card's slot counts, wherever the card was dragged to.
  let right=REG.cc.x+CC_MIN.w-25, bottom=0;
  for (const [n,c,y] of sessionCards(foldFamilies(blocks))){
    const x=REG.cc.x+120+c*215, cy=REG.cc.y+115+y;
    right=Math.max(right,x+BOX.w/2); bottom=Math.max(bottom,cy+BOX.h/2);
    if(!n.pinned){ n.x=x; n.y=cy; place(n); }
  }
  // tool pills: below the last row of cards, and no higher than their place in the region at its smallest
  const tools=[...nodes.values()].filter(n=>n.kind==="tool"&&!n.pinned).sort((a,b)=>a.name.localeCompare(b.name));
  const top=Math.max(REG.cc.y+CC_MIN.h-70, bottom+30);
  tools.forEach((n,i)=>{ const c=i%6, r=Math.floor(i/6); n.x=REG.cc.x+75+c*105; n.y=top+r*40; place(n); });
  if (tools.length) bottom=top+Math.floor((tools.length-1)/6)*40+PILL.h/2;
  REG.cc.w=right+25-REG.cc.x; REG.cc.h=Math.max(CC_MIN.h, bottom+15-REG.cc.y);
  drawRegions();
}

// =============================================================== edges
const edges = new Map();
function edgeKey(a,b,tag=""){ return `${a}>${b}${tag?"#"+tag:""}`; }
function ensureEdge(a,b,o={}){
  const k=edgeKey(a,b,o.tag); let e=edges.get(k);
  if (!e){ e={k,a,b,tag:o.tag,kind:o.kind||"aux",labelKey:o.labelKey,label:o.label,route:o.route,flowKey:o.flowKey,count:0};
    e.path=S("path",{class:"track "+(e.kind),"marker-end":e.kind==="aux"?"url(#ah-aux)":"url(#ah)"},gTrack);
    e.text=S("text",{class:"tlabel","text-anchor":"middle"},gLabel);
    edges.set(k,e); }
  Object.assign(e,{labelKey:o.labelKey??e.labelKey,label:o.label??e.label,route:o.route??e.route,flowKey:o.flowKey??e.flowKey});
  drawEdge(e); return e;
}
function removeEdge(k){ const e=edges.get(k); if(!e) return; e.path.remove(); e.text.remove(); e.handle?.remove(); edges.delete(k); }
const edgesOf = id => [...edges.values()].filter(e=>e.a===id||e.b===id);
function anchor(n,dir){ const w=n.w||BOX.w,h=n.h||BOX.h; return {left:[n.x-w/2,n.y,-1,0],right:[n.x+w/2,n.y,1,0],top:[n.x,n.y-h/2,0,-1],bottom:[n.x,n.y+h/2,0,1]}[dir]; }
function edgeHelp(e){
  if (e.labelKey) return "edge."+e.labelKey.slice(2); // e_pass -> edge.pass
  return e.tag==="sub"||e.tag==="fold" ? "edge.task" : e.tag==="dispatch" ? "edge.dispatch" : "edge.count";
}
function drawEdge(e){
  const A=nodes.get(e.a), B=nodes.get(e.b); if(!A||!B||A.hidden||B.hidden||A.fold||B.fold){ e.path.style.display=e.text.style.display="none"; if(e.handle) e.handle.style.display="none"; return; }
  e.path.style.display=e.text.style.display=""; if(e.handle) e.handle.style.display="";
  const dx=B.x-A.x, dy=B.y-A.y; let sa,sb;
  if (e.route==="over"){ sa="top"; sb="top"; }
  else if (e.route==="under"){ sa="bottom"; sb="bottom"; }
  else if (Math.abs(dx) >= Math.abs(dy)*1.2){ sa=dx>0?"right":"left"; sb=dx>0?"left":"right"; }
  else { sa=dy>0?"bottom":"top"; sb=dy>0?"top":"bottom"; }
  const p=anchor(A,sa), q=anchor(B,sb), d=Math.max(46, Math.hypot(dx,dy)*.38) + (e.route?40:0);
  const c1=[p[0]+p[2]*d,p[1]+p[3]*d], c2=[q[0]+q[2]*d,q[1]+q[3]*d];
  e.path.setAttribute("d",`M${p[0]},${p[1]} C${c1[0]},${c1[1]} ${c2[0]},${c2[1]} ${q[0]},${q[1]}`);
  const len=e.path.getTotalLength(), m=e.path.getPointAtLength(len/2);
  e.text.setAttribute("x",m.x); e.text.setAttribute("y",m.y-6);
  const lbl = e.labelKey ? t(e.labelKey) : (e.label||"");
  e.text.textContent = lbl + (e.count>1 ? `  ×${e.count}` : "");
  if (e.text.textContent){ e.text.dataset.help=edgeHelp(e); e.text.setAttribute("tabindex","0"); }
  if (e.flowKey && FLOW.choices[e.flowKey]?.length>1){
    if (!e.handle){ e.handle=S("g",{class:"handle",tabindex:0,"aria-label":"change "+e.flowKey,"data-help":"edge.handle"},gHandle);S("rect",{x:-5.5,y:-5.5,width:11,height:11,transform:"rotate(45)"},e.handle);
      e.handle.addEventListener("pointerdown",ev=>startRetarget(ev,e)); e.handle.addEventListener("keydown",ev=>{ if(ev.key==="Enter") cycleFlow(e.flowKey); }); }
    const h=e.path.getPointAtLength(Math.max(0,len-14)); e.handle.setAttribute("transform",`translate(${h.x},${h.y})`);
  }
}
let animate=true;
function pulse(a,b,color,ms=850,tag=""){
  const e=edges.get(edgeKey(a,b,tag)) || (nodes.has(a)&&nodes.has(b) ? ensureEdge(a,b,{tag}) : null); if(!e) return;
  e.count++; drawEdge(e);
  e.path.classList.add("hot"); clearTimeout(e._t); e._t=setTimeout(()=>e.path.classList.remove("hot"),1400);
  if (!animate || matchMedia("(prefers-reduced-motion: reduce)").matches || e.path.style.display==="none") return;
  const len=e.path.getTotalLength(), dot=S("circle",{r:4.5,fill:color,class:"dot"},gDot), t0=performance.now();
  (function step(now){ const k=Math.min(1,(now-t0)/ms), p=e.path.getPointAtLength(len*k); dot.setAttribute("cx",p.x); dot.setAttribute("cy",p.y); k<1?requestAnimationFrame(step):dot.remove(); })(t0);
}
function focusNode(n){
  if (drag) return;
  const lit=new Set(); if(n){ lit.add(n.id); for(const e of edgesOf(n.id)){ lit.add(e.a); lit.add(e.b); } }
  for (const x of nodes.values()) x.g.classList.toggle("dim", !!n && !lit.has(x.id));
  for (const e of edges.values()) e.path.classList.toggle("dim", !!n && e.a!==n.id && e.b!==n.id);
}

// =============================================================== drag nodes / pan
let drag=null;
svg.addEventListener("pointerdown", ev => {
  if (ev.button!==0 || ev.target.closest(".handle")) return;
  const g=ev.target.closest(".box"); const n=g && [...nodes.values()].find(x=>x.g===g);
  const p=svgPt(ev.clientX,ev.clientY,gView);
  drag = n ? {type:"node",n,sx:ev.clientX,sy:ev.clientY,ox:p.x-n.x,oy:p.y-n.y,moved:false} : {type:"pan",sx:ev.clientX,sy:ev.clientY,vx:view.x,vy:view.y,moved:false};
  if (n) n.g.classList.add("dragging"); else svg.classList.add("panning");
  svg.setPointerCapture(ev.pointerId);
});
svg.addEventListener("pointermove", ev => {
  if (retarget) return moveRetarget(ev);
  if (!drag) return;
  if (Math.hypot(ev.clientX-drag.sx,ev.clientY-drag.sy)>4) drag.moved=true;
  if (!drag.moved) return;
  if (drag.type==="node"){ const p=svgPt(ev.clientX,ev.clientY,gView); drag.n.x=p.x-drag.ox; drag.n.y=p.y-drag.oy; drag.n.pinned=true; place(drag.n); }
  else { const a=svgPt(drag.sx,drag.sy), b=svgPt(ev.clientX,ev.clientY); view.x=drag.vx+(b.x-a.x); view.y=drag.vy+(b.y-a.y); applyView(); }
});
function endDrag(ev){
  if (retarget) return endRetarget(ev);
  if (!drag) return;
  if (drag.type==="node"){ drag.n.g.classList.remove("dragging");
    if (drag.moved){ saved[drag.n.id]=[Math.round(drag.n.x),Math.round(drag.n.y)]; persist(); } else select(drag.n); }
  svg.classList.remove("panning"); drag=null;
}
svg.addEventListener("pointerup", endDrag); svg.addEventListener("pointercancel", endDrag);
svg.addEventListener("dblclick", ev => { if(!ev.target.closest(".box")) fit(); });

// =============================================================== flow (editable)
let FLOW = {flow:{}, choices:{}, def:{}};
const FLOW_EDGES = [
  // [flowKey, from, labelKey, route]
  ["start","lab:start","e_start"],
  ["planner.next","lab:planner","e_next"],
  ["coder.next","lab:coder","e_next"],
  ["gate.pass","lab:gate","e_pass"],
  ["gate.fail","lab:gate","e_fail","over"],
  ["reviewer.approve","lab:reviewer","e_approve"],
  ["reviewer.revise","lab:reviewer","e_revise"],
];
const flowTarget = v => "lab:"+(v==="end"?"end":v);
function drawFlow(){
  for (const k of [...edges.keys()]) if (edges.get(k).kind==="flow") removeEdge(k);
  for (const [key,from,label,route] of FLOW_EDGES){
    const to=flowTarget(FLOW.flow[key]); if(!nodes.has(from)||!nodes.has(to)) continue;
    let r=route; if (key==="reviewer.revise" && FLOW.flow[key]==="planner") r="under";
    if (key==="gate.fail" && FLOW.flow[key]==="planner") r="over";
    ensureEdge(from,to,{kind:"flow",labelKey:label,route:r,flowKey:key,tag:key});
  }
  renderFlowList();
}
function renderFlowList(){
  const el=$("#flowlist"); if(!el||!FLOW.flow.start) return;
  const rows=[["k_start","start"],["k_gate_pass","gate.pass"],["k_gate_fail","gate.fail"],["k_rev","reviewer.revise"]];
  const nm = v => v==="end" ? t("end") : t(v);
  const help={start:"edge.start","gate.pass":"edge.pass","gate.fail":"edge.fail","reviewer.revise":"edge.revise"};
  el.innerHTML = rows.map(([lk,k])=>`<span tabindex="0" data-help="${help[k]}">${esc(t(lk))}</span><b class="${FLOW.flow[k]!==FLOW.def[k]?"changed":""}">${esc(nm(FLOW.flow[k]))}</b>`).join("");
}
async function saveFlow(key,val){
  const res=await fetch("/api/flow",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({flow:{...FLOW.flow,[key]:val}})});
  const j=await res.json(); if(!res.ok){ toast(t("flow_bad",{e:j.detail})); drawFlow(); return; }
  FLOW.flow=j.flow; drawFlow();
  const lk={"start":"k_start","gate.pass":"k_gate_pass","gate.fail":"k_gate_fail","reviewer.revise":"k_rev"}[key];
  toast(t("flow_saved",{k:lk?t(lk):key,v:val==="end"?t("end"):t(val)}));
}
function cycleFlow(key){ const ch=FLOW.choices[key]; const i=ch.indexOf(FLOW.flow[key]); saveFlow(key,ch[(i+1)%ch.length]); }
let retarget=null;
function startRetarget(ev,e){
  ev.stopPropagation(); ev.preventDefault();
  const valid=FLOW.choices[e.flowKey].map(flowTarget);
  for (const id of valid) nodes.get(id)?.g.classList.add("target");
  retarget={e,valid,sx:ev.clientX,sy:ev.clientY,moved:false,ghost:S("path",{class:"track hot",d:""},gTrack)};
  svg.setPointerCapture(ev.pointerId);
}
function moveRetarget(ev){
  if (Math.hypot(ev.clientX-retarget.sx,ev.clientY-retarget.sy)>4) retarget.moved=true;
  const A=nodes.get(retarget.e.a), p=svgPt(ev.clientX,ev.clientY,gView);
  retarget.ghost.setAttribute("d",`M${A.x},${A.y} L${p.x},${p.y}`); retarget.e.path.style.opacity=.25;
}
function endRetarget(ev){
  const r=retarget; retarget=null; r.ghost.remove(); r.e.path.style.opacity="";
  for (const id of r.valid) nodes.get(id)?.g.classList.remove("target");
  if (!r.moved) return cycleFlow(r.e.flowKey);
  const p=svgPt(ev.clientX,ev.clientY,gView);
  const hit=r.valid.map(id=>nodes.get(id)).find(n=>n && Math.abs(p.x-n.x)<=n.w/2+8 && Math.abs(p.y-n.y)<=n.h/2+8);
  if (!hit) return;
  const val = hit.id==="lab:end" ? "end" : hit.id.slice(4);
  if (val!==FLOW.flow[r.e.flowKey]) saveFlow(r.e.flowKey,val);
}
$("#flowreset").onclick = async () => { const j=await (await fetch("/api/flow/reset",{method:"POST"})).json(); FLOW.flow=j.flow; drawFlow(); };
