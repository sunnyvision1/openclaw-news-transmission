#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新聞 → 具體報價標的（symbol）對應。

背景：傳導圖（lo2cin4 宏觀因果圖）的產品層節點係抽象概念
（「黃金價格」、「本幣匯價」、「黃金機會成本」），冇具體報價代號。
所以要用兩層規則判斷「呢條新聞影響邊個產品」：

  1) 情境層（matches.scenario -> impacts.products[].area）：
     gold / fx 區的產品出現，代表呢單新聞經傳導鏈會碰到黃金或外匯。
  2) 文字層（新聞內容 regex）：
     抓出具體幣種／商品（黃金、美元、日圓、歐元、英鎊、澳元…）去揀對應 symbol。

輸出：每條新聞一個 quotes list，每項 {symbol, label, source, area, basis}。
  - area: "gold" | "fx" | "usd_index"
  - basis: "content"（新聞內容直接提及）或 "scenario"（傳導鏈推論可能影響）
"""
import re

# -- 文字層：內容提及 ----------------------------------------------------
GOLD_RE = re.compile(r"黃金|金價|現貨金|金市|bullion|\bgold\b|\bXAU", re.I)

# 中文幣種 -> 對應「兌美元」的 symbol（USD/XXX 或 XXX/USD）
_CN_CCY = {
    "美元": "USD", "美金": "USD", "美匯": "USD",
    "歐元": "EUR", "歐羅": "EUR",
    "英鎊": "GBP", "日圓": "JPY", "日元": "JPY",
    "澳元": "AUD", "紐元": "NZD", "加元": "CAD", "瑞郎": "CHF",
    "人民幣": "CNY", "離岸人民幣": "CNH", "港元": "HKD", "港幣": "HKD",
    "韓元": "KRW",
}

# 英文幣種（word boundary）
_EN_CCY = {
    "dollar": "USD", "euro": "EUR", "pound": "GBP", "sterling": "GBP",
    "yen": "JPY", "aussie": "AUD", "kiwi": "NZD", "loonie": "CAD",
    "franc": "CHF", "yuan": "CNY",
}
# 「won」單字喺英文新聞太常見（won the vote/auction），只接受 "korean won"
_EN_CCY_FULL_ONLY = {"korean won": "KRW"}
# 英文幣種全稱（只抓「兌美元」/「對美元」語境會有更好準確度；保持簡單）
_EN_CCY_FULL = {
    "swiss franc": "CHF", "us dollar": "USD", "australian dollar": "AUD",
    "new zealand dollar": "NZD", "canadian dollar": "CAD", "japanese yen": "JPY",
    "british pound": "GBP", "chinese yuan": "CNY",
}

# 貨幣對 regex：EUR/USD、USDJPY、usd-jpy、USD/JPY
_PAIR_RE = re.compile(
    r"\b([A-Z]{3})\s*[/／\-]?\s*([A-Z]{3})\b", re.I)

# 主要貨幣（做交叉盤）
MAJORS = ("USD", "EUR", "JPY", "GBP", "AUD", "NZD", "CAD", "CHF", "CNY", "HKD")

# 每個幣對去向：「XXX 兌美元」= XXXUSD；美元兌 XXX = USDXXX
_CCY_TO_USD = {  # 非 USD 幣 -> symbol（該幣兌美元）
    "EUR": "EURUSD=X", "GBP": "GBPUSD=X", "AUD": "AUDUSD=X", "NZD": "NZDUSD=X",
    "JPY": "USDJPY=X", "CAD": "USDCAD=X", "CHF": "USDCHF=X", "CNY": "USDCNY=X",
    "HKD": "USDHKD=X", "KRW": "USDKRW=X", "SGD": "USDSGD=X",
}
_CCY_LABEL = {
    "EURUSD=X": "歐元/美元", "GBPUSD=X": "英鎊/美元", "AUDUSD=X": "澳元/美元",
    "NZDUSD=X": "紐元/美元", "USDJPY=X": "美元/日圓", "USDCAD=X": "美元/加元",
    "USDCHF=X": "美元/瑞郎", "USDCNY=X": "美元/人民幣", "USDHKD=X": "美元/港元",
    "USDKRW=X": "美元/韓元", "USDSGD=X": "美元/新加坡元",
    "DX-Y.NYB": "美元指數 DXY",
    "PAXGUSDT": "黃金 PAXG/USDT",
}

GOLD_SYMBOL = "PAXGUSDT"       # Binance PAXG（1 盎司黃金）
GOLD_LABEL = "黃金（PAXG/USDT）"
GOLD_SOURCE = "binance"
DXY_SYMBOL = "DX-Y.NYB"
DXY_SOURCE = "yahoo"


def _pair_symbol(a, b):
    """兩個貨幣 -> Yahoo symbol（兌美元優先）。"""
    a, b = a.upper(), b.upper()
    if a == "USD" and b in _CCY_TO_USD:
        return _CCY_TO_USD[b]
    if b == "USD" and a in _CCY_TO_USD:
        return _CCY_TO_USD[a]
    # 交叉盤：Yahoo 用 XXXYYY=X
    return "%s%s=X" % (a, b)


def symbols_from_text(text):
    """由新聞內容抓出具體產品 symbols。回傳 [(symbol, label, area, source, basis)]"""
    out = []
    seen = set()
    t = text or ""

    if GOLD_RE.search(t):
        if GOLD_SYMBOL not in seen:
            seen.add(GOLD_SYMBOL)
            out.append((GOLD_SYMBOL, GOLD_LABEL, "gold", GOLD_SOURCE, "content"))

    # 直接寫出貨幣對（EUR/USD、USDJPY）
    for m in _PAIR_RE.finditer(t):
        a, b = m.group(1).upper(), m.group(2).upper()
        if a in MAJORS and b in MAJORS and a != b:
            sym = _pair_symbol(a, b)
            if sym not in seen:
                seen.add(sym)
                out.append((sym, "%s/%s" % (a, b), "fx", "yahoo", "content"))

    # 中文幣種
    for cn, ccy in _CN_CCY.items():
        if cn in t and ccy in _CCY_TO_USD:
            sym = _CCY_TO_USD[ccy]
            if sym not in seen:
                seen.add(sym)
                out.append((sym, _CCY_LABEL.get(sym, sym), "fx", "yahoo", "content"))

    # 英文幣種（全稱先，再單字）
    low = t.lower()
    for en, ccy in list(_EN_CCY_FULL.items()) + list(_EN_CCY_FULL_ONLY.items()) + list(_EN_CCY.items()):
        # 用 word boundary，避免 "won the title" 誤配 USDKRW / "compound" 誤配 pound
        if re.search(r"\b" + re.escape(en) + r"\b", low) and ccy in _CCY_TO_USD:
            sym = _CCY_TO_USD[ccy]
            if sym not in seen:
                seen.add(sym)
                out.append((sym, _CCY_LABEL.get(sym, sym), "fx", "yahoo", "content"))
    return out


def symbols_from_scenarios(scenario_areas):
    """傳導鏈推論：情境產品層有 gold / fx 就補對應代理 symbol。

    scenario_areas: set of "gold" / "fx"
    """
    out = []
    if "gold" in scenario_areas:
        out.append((GOLD_SYMBOL, GOLD_LABEL, "gold", GOLD_SOURCE, "scenario"))
    if "fx" in scenario_areas:
        out.append((DXY_SYMBOL, _CCY_LABEL[DXY_SYMBOL], "usd_index", DXY_SOURCE, "scenario"))
    return out


def quote_targets(content, scenario_areas, max_targets=6):
    """合併文字層 + 情境層，去重；文字層優先（basis=content）。"""
    out = []
    seen = set()
    for item in symbols_from_text(content):
        if item[0] not in seen:
            seen.add(item[0])
            out.append(item)
    for item in symbols_from_scenarios(scenario_areas):
        if item[0] not in seen:
            seen.add(item[0])
            out.append(item)
    return out[:max_targets]


def labels():
    return dict(_CCY_LABEL)