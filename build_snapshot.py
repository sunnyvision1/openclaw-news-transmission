#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每小時更新：新聞 -> 宏觀傳導圖 snapshot + 產品影響層。

流程：
  1. 由 server_package/flash.db 讀最近 HOURS 小時新聞
  2. 用 news_transmission.score_news 配對 53 個情境
  3. 對每個情境，在傳導圖子圖上由源頭 BFS，計出可到達的「產品/資產」節點
     （產品層 = nodes 內 area 屬 PRODUCT_AREAS 的 35 個 node）
  4. 寫 public/data/snapshot.json
  5. 寫 public/data/impacts.json（每情境：受影響產品 + 方向 + 路徑 + 條件）

用法：
    python3 build_snapshot.py            # 只重生資料
    python3 build_snapshot.py --deploy   # 重生 + git 交 git agent(print 指令) + vercel deploy

定位：條件式推論，研究方向工具，不構成投資建議。
"""
import argparse
import collections
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone

SITE_DIR = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.join(os.path.dirname(SITE_DIR), "server_package")
DB_PATH = os.path.join(SERVER_DIR, "flash.db")
DATA_DIR = os.path.join(SITE_DIR, "public", "data")

CST = timezone(timedelta(hours=8))
HOURS = 24

PRODUCT_AREAS = {"us_treasuries", "fx", "gold", "energy", "equities", "equity_exposures"}

# 產品層中文名（node label -> 對用戶講嘅「產品」講法）
PRODUCT_KIND = {
    "us_treasuries": "債券",
    "fx": "外匯",
    "gold": "黃金",
    "energy": "能源商品",
    "equities": "股票",
    "equity_exposures": "股票",
}


def load_json(name):
    with open(os.path.join(DATA_DIR, name), encoding="utf-8") as f:
        return json.load(f)


def load_news(hours=HOURS):
    con = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True)
    con.row_factory = sqlite3.Row
    cutoff = (datetime.now(CST) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    rows = con.execute(
        "select id, source, pub_time, content, full_content, impact from items "
        "where pub_time >= ? order by pub_time desc", (cutoff,)
    ).fetchall()
    con.close()
    return rows


def score_news(text, scenario_map, neg_words):
    import re
    low = text.lower()
    out = []
    for key, rule in scenario_map.items():
        hits = []
        score = 0
        for kw in rule["kw"]:
            term, w = (kw if isinstance(kw, tuple) else (kw, 2))
            if term.lower() in low:
                if re.fullmatch(r"[a-z]{2,3}", term) and not re.search(r"\b%s\b" % re.escape(term), low):
                    continue
                hits.append(term)
                score += w
        for bad in neg_words.get(key, []):
            if bad.lower() in low:
                score -= 4
                hits.append("!" + bad)
        if score > 0:
            out.append((key, score, hits))
    out.sort(key=lambda x: (-x[1], x[0]))
    return out


def build_impacts(nodes, edges, scenarios):
    """每個情境 -> 可到達產品節點的清單（含反向方向同最短路徑）。"""
    node_by_id = {n["id"]: n for n in nodes}
    edge_by_id = {e["id"]: e for e in edges}
    products = {n["id"] for n in nodes if n.get("area") in PRODUCT_AREAS}

    impacts = {}
    for skey, sc in scenarios.items():
        # 保持 edgeIds 原始順序（唔用 set，避免每次跑次序都變）
        ids = list(dict.fromkeys(sc.get("edgeIds") or []))
        sub = [edge_by_id[i] for i in ids if i in edge_by_id]
        by_source = collections.defaultdict(list)
        targets = set()
        for e in sub:
            by_source[e["source"]].append(e)
            targets.add(e["target"])
        starts = []
        for e in sub:
            if e["source"] not in targets and e["source"] not in starts:
                starts.append(e["source"])

        # BFS：記低到達每個節點的最短路徑（edge 序列）
        path_to = {}
        q = collections.deque()
        for s in starts:
            q.append((s, []))
        while q:
            cur, path = q.popleft()
            if cur in path_to:
                continue
            path_to[cur] = path
            for e in by_source.get(cur, []):
                nxt = e["target"]
                if nxt not in path_to:
                    q.append((nxt, path + [e]))

        prods = []
        for pid in path_to:
            if pid not in products:
                continue
            p = path_to[pid]
            n = node_by_id.get(pid, {})
            # 最後一條邊的方向 = 對該產品的作用方向
            direction = p[-1]["direction"] if p else None
            prods.append({
                "node": pid,
                "label": n.get("label", pid),
                "area": n.get("area"),
                "kind": PRODUCT_KIND.get(n.get("area"), "其他"),
                "direction": direction,          # up / down
                "wave": p[-1]["wave"] if p else None,
                "hops": len(p),
                # 路徑只存 edge id（詳情在 edges.json，唔重复存 mechanism/conditions）
                "path": [e["id"] for e in p],
            })
        # 排序要完全確定性（hops -> label -> node）
        prods.sort(key=lambda x: (x["hops"], x["label"], x["node"]))
        impacts[skey] = {
            "label": sc.get("label", skey),
            "family": sc.get("family"),
            "trigger": sc.get("trigger"),
            "products": prods,
        }
    return impacts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--deploy", action="store_true")
    ap.add_argument("--hours", type=int, default=HOURS)
    args = ap.parse_args()

    sys.path.insert(0, SERVER_DIR)
    import news_transmission as nt

    nodes = load_json("nodes.json")
    edges = load_json("edges.json")
    scenarios = load_json("scenarios.json")

    rows = load_news(args.hours)
    items = []
    total = 0
    for r in rows:
        total += 1
        content = r["content"] or ""
        body = content + (" " + (r["full_content"] or "")[:400] if r["full_content"] else "")
        matches = nt.score_news(body, nt.SCENARIO_KEYWORDS)[:3]
        if not matches:
            continue
        items.append({
            "id": r["id"],
            "pub_time": r["pub_time"],
            "source": r["source"],
            "content": content[:400],
            "forward_looking": bool(nt.FORWARD_RE.search(content + " " + (r["full_content"] or ""))),
            # 來源自己標註的「已發生」影響（多數係財經日曆數據：利空/利多 某商品）
            "impact": (r["impact"] or "").strip(),
            "matches": [
                {"scenario": k, "topic": nt.SCENARIO_KEYWORDS[k]["topic"], "score": s, "hits": h}
                for k, s, h in matches
            ],
        })

    now = datetime.now(CST)
    snapshot = {
        "generated_at": now.isoformat(timespec="seconds"),
        "window_hours": args.hours,
        "total_items": total,
        "matched_items": len(items),
        "graph_version": "2026-09-05",
        "items": items,
        "timezone": "Asia/Hong_Kong",
    }
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(os.path.join(DATA_DIR, "snapshot.json"), "w", encoding="utf-8") as f:
        json.dump(snapshot, f, ensure_ascii=False, separators=(",", ":"))

    impacts = build_impacts(nodes, edges, scenarios)
    with open(os.path.join(DATA_DIR, "impacts.json"), "w", encoding="utf-8") as f:
        json.dump(impacts, f, ensure_ascii=False, separators=(",", ":"))

    print("generated_at=%s total=%d matched=%d scenarios_with_products=%d"
          % (snapshot["generated_at"], total, len(items),
             sum(1 for v in impacts.values() if v["products"])))

    if args.deploy:
        print("\n下一步（交 git agent commit + push）：")
        print("  cd %s && git add -A && git commit -m 'hourly snapshot update' && git push" % SITE_DIR)
        print("再 Vercel deploy：")
        print("  cd %s && XDG_DATA_HOME=/home/node/.openclaw/state npx --yes vercel@latest deploy --prod --yes --token <TOKEN>" % SITE_DIR)


if __name__ == "__main__":
    main()