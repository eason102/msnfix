# msnfix

讓 MSN 新聞連結在 Discord 顯示 embed 預覽的 OG-tag 代理服務。

## 背景

MSN 文章頁對一般 user agent（包含 Discord 的連結預覽爬蟲）只回傳 JS shell，
沒有 og: tag，所以貼上 MSN 連結不會有預覽卡片。但 MSN 對搜尋引擎爬蟲
（Googlebot／Bingbot UA）會回傳完整預渲染 HTML，內含完整 og: tag。

本服務在中間攔截：

- **一般瀏覽器 UA** → 302 導向原文
- **爬蟲 UA**（Discord 等）→ 用爬蟲 UA 抓原文、抽出 og: tag，
  回傳最小化 embed 頁面；`og:url` 指回原文，Discord 的 embed 連結會指向原文

Discord 預覽改用 Components V2（`discord:component-embed`；payload 超過 3000 bytes 會自動縮短描述→去圖），並保留 OG tag 作為後備。

## 網址格式

把 MSN 網址的 domain 換成你的服務網域即可（路徑原樣保留）：

```
https://www.msn.com/zh-tw/autos/.../ar-AA2j3MGb
→ https://<你的網域>/zh-tw/autos/.../ar-AA2j3MGb
```

備用表單（主機需在 ALLOW_HOSTS 內）：

```
https://<你的網域>/?url=<URL-encoded 原文網址>
```

## 部署

服務設計上就是要給 Discord 爬蟲存取，因此需要放在公開、沒有 bot 防護的網域後面。

```bash
git clone https://github.com/eason102/msnfix.git
cd msnfix
docker compose up -d --build
```

預設監聽 8090 埠（compose 綁 `127.0.0.1:8090`），可調整 `compose.yaml` 的 ports 映射，或在前端放 reverse proxy 指向你的網域。

## 設定（env）

| 變數 | 預設 | 說明 |
|---|---|---|
| `PORT` | `8090` | 監聽埠 |
| `ALLOW_HOSTS` | `www.msn.com,msn.com` | `?url=*** 表單允許的主機（逗號分隔） |
| `CACHE_TTL` | `3600` | embed 結果快取秒數 |

抓取 MSN 時依序使用 Googlebot、Bingbot UA；抓取失敗時 fallback 302 到原文。

## License

[MIT](LICENSE)