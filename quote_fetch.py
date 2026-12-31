#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新聞前後 5 分鐘報價：抓 1 分鐘 K 線，計出 [pub_time-5min, pub_time+5min] 的價位。

資料來源（免費、免 key、已實測）：
  - 外匯 / 美元指數：Yahoo Finance chart API interval=1m
      https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1m&period1=&period2=
      可抓 8 日內 1 分鐘線；注意完整 Chrome UA 會被 429，短 UA "Mozilla/5.0" 正常。
  - 黃金：Yahoo 冇 XAUUSD 分鐘線（XAUUSD=X 404、GC=F 1m 回空白），改用
      Binance PAXGUSDT（PAX Gold：1 PAXG = 1 金衡盎司黃金，24/7 交易，有 1m K 線）。
      備援：Yahoo PAXG-USD。
      注意 PAXG 係代幣化黃金，價位對現貨金（XAUUSD）通常有細微溢價/折讓，
      所以輸出會標明 "PAXG/USDT（黃金 proxy）"，唔會當成 XAUUSD 現貨價。

設計原則：
  - 抓唔到就係 None，唔可以令 build_snapshot 死（例外全部包住）。
  - 有 TTL 快取：同一 symbol 同一日已經抓到整日 bars 就唔重抓。
  - 每個 bar 只取收盤價（收盤 = 該分鐘最後成交）。
