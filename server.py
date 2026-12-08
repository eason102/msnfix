#!/usr/bin/env python3
"""msnfix — OG-tag proxy so Discord shows link previews for MSN articles.

MSN serves a JS-only shell to normal user agents (including Discord's
crawler), so pasted MSN links get no embed. MSN *does* serve prerendered
HTML with full og: tags to search-engine crawlers (Googlebot/Bingbot UA).

This service sits in front:  https://<your-domain>/<same path as msn.com>
  - human user agent  -> 302 redirect to the original article
  - crawler user agent -> fetch the original with a crawler UA, extract
    og:* tags, and render a minimal embed page whose og:url points back
    to the original article (Discord links the embed to og:url).

URL forms:
  /<path...>            mirrored MSN path, e.g. /zh-tw/autos/.../ar-AA2j3MGb
  /?url=<encoded url>   explicit form (host must be in ALLOW_HOSTS)

Stdlib only. Env: PORT (default 8090), ALLOW_HOSTS (comma separated,
default www.msn.com,msn.com), FETCH_UA (default Googlebot), CACHE_TTL (s).
"""

import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

PORT = int(os.environ.get("PORT", "8090"))
ALLOW_HOSTS = [h.strip().lower() for h in os.environ.get(
    "ALLOW_HOSTS", "www.msn.com,msn.com").split(",") if h.strip()]
FETCH_UAS = [
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)",
]
CACHE_TTL = int(os.environ.get("CACHE_TTL", "3600"))
CACHE_MAX = 500
FETCH_TIMEOUT = 12

# User-agent substrings that mark a crawler/unfurler (render embed page).
# Real browsers never contain these.
BOT_MARKERS = (
    "bot", "facebook", "embed", "got/", "curl", "wget", "go-http", "yahoo",
    "generator", "whatsapp", "preview", "link", "proxy", "vkshare",
    "analyzer", "index", "crawl", "spider", "python", "cfnetwork", "node",
    "mastodon", "telegram", "slack", "discord", "line/", "pinterest",
    "reddit", " tumblr", "twitter", "discordapp",
)

META_RE = re.compile(
    r'<meta[^>]+(?:property|name)\s*=\s*["\'](og:[a-z0-9_]+:[a-z0-9_]+|og:[a-z0-9_]+|twitter:[a-z0-9_:]+)["\'][^>]*>',
    re.IGNORECASE)
ATTR_RE = re.compile(r'([a-z0-9_:.-]+)\s*=\s*["\']([^"\']*)["\']', re.IGNORECASE)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)

_cache: dict = {}
_cache_lock = Lock()


def is_bot(ua: str) -> bool:
    ua = ua.lower()
    return any(m in ua for m in BOT_MARKERS)


def extract_metas(body: str) -> dict:
    out = {}
    for m in META_RE.finditer(body):
        attrs = dict(ATTR_RE.findall(m.group(0)))
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        content = attrs.get("content", "")
        if key and content and key not in out:
            out[key] = html.unescape(content)
    return out


def fetch_page(url: str) -> str:
    last_err = None
    for ua in FETCH_UAS:
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": ua,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001 - try next UA
            last_err = e
    raise RuntimeError(f"fetch failed: {last_err}")


def get_cached(url: str):
    with _cache_lock:
        hit = _cache.get(url)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return hit[1]
        return None


def set_cached(url: str, value) -> None:
    with _cache_lock:
        if len(_cache) >= CACHE_MAX:
            oldest = min(_cache, key=lambda k: _cache[k][0])
            del _cache[oldest]
        _cache[url] = (time.time(), value)


def esc(s: str) -> str:
    return html.escape(s, quote=True)


MAX_COMPONENT_BYTES = 3000  # Discord rejects larger component-embed payloads
MD_SPECIAL = re.compile(r"([\\*_~`|>#\[\]])")


def md_escape(s: str) -> str:
    return MD_SPECIAL.sub(r"\\\1", s)


def _cut(s: str, n: int) -> str:
    return s if len(s) <= n else s[:max(n - 1, 0)].rstrip() + "\u2026"


def build_component(orig_url: str, title: str, desc: str, image: str,
                    site: str):
    """Discord Components V2 link preview (single Container) as JSON text.

    Shrinks description, then drops the image, until it fits the byte cap.
    """
    def make(d: str, img: str) -> str:
        children = [
            {"type": 10, "content": f"-# {md_escape(site)}"},
            {"type": 10,
             "content": f"### [{md_escape(_cut(title, 200))}]({orig_url})"},
        ]
        if d:
            children.append({"type": 10, "content": md_escape(d)})
        if img:
            children.append({"type": 14, "divider": False, "spacing": 2})
            children.append({"type": 12, "items": [{"media": {"url": img}}]})
        children.append({"type": 14, "divider": True, "spacing": 2})
        children.append({"type": 1, "components": [
            {"type": 2, "style": 5, "label": "在 MSN 閱讀", "url": orig_url}]})
        payload = {"component": {"type": 17, "accent_color": 0x0078D4,
                                 "components": children}}
        return json.dumps(payload, ensure_ascii=False,
                          separators=(",", ":")).replace("<", "\\u003c")

    for img in ([image, ""] if image else [""]):
        lo, hi, best = 0, len(desc), None
        while lo <= hi:
            mid = (lo + hi) // 2
            out = make(_cut(desc, mid) if mid else "", img)
            if len(out.encode("utf-8")) <= MAX_COMPONENT_BYTES:
                best, lo = out, mid + 1
            else:
                hi = mid - 1
        if best:
            return best
    return None


