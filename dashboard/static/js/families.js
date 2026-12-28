// Agentflow UI: a large family of subagents is drawn as its first cards and one count card (#72).
"use strict";

// A family is a root session with its descendants. Up to FAMILY_MAX descendants are all drawn. A larger family keeps
// FAMILY_MAX-1 of them and a count card, so a folded family is never taller than the largest one drawn whole.
const FAMILY_MAX=8;
const OPEN_KEY="agentflow.open.v1"; // ids of the root cards whose family is open
const openFamilies=(()=>{ try{ return new Set(JSON.parse(localStorage.getItem(OPEN_KEY)||"[]")); }catch{ return new Set(); } })();
function setFamilyOpen(rootId,open){
  openFamilies[open?"add":"delete"](rootId);
  try{ localStorage.setItem(OPEN_KEY,JSON.stringify([...openFamilies])); }catch{}
  layoutAll();
}

function countCard(root){
  const id="fold:"+root.id; if (nodes.has(id)) return nodes.get(id);
  batching=true; const card=ensureNode(id,{kind:"fold",region:"cc",glyph:"sub"}); batching=false; // the caller places it
  for (const e of [card.g,card.sig,card.nameEl,card.metaEl]) e.dataset.help="node.fold";
  return card;
}

// The count card's two lines and its light, from the sessions it stands for. The one that needs you comes first.
const FOLD_STATES=[["waiting","fold_waiting"],["error","fold_error"],["working","fold_working"]];
function describeCount(n){
  const {open,hidden=[],total=0}=n.data;
  const seen=open?[]:FOLD_STATES.map(([s,key])=>[s,key,hidden.filter(m=>m.status===s).length]).filter(x=>x[2]);
  n.status=seen[0]?.[0]||"fold";
  n.name=open ? t("fold_close") : t("fold_more",{n:hidden.length});
  n.meta=open ? t("fold_all",{n:total}) : seen.map(([,key,count])=>t(key,{n:count})).join(" · ")||t("fold_open");
  n.g.setAttribute("aria-expanded",String(!!open));
}

// A folded card is off the board, and so are its edges. Totals and the session list still count it.
function setFolded(n,card){
  const changed=!!n.fold!==!!card; n.fold=card;
  if (!changed) return;
  n.g.style.display=n.hidden||card ? "none" : "";
  for (const e of edgesOf(n.id)) drawEdge(e);
}

// Takes layoutAll's blocks (a root, then its descendants, parents before children) and returns what to place.
function foldFamilies(blocks){
  const folded=new Map(), cards=new Set();
  const out=blocks.map(block=>{
    const [root,...rest]=block; if (rest.length<=FAMILY_MAX) return block;
    const card=countCard(root), open=openFamilies.has(root.id), extra=rest.slice(FAMILY_MAX-1);
    card.data={root, open, hidden:extra, total:rest.length}; cards.add(card);
    if (!open) for (const n of extra) folded.set(n,card);
    return [...block.slice(0,FAMILY_MAX), card, ...(open?extra:[])];
  });
  for (const n of nodes.values()) if (n.kind==="session") setFolded(n,folded.get(n));
  for (const n of nodes.values()) if (n.kind==="fold") showCount(n,cards.has(n));
  return out;
}
function showCount(card,used){
  card.hidden=!used; card.g.style.display=used ? "" : "none";
  const rootId=card.id.slice("fold:".length);
  if (used) renderBox(card);
  if (used && !card.data.open) ensureEdge(rootId,card.id,{kind:"link",label:"Task",tag:"fold"});
  else removeEdge(edgeKey(rootId,card.id,"fold"));
}