"""
import json
import os
import subprocess
import time
import urllib.request
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".quote_cache")
UA = "Mozilla/5.0"   # 短 UA 先拿到 200；完整 Chrome UA 會被 Yahoo 429
WINDOW_MIN = 5
CACHE_TTL = 12 * 3600


def _curl_json(url, timeout=25):
    """GET JSON（urllib，快過開 curl 子進程）；遇到 429 / 網絡錯退避重試最多 3 次。"""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
            if body.startswith(b"{") or body.startswith(b"["):
                return json.loads(body)
            # 429 / HTML error page
            time.sleep(1.5 * (attempt + 1))
            continue
        except Exception:
            time.sleep(1.0 * (attempt + 1))
    return None


def _cache_path(symbol, day):
    safe = symbol.replace("/", "_").replace("=", "_").replace("^", "_")
    return os.path.join(CACHE_DIR, "%s_%s.json" % (safe, day))


def _cache_get(symbol, day):
    p = _cache_path(symbol, day)
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < CACHE_TTL:
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    return None


def _cache_merge(symbol, day, bars):
    """將新抓到的 bars 合并入快取（按 timestamp 去重）。"""
    try:
        old = _cache_get(symbol, day) or []
        m = {int(t): c for t, c in old}
        for t, c in bars:
            m[int(t)] = c
        merged = sorted(m.items())
        _cache_put(symbol, day, merged)
    except Exception:
        pass


def _fetched_window_cache_key(symbol, day):
    return os.path.join(CACHE_DIR, "_window_%s_%s.json" % (symbol.replace("/", "_").replace("=", "_").replace("^", "_"), day))


def _cache_put(symbol, day, bars):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(_cache_path(symbol, day), "w", encoding="utf-8") as f:
            json.dump(bars, f, separators=(",", ":"))
    except Exception:
        pass


def yahoo_bars(symbol, start_ts, end_ts):
    """Return [(ts_sec, close), ...] 1-minute bars from Yahoo chart API."""
    for host in ("query1", "query2"):
        url = ("https://%s.finance.yahoo.com/v8/finance/chart/%s"
               "?interval=1m&period1=%d&period2=%d" % (host, symbol, int(start_ts), int(end_ts)))
        d = _curl_json(url)
        try:
            r = d["chart"]["result"][0]
            ts = r.get("timestamp") or []
            q = (r.get("indicators", {}).get("quote") or [{}])[0]
            close = q.get("close") or []
            bars = [(int(t), float(c)) for t, c in zip(ts, close) if c is not None]
            if bars:
                return bars
        except Exception:
            continue
    return []


def binance_bars(symbol, start_ts, end_ts):
    """Return [(ts_sec, close), ...] 1-minute bars from Binance klines."""
    bars = []
    cur = int(start_ts) * 1000
    end_ms = int(end_ts) * 1000
    for _ in range(8):  # 每次 1000 分鐘，最多 8 次
        url = ("https://api.binance.com/api/v3/klines?symbol=%s&interval=1m"
               "&startTime=%d&endTime=%d&limit=1000" % (symbol, cur, end_ms))
        d = _curl_json(url)
        if not isinstance(d, list) or not d:
            break
        for k in d:
            try:
                bars.append((int(k[0]) // 1000, float(k[4])))
            except Exception:
                continue
        last = int(d[-1][0])
        if last + 60000 >= end_ms or len(d) < 1000:
            break
        cur = last + 60000
    return bars


def get_bars(source, symbol, start_ts, end_ts):
    """Cached bars covering [start_ts, end_ts] (epoch seconds).

    快取係「同一 symbol 同一日」一份，但每個抓取窗口都不同，所以唔可以用
    「cache 存在」就當命中 —— 要檢查 cache 內真係有覆蓋本次窗口的 bars。
    唔夠就再抓，然後 merge。
    """
    day = datetime.fromtimestamp(start_ts, CST).strftime("%Y%m%d")
    key = source + "__" + symbol
    cached = _cache_get(key, day) or []
    lo = start_ts - 120
    hi = end_ts + 120
    have = [(int(t), float(c)) for t, c in cached if lo <= t <= hi]

    # 新抓：只抓需要的窗口（前後各 1 小時已經夠，因為 quote_window 只睇 ±5 分鐘）
    fetch_lo = max(0, start_ts - 3600)
    fetch_hi = min(int(time.time()) + 60, end_ts + 3600)
    # 已抓窗口記錄（同一窗口唔重抓）
    wkey = _fetched_window_cache_key(key, day)
    done = []
    try:
        if os.path.exists(wkey):
            with open(wkey, encoding="utf-8") as f:
                done = json.load(f)
    except Exception:
        done = []
    covered = any(d0 <= fetch_lo and fetch_hi <= d1 for d0, d1 in done)
    if not covered:
        if source == "binance":
            bars = binance_bars(symbol, fetch_lo, fetch_hi)
        else:
            bars = yahoo_bars(symbol, fetch_lo, fetch_hi)
        if bars:
            _cache_merge(key, day, bars)
            have = sorted({t: c for t, c in have + bars}.items())
            try:
                done.append([fetch_lo, fetch_hi])
                os.makedirs(CACHE_DIR, exist_ok=True)
                with open(wkey, "w", encoding="utf-8") as f:
                    json.dump(done[-50:], f)
            except Exception:
                pass
    return have


def quote_window(bars, pub_ts, window_min=WINDOW_MIN):
    """計新聞前後 window_min 分鐘報價。

    之前 = pub_ts 之前 window_min 分鐘內最後一支 bar 的收盤
    之後 = pub_ts 之後 window_min 分鐘內第一支 bar 的收盤
    回傳 dict 或 None（唔夠數據就 None）。
    """
    if not bars:
        return None
    lo = pub_ts - window_min * 60
    hi = pub_ts + window_min * 60
    before = [(t, c) for t, c in bars if lo <= t <= pub_ts]
    after = [(t, c) for t, c in bars if pub_ts < t <= hi]
    if not before or not after:
        return None
    bt, bp = before[-1]
    at, ap = after[0]
    chg = ap - bp
    return {
        "before_ts": bt, "before": round(bp, 5),
        "after_ts": at, "after": round(ap, 5),
        "change": round(chg, 5),
        "change_pct": round(chg / bp * 100.0, 3) if bp else None,
        "window_min": window_min,
    }