def render_embed(orig_url: str, metas: dict, page_title: str) -> str:
    title = metas.get("og:title") or page_title or "MSN"
    full_desc = metas.get("og:description") or ""
    desc = full_desc
    if len(desc) > 250:
        desc = desc[:250] + "..."
    image = metas.get("og:image") or ""
    site = metas.get("og:site_name") or "MSN"
    otype = metas.get("og:type") or "article"
    comp = build_component(orig_url, title, full_desc, image, site)

    tags = [
        f'<meta property="og:url" content="{esc(orig_url)}"/>',
        f'<meta property="og:type" content="{esc(otype)}"/>',
        f'<meta property="og:title" content="{esc(title)}"/>',
        f'<meta property="og:site_name" content="{esc(site)}"/>',
    ]
    if desc:
        tags.append(f'<meta property="og:description" content="{esc(desc)}"/>')
    if image:
        tags.append(f'<meta property="og:image" content="{esc(image)}"/>')
        tags.append('<meta name="twitter:card" content="summary_large_image"/>')
        tags.append(f'<meta name="twitter:image" content="{esc(image)}"/>')
    tags.append(f'<meta name="twitter:title" content="{esc(title)}"/>')
    if desc:
        tags.append(f'<meta name="twitter:description" content="{esc(desc)}"/>')
    if comp:
        tags.append('<script id="discord:component-embed" '
                    f'type="application/json">{comp}</script>')
    tags.append(f'<link rel="canonical" href="{esc(orig_url)}"/>')
    tags.append(f'<meta http-equiv="refresh" content="0;url={esc(orig_url)}"/>')

    return (
        "<!DOCTYPE html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\"/>"
        + "".join(tags)
        + f"</head><body><p>Redirecting to <a href=\"{esc(orig_url)}\">"
          "the original article</a>…</p></body></html>"
    )


class Handler(BaseHTTPRequestHandler):
    server_version = "msnfix/1.0"

    def log_message(self, fmt, *args):  # quieter, one-line logs
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _original_url(self):
        """Reconstruct the target URL from the request. None if not allowed."""
        parsed_query = urllib.parse.parse_qs(self.path.split("?", 1)[1]) \
            if "?" in self.path else {}
        explicit = (parsed_query.get("url") or [""])[0]
        if explicit:
            u = urllib.parse.urlsplit(explicit)
            if u.scheme in ("http", "https") and u.netloc.lower() in ALLOW_HOSTS:
                return explicit
            return None
        # mirrored path: host comes from the allowlist default
        host = ALLOW_HOSTS[0] if ALLOW_HOSTS else "www.msn.com"
        return "https://" + host + urllib.parse.quote(self.path, safe="/?&=%")

    def do_GET(self):  # noqa: N802
        if self.path in ("/", "/health"):
            if self.path == "/health":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status":"ok"}')
                return
            self.send_response(302)
            self.send_header("Location", "https://www.msn.com/zh-tw")
            self.end_headers()
            return

        orig = self._original_url()
        if orig is None:
            self.send_error(404, "Host not in allowlist")
            return

        if not is_bot(self.headers.get("User-Agent", "")):
            # Human: send straight to the article.
            self.send_response(302)
            self.send_header("Location", orig)
            self.end_headers()
            return

        cached = get_cached(orig)
        if cached is None:
            try:
                body = fetch_page(orig)
            except Exception as e:  # noqa: BLE001
                self.log_error("fetch error for %s: %s", orig, e)
                # Fall through to redirect so the user at least gets the article.
                self.send_response(302)
                self.send_header("Location", orig)
                self.end_headers()
                return
            metas = extract_metas(body)
            tm = TITLE_RE.search(body)
            page_title = html.unescape(tm.group(1)).strip() if tm else ""
            if not metas.get("og:title") and not page_title:
                self.send_response(404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<!DOCTYPE html><html><body>"
                                 b"<p>No preview data found.</p></body></html>")
                return
            rendered = render_embed(orig, metas, page_title)
            set_cached(orig, rendered)
        else:
            rendered = cached

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "public, max-age=300")
        self.end_headers()
        self.wfile.write(rendered.encode("utf-8"))


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[msnfix] listening on :{PORT}, allow hosts: {ALLOW_HOSTS}",
          flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()