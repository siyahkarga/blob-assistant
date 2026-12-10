"""
Blob Assistant — Web Search, URL Fetch & Playwright Browser Control (Research & Web Automation).
"""

from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET

import httpx

from capabilities.registry import ToolContext, tool
from config.settings import settings
from core.models import ToolResult

_NEWS_QUERY_RE = re.compile(
    r"\b(news|haber|haberler|haberleri|latest|güncel|guncel|son\s+dakika|breaking|today|bugün|bugun|202\d|headline|headlines|release|launched|duyuru)\b",
    re.I,
)
_DICT_SPAM_DOMAINS = (
    "dict.leo.org",
    "langenscheidt.com",
    "linguee.",
    "pons.com",
    "bab.la",
    "dict.cc",
    "tureng.com",
    "woerterbuch",
)
_TRANSLATE_INTENT_RE = re.compile(r"\b(translate|çevir|cevir|sözlük|sozluk|dictionary|übersetz|meaning)\b", re.I)


def _fetch_google_news_rss(query: str, max_results: int = 8) -> list[dict[str, str]]:
    """Fetch fresh real-time news headlines via Google News RSS (sorted newest-first, zero rate limits)."""
    q_clean = re.sub(r"\b202\d\b", "", query).strip() or query
    # IMPORTANT: Do NOT use `re.I` with Turkish `İ` (\u0130), because Python folds ASCII 'i' to 'İ'!
    is_tr = bool(re.search(r"[çğıöşüÇĞİÖŞÜ]", query)) or bool(
        re.search(r"\b(haber|haberler|haberleri|yapay\s+zeka|guncel|turkiye|son\s+dakika)\b", query, re.I)
    )
    hl, gl, ceid = ("tr", "TR", "TR:tr") if is_tr else ("en-US", "US", "US:en")
    url = (
        f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(q_clean)}"
        f"&hl={hl}&gl={gl}&ceid={ceid}"
    )
    items: list[tuple[float, dict[str, str]]] = []
    try:
        r = httpx.get(
            url,
            timeout=10.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) MyAssistant/2.0"},
        )
        if r.status_code != 200 or not r.text.strip():
            return []
        try:
            from defusedxml.ElementTree import fromstring as _safe_fromstring
        except ImportError:  # defusedxml is in requirements; plain expat still refuses external entities
            _safe_fromstring = ET.fromstring
        root = _safe_fromstring(r.text)
        for el in root.findall(".//item")[:40]:
            title = (el.findtext("title") or "").strip()
            link = (el.findtext("link") or "").strip()
            pub = (el.findtext("pubDate") or "").strip()
            src = (el.findtext("source") or "").strip()
            if not title:
                continue
            ts = 0.0
            if pub:
                try:
                    ts = parsedate_to_datetime(pub).timestamp()
                except Exception:
                    ts = 0.0
            items.append((ts, {"title": title, "href": link, "date": pub, "source": src}))
    except Exception:
        return []
    items.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in items[: max(1, min(12, int(max_results)))]]


