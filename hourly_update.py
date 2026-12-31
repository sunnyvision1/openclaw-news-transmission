#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每小時更新嘅 worker（由 automation 叫）。

做三件事：
  1. python3 build_snapshot.py            ← 由 flash.db 重生 snapshot + impacts
  2. 有變（git status 有 M/??）先至繼續
  3. 用 git agent 嘅流程：呢個 script 只負責 print 出要 commit 嘅檔案清單，
     commit/push 交返 main 或 git agent 做（script 唔自己跑 git）。

輸出最後一行係 machine-readable：
  CHANGED <files>   或  NOCHANGE   或  STALE <reason>

STALE gate（2026-12-30 採集器停擺事故後加）：如果 flash.db 最新 pub_time 太舊，
就唔可以當成功匯報（會 exit 2，印 STALE）。事故詳情：server.py 死咗 14 個鐘，
hourly_update 照跑照印 CHANGED，睇落一切正常，所以無人發現。

注意：Vercel token 唔寫入呢個 script；由 caller（automation payload）用環境
變數 VERCEL_TOKEN 傳入，再跑 vercel deploy。
"""
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone

SITE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(SITE_DIR, "public", "data")
SERVER_DIR = os.path.join(os.path.dirname(SITE_DIR), "server_package")
DB_PATH = os.path.join(SERVER_DIR, "flash.db")

# flash.db 嘅 items.pub_time 係 HKT（UTC+8），唔係 UTC：
#   例：pub_time '2026-12-30 14:33:25' 對應 created_at '2026-12-30 06:33:25'（UTC）。
# build_snapshot.py 亦係用 CST(UTC+8) 去比 pub_time。用錯 UTC 會少計 8 個鐘，
# 咁就算 source 停咗 8 個鐘都會當 fresh —— 正好重演 12-30 事故。
HKT = timezone(timedelta(hours=8))

# 最新新聞超過幾分鐘就當 STALE。正常採集器活躍時最新新聞只會落後幾分鐘。
# 設 90 分鐘：避開夜間新聞稀缺時段（12-30 14:33 前仍有 jin10 持續入庫）。
STALE_AFTER_MIN = 90


def run(cmd, **kw):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, **kw)


def latest_news_age_min():
    """Return (status, pub_time_str, age_minutes).

    status: "ok" | "missing_db" | "db_error" | "no_rows" | "unparsed"
    """
    if not os.path.exists(DB_PATH):
        return ("missing_db", None, None)
    con = None
    try:
        con = sqlite3.connect("file:%s?mode=ro" % DB_PATH, uri=True, timeout=5)
        row = con.execute("select max(pub_time) from items").fetchone()
    except Exception as e:  # noqa
        return ("db_error", str(e)[:120], None)
    finally:
        if con is not None:
            con.close()
    if not row or not row[0]:
        return ("no_rows", None, None)
    raw = str(row[0]).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"):
        try:
            dt = datetime.strptime(raw[:26], fmt).replace(tzinfo=HKT)
            age = round((datetime.now(HKT) - dt).total_seconds() / 60.0, 1)
            return ("ok", raw, age)
        except Exception:
            continue
    return ("unparsed", raw, None)


def stale_gate():
    """Return None if fresh, else a human-readable reason string."""
    status, raw, age = latest_news_age_min()
    if status == "missing_db":
        return "flash.db not found at %s" % DB_PATH
    if status == "db_error":
        return "cannot read flash.db (%s)" % raw
    if status == "no_rows":
        return "flash.db has no news rows at all"
    if status == "unparsed":
        return "cannot parse newest pub_time=%r (expected HKT 'YYYY-MM-DD HH:MM:SS')" % raw
    if age >= STALE_AFTER_MIN:
        return "flash.db newest news %s is %.0f min old (threshold %d min)" % (raw, age, STALE_AFTER_MIN)
    return None


def main():
    stale = stale_gate()
    if stale:
        print("STALE " + stale)
        print("STALE 唔會 build/commit/deploy：新聞來源已停，出嘅 snapshot 只會係舊資料重印。")
        sys.exit(2)

    r = run("cd %s && python3 build_snapshot.py" % SITE_DIR)
    if r.returncode != 0:
        print("BUILD_FAILED", r.stdout[-2000:], r.stderr[-2000:])
        sys.exit(1)

    st = run("cd %s && git status --porcelain -- public/data public/index.html build_snapshot.py hourly_update.py" % SITE_DIR)
    changed = [l for l in st.stdout.splitlines() if l.strip()]
    if not changed:
        print("NOCHANGE")
        return

    print("CHANGED " + " | ".join(changed))
    # 留一個 summary 給 caller 讀
    try:
        snap = json.load(open(os.path.join(DATA, "snapshot.json"), encoding="utf-8"))
        imp = json.load(open(os.path.join(DATA, "impacts.json"), encoding="utf-8"))
        with_products = sum(1 for v in imp.values() if v.get("products"))
        print("SUMMARY generated_at=%s total=%d matched=%d scenarios_with_products=%d"
              % (snap["generated_at"], snap["total_items"], snap["matched_items"], with_products))
    except Exception as e:  # noqa
        print("SUMMARY_ERROR " + str(e))


if __name__ == "__main__":
    main()