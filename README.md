# 新聞 → 宏觀經濟傳導圖（靜態網頁）

把 server 實時接收的新聞，用關鍵詞評分對應到 **lo2cin4 宏觀經濟傳導圖**（186 節點 / 526 邊 / 53 情境）的因果鏈。

- 純靜態，無 build step：`public/index.html` 直接 fetch `public/data/*.json`
- 資料快照：`snapshot.json`（generated_at = 2026-12-29 16:27 HKT，24h 窗口 2,869 條 / 199 命中）
- 傳導圖資料版本：2026-09-05

## 本地預覽

```bash
cd public
python3 -m http.server 8877 --bind 127.0.0.1
# http://127.0.0.1:8877/index.html
```

## 免責

研究方向工具，不構成投資建議。每條邊都有成立條件；箭頭只代表方向，不代表必然發生。
關鍵詞評分為啟發式，非語義理解。
