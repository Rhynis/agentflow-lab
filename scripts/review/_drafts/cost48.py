"""Probe for PR #48: archived session cost equals agent_cost.py --by session (whole history)."""
import json, sys
h = json.load(open(sys.argv[1])); c = {r["key"]: r for r in json.load(open(sys.argv[2]))["rows"]}
rows = h if isinstance(h, list) else h.get("sessions", h.get("rows", []))
top = [r for r in rows if not r.get("parent") and r.get("agent") == "claude"]
diff = []; td = tc = 0.0
for r in top:
    cost = r.get("cost") or {}
    v = cost.get("total") if isinstance(cost, dict) else r.get("cost_usd")
    k = c.get(r["id"])
    if k is None or v is None:
        continue
    td += v; tc += k["cost_usd"] or 0
    if abs(v - (k["cost_usd"] or 0)) > 1e-6:
        diff.append((r["id"][:8], round(v, 4), round(k["cost_usd"] or 0, 4), r.get("archived")))
print(f"archive top-level claude sessions {len(top)}, CLI sessions {len(c)}; compared sum archive ${td:.4f} CLI ${tc:.4f}")
print("differing:", len(diff)); [print(" ", d) for d in diff[:10]]