@tool(
    name="web_search",
    description="İnternette güncel bilgi ve canlı haber arar (Google News RSS + DuckDuckGo). Araştırma, haber, belge ve fiyat/sürüm kontrolü için kullanılır.",
    group="web",
    timeout=30,
    parameters={
        "query": {"type": "string", "description": "Arama sorgusu", "required": True},
        "max_results": {"type": "integer", "description": "Maksimum sonuç sayısı (varsayılan 8)"},
        "topic": {"type": "string", "description": "auto (varsayılan), news veya web"},
    },
    keywords=["ara", "internet", "web", "güncel", "haber", "araştır"],
)
def web_search(query: str, max_results: int = 8, topic: str = "auto") -> str:
    limit = min(12, max(1, int(max_results or 8)))
    want_news = (topic or "auto").strip().lower() == "news" or bool(_NEWS_QUERY_RE.search(query or ""))
    allow_dict = bool(_TRANSLATE_INTENT_RE.search(query or ""))

    lines: list[str] = [f"🔍 Web Arama: {query}\n"]
    added = 0

    # 1. For news / latest / current-event queries, Google News RSS gives instant, unthrottled, timestamped headlines!
    if want_news:
        news_hits = _fetch_google_news_rss(query, max_results=limit)
        if news_hits:
            lines.append("📰 Güncel Haberler (Google News RSS):")
            for r in news_hits:
                added += 1
                meta = " • ".join(p for p in (r.get("source"), r.get("date")) if p)
                lines.append(f"{added}. **{r['title']}**{f' ({meta})' if meta else ''}\n   {r['href']}")

    # 2. Supplement (or run primary web search) with DuckDuckGo — filtering out German/dictionary spam!
    if added < limit:
        try:
            from duckduckgo_search import DDGS

            rem = max(3, limit - added)
            ddg_results: list[dict] = []
            with DDGS() as ddgs:
                if want_news and added == 0:
                    try:
                        ddg_results = list(ddgs.news(query, region="wt-wt", max_results=rem))
                    except Exception:
                        ddg_results = []
                if not ddg_results:
                    try:
                        ddg_results = list(ddgs.text(query, region="wt-wt", max_results=rem + 4))
                    except Exception:
                        ddg_results = []

            cleaned: list[dict] = []
            for r in ddg_results:
                href = str(r.get("href") or r.get("url") or "").strip()
                title = str(r.get("title") or "").strip()
                if not title:
                    continue
                if not allow_dict and any(dom in href.lower() for dom in _DICT_SPAM_DOMAINS):
                    continue
                cleaned.append(r)
                if len(cleaned) >= rem:
                    break

            if cleaned:
                if added > 0:
                    lines.append("\n🌐 Web Sonuçları:")
                for r in cleaned:
                    added += 1
                    href = str(r.get("href") or r.get("url") or "")
                    body = str(r.get("body") or r.get("date") or "")[:260]
                    lines.append(f"{added}. **{r.get('title', '')}**\n   {href}\n   {body}")
        except Exception as exc:
            if added == 0:
                return f"❌ Web arama hatası: {exc}"

    if added == 0:
        return f"Sonuç bulunamadı: {query}"
    return "\n".join(lines)


@tool(
    name="fetch_url",
    description="Bir web sayfasının metin içeriğini indirip temizleyerek okur.",
    group="web",
    timeout=25,
    parameters={"url": {"type": "string", "description": "HTTP/HTTPS adresi", "required": True}},
    keywords=["url", "link", "site", "sayfa", "oku", "araştır"],
)
async def fetch_url(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        async with httpx.AsyncClient(
            timeout=20.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) MyAssistant/2.0"},
        ) as client:
            r = await client.get(url)
            r.raise_for_status()
            html = r.text
        text = re.sub(r"<script[^>]*>.*?</script>", " ", html, flags=re.S | re.I)
        text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return f"🌐 {url}\n\n{text[:7000]}"
    except Exception as exc:
        return f"❌ Sayfa okunamadı ({url}): {exc}"


@tool(
    name="browser_open_and_extract",
    description="Gerçek tarayıcı (Playwright) ile JS-render edilmiş bir web sayfasını açar, ekran görüntüsü alır ve metnini/linklerini çıkarır.",
    group="browser",
    timeout=60,
    parameters={
        "url": {"type": "string", "description": "Açılacak URL", "required": True},
        "take_screenshot": {"type": "boolean", "description": "Ekran görüntüsü kaydedilsin mi?"},
    },
    keywords=["tarayıcı", "browser", "chrome", "site", "web", "sayfa"],
)
async def browser_open_and_extract(
    url: str, take_screenshot: bool = False, ctx: ToolContext | None = None
) -> ToolResult:
    from capabilities.browser_controller import browser_ctrl

    if ctx and ctx.bus:
        browser_ctrl.attach_bus(ctx.bus)
    try:
        st, body, shot = await browser_ctrl.navigate(url, save_tool_copy=bool(take_screenshot))
        summary = browser_ctrl._format_llm_snapshot(st, body)
        if take_screenshot and shot and shot.exists():
            return ToolResult(text=summary, attachment=shot, kind="image")
        return ToolResult(text=summary)
    except Exception as exc:
        return ToolResult.error(f"❌ Tarayıcı hatası: {exc}")
