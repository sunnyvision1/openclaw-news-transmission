#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每小時更新嘅 worker（由 automation 叫）。

做三件事：
  1. python3 build_snapshot.py            ← 由 flash.db 重生 snapshot + impacts
  2. 有變（git status 有 M/??）先至繼續
  3. 用 git agent 嘅流程：呢個 script 只負責 print 出要 commit 嘅檔案清單，
     commit/push 交返 main 或 git agent 做（script 唔自己跑 git）。

輸出最後一行係 machine-readable：
  CHANGED <files>   或  NOCHANGE

注意：Vercel token 唔寫入呢個 script；由 caller（automation payload）用環境
變數 VERCEL_TOKEN 傳入，再跑 vercel deploy。
"""
import json
import os
import subprocess
import sys

SITE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(SITE_DIR, "public", "data")


def run(cmd, **kw):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, **kw)


def main():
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