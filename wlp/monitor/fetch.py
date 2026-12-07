"""fetch.py —— 安全抓取网页正文（DeepSeek Fetch 失败后的兜底）。"""
from __future__ import annotations

import re
import urllib.parse
import urllib.request

from . import env

UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
MAX_BYTES = 2_500_000


def _get(url: str, timeout: float, transport=None):
    if transport is not None:
        return transport('GET', url, {}, {'User-Agent': UA})
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8'})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}) if env('WLP_NO_PROXY') else urllib.request.ProxyHandler())
    with opener.open(req, timeout=timeout) as r:
        ctype = (r.headers.get('Content-Type') or '').lower()
        if ctype and not any(x in ctype for x in ('text/html', 'text/plain', 'application/xhtml')):
            return '', r.geturl()
        raw = r.read(MAX_BYTES)
        return raw.decode(r.headers.get_content_charset() or 'utf-8', 'replace'), r.geturl()


def html_to_text(html: str) -> str:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup(['script', 'style', 'nav', 'header', 'footer', 'aside', 'noscript', 'svg']):
        tag.decompose()
    text = soup.get_text(' ')
    return re.sub(r'\s+', ' ', text).strip()


def fetch_html(url: str, timeout: float = 20, transport=None) -> str:
    from .search import is_safe_url
    if not is_safe_url(url):
        return ''
    try:
        html, final = _get(url, timeout, transport)
        if not is_safe_url(final):
            return ''
        if isinstance(html, bytes):
            html = html.decode('utf-8', 'replace')
        text = html_to_text(html) if isinstance(html, str) and '<' in html[:2000] else str(html or '')
        return text[:8000]
    except Exception:
        return ''
