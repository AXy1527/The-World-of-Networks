"""search.py —— 全网检索与抓取（DeepSeek Search/Fetch 主通道，Bing 兜底）。

只做“拿到候选”：归一化 URL/时间/正文，过滤低价值与明显不相关；去重与入库在 collect.py。
测试注入 transport=(method, url, payload, headers) -> dict|str，不发网络请求。
"""
from __future__ import annotations

import base64
import hashlib
import html as html_lib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

from . import config, env
from wlp.agents.llm import settings as llm_settings

UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36'
TRACKING = {'utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content', 'spm', 'from',
            'source', 'ref', 'referrer', 'fr', 'share_token', 'scene', 'clicktime', 'gclid', 'fbclid'}
GENERIC = {'公司', '企业', '产业', '产业链', '行业', '最新', '动态', '进展', '新闻', '消息', '发布', 'AI', '人工智能',
           '全球', '中国', '美国', '市场', '技术', '产品', 'model', 'news', 'latest', 'update'}


def _cfg() -> dict:
    return config().get('provider') or {}


def _key() -> str:
    k = env('DEEPSEEK_SEARCH_API_KEY') or env('DEEPSEEK_API_KEY')
    if k:
        return k
    # 允许与 LLM 共用同一个 DeepSeek key
    try:
        s = llm_settings()
        if 'deepseek' in (s.get('base_url') or '').lower():
            return s.get('api_key') or ''
    except Exception:
        pass
    return ''


def _base() -> str:
    return (env('DEEPSEEK_SEARCH_API_BASE') or _cfg().get('search_base') or 'https://api.deepseek.com').rstrip('/')


def _tools_url(path: str) -> str:
    b = _base()
    return b + path if b.endswith('/v1') else b + '/v1' + path


def _provider() -> str:
    p = (env('WEB_SEARCH_PROVIDER') or _cfg().get('name') or 'auto').strip().lower()
    if p not in {'auto', 'deepseek', 'bing'}:
        p = 'auto'
    if p == 'auto':
        return 'deepseek' if _key() else 'bing'
    if p == 'deepseek' and not _key():
        return 'bing'
    return p


def _with_after(query: str, since: str | None) -> str:
    if not since or re.search(r'\bafter:', query, re.I):
        return query
    suffix = f' after:{since}'
    return f'{query[: max(1, 160 - len(suffix))].rstrip()}{suffix}'


def _http(method: str, url: str, payload: dict | None = None, headers: dict | None = None,
          timeout: float = 20, transport=None):
    if transport is not None:
        return transport(method, url, payload or {}, headers or {})
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers=dict({'User-Agent': UA}, **(headers or {})))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}) if env('WLP_NO_PROXY') else urllib.request.ProxyHandler())
    with opener.open(req, timeout=timeout) as r:
        raw = r.read()
        try:
            return json.loads(raw)
        except ValueError:
            return raw.decode(r.headers.get_content_charset() or 'utf-8', 'replace')


def parse_time(raw: str, default_date: str | None = None) -> tuple[str | None, str | None, int]:
    """返回 (published_at, published_date, estimated)。过期/无法解析时用 default_date。"""
    s = re.sub(r'\s+', ' ', str(raw or '')).strip()
    if not s:
        if default_date:
            return default_date + 'T00:00:00', default_date, 1
        return None, None, 1
    t = s.replace('年', '-').replace('月', '-').replace('日', '')
    m = re.search(r'(20\d{2})-(\d{1,2})-(\d{1,2})', t)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return d.isoformat() + 'T00:00:00', d.isoformat(), 0
        except ValueError:
            pass
    m = re.search(r'(\d{1,2})-(\d{1,2})', t)
    if m and default_date:
        try:
            y = int(default_date[:4])
            d = date(y, int(m.group(1)), int(m.group(2)))
            if d > date.fromisoformat(default_date) + timedelta(days=180):
                d = date(y - 1, int(m.group(1)), int(m.group(2)))
            return d.isoformat() + 'T00:00:00', d.isoformat(), 0
        except ValueError:
            pass
    m = re.search(r'(\d+)\s*(分钟|小时|天)前', s)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {'分钟': timedelta(minutes=n), '小时': timedelta(hours=n), '天': timedelta(days=n)}[unit]
        d = (datetime.now(timezone.utc) - delta).date()
        return d.isoformat() + 'T00:00:00', d.isoformat(), 0
    if '昨天' in s or '昨日' in s:
        d = (datetime.now(timezone.utc) - timedelta(days=1)).date()
        return d.isoformat() + 'T00:00:00', d.isoformat(), 0
    if default_date:
        return default_date + 'T00:00:00', default_date, 1
    return None, None, 1


def _unwrap_bing(url: str) -> str:
    try:
        u = urllib.parse.urlsplit(url)
        if u.netloc.endswith('bing.com') and u.path == '/ck/a':
            q = urllib.parse.parse_qs(u.query)
            v = (q.get('u') or [''])[0]
            if v.startswith('a1'):
                raw = v[2:]
                raw += '=' * (-len(raw) % 4)
                dec = base64.urlsafe_b64decode(raw).decode('utf-8', 'replace')
                if dec.startswith('http'):
                    return dec
    except Exception:
        pass
    return url


def canonical_url(url: str) -> str:
    url = _unwrap_bing(str(url or '').strip())
    if not url.startswith(('http://', 'https://')):
        return ''
    u = urllib.parse.urlsplit(url)
    host = (u.hostname or '').lower().rstrip('.')
    if not host:
        return ''
    port = u.port
    netloc = host if not port or (u.scheme == 'http' and port == 80) or (u.scheme == 'https' and port == 443) else f'{host}:{port}'
    q = [(k, v) for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True) if k.lower() not in TRACKING]
    q.sort()
    path = re.sub(r'/+$', '', u.path) or '/'
    return urllib.parse.urlunsplit((u.scheme.lower(), netloc, path, urllib.parse.urlencode(q), ''))


def source_domain(url: str) -> str:
    try:
        h = (urllib.parse.urlsplit(url).hostname or '').lower()
        return re.sub(r'^www\.', '', h)
    except Exception:
        return ''


def is_http(url: str) -> bool:
    return str(url or '').startswith(('http://', 'https://'))


def is_safe_url(url: str) -> bool:
    """SSRF 基础防护：只允许 http/https，拒绝 localhost、私网字面量、file:。"""
    if not is_http(url):
        return False
    import ipaddress
    try:
        h = (urllib.parse.urlsplit(url).hostname or '').lower().rstrip('.')
    except Exception:
        return False
    if not h or h in {'localhost', 'localhost.localdomain'} or h.endswith(('.local', '.internal', '.localhost')):
        return False
    try:
        ip = ipaddress.ip_address(h)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified)
    except ValueError:
        return True


def is_low_value(url: str, title: str = '') -> bool:
    host = source_domain(url)
    for d in _cfg().get('low_value_domains') or []:
        if host == d or host.endswith('.' + d):
            return True
    path = urllib.parse.urlsplit(url).path or '/'
    if path == '/':
        return True
    if re.search(r'/(download|driver|login|register|signin|signup)(/|$)', path, re.I):
        return True
    t = str(title or '').strip()
    if re.search(r'(_百科|_百度百科|_搜狗百科|_360百科)$', t):
        return True
    if re.search(r'(免费注册|报名入口|展览会|展会|峰会|招聘|宣讲会|白皮书下载|报告下载|资料下载)', t):
        return True
    if re.match(r'^(I\.|II\.|Introduction|Abstract|References|Acknowledg)', t, re.I):
        return True
    if re.match(r'^\d{6}\s', t):      # 股票行情页标题（代码 + 名称）
        return True
    return False


def key_terms(label: str) -> list[str]:
    """从链/节点/企业/查询串里取检索词；去掉泛化词。"""
    parts = re.split(r'[\s/、,，;；:：()（）\-—·]+', str(label or ''))
    out = []
    for p in parts:
        p = p.strip()
        if len(p) >= 2 and p not in GENERIC and p.lower() not in GENERIC:
            out.append(p)
    return out[:8]


def is_relevant(title: str, content: str, terms: list[str]) -> bool:
    if not terms:
        return True
    text = f'{title or ""} {content or ""}'[:1200]
    low = text.lower()
    hits = 0
    title_hits = 0
    for t in terms:
        tl = t.lower()
        if tl in low:
            hits += 1
            if tl in (title or '').lower():
                title_hits += 1
    if len(terms) <= 2:
        return hits >= 1
    return title_hits >= 1 or hits >= 2


def title_norm(title: str) -> str:
    s = html_lib.unescape(re.sub(r'<[^>]+>', '', title or '')).strip()
    s = re.sub(r'[_\-|丨]\s*[^_\-|丨]{1,12}$', '', s)   # 常见站点后缀
    s = re.sub(r'[\s　]+', '', s)
    s = re.sub(r'[\[\]【】()（）《》<>«»"\'“”‘’·,，.。!！?？:：;；/\\|_\-—]', '', s)
    return s.lower()


def simhash(text: str) -> tuple[int, int, int, int, int]:
    """CJK bigram + 拉丁词的 64 位 SimHash；返回 (hash, b0..b3)。"""
    s = re.sub(r'\s+', ' ', text or '')
    tokens = re.findall(r'[一-鿿]{2,}', s)
    grams = []
    for run in tokens:
        grams += [run[i:i + 2] for i in range(max(1, len(run) - 1))]
    grams += re.findall(r'[A-Za-z][A-Za-z0-9._-]{2,}', s.lower())
    if not grams:
        return 0, 0, 0, 0, 0
    v = [0] * 64
    for g in grams:
        h = int.from_bytes(hashlib.md5(g.encode()).digest()[:8], 'big')
        for i in range(64):
            v[i] += 1 if (h >> i) & 1 else -1
    h = 0
    for i in range(64):
        if v[i] > 0:
            h |= 1 << i
    signed = h - (1 << 64) if h >= (1 << 63) else h   # SQLite INTEGER 是有符号 64 位
    return signed, (h >> 0) & 0xFFFF, (h >> 16) & 0xFFFF, (h >> 32) & 0xFFFF, (h >> 48) & 0xFFFF


def hamming(a: int, b: int) -> int:
    mask = (1 << 64) - 1
    return bin(((int(a) & mask) ^ (int(b) & mask))).count('1')


class SearchClient:
    def __init__(self, transport=None, provider: str | None = None, timeout: float | None = None):
        self.transport = transport
        self.provider = provider or _provider()
        self.key = _key()
        self.timeout = timeout or float(_cfg().get('timeout_s') or 20)
        self.errors: list[str] = []
        self.calls = 0

    def _post(self, path: str, payload: dict) -> dict:
        headers = {'Authorization': f'Bearer {self.key}', 'Content-Type': 'application/json'}
        out = _http('POST', _tools_url(path), payload, headers, self.timeout, self.transport)
        return out if isinstance(out, dict) else {}

    def search(self, query: str, limit: int = 6, since: str | None = None,
               default_date: str | None = None) -> list[dict]:
        q = _with_after(query, since)
        if self.provider == 'deepseek':
            try:
                data = self._post('/tools/search', {'query': q, 'count': max(limit * 2, 10), 'need_content': True})
                self.calls += 1
                return [r for r in (self._map_deepseek(row, default_date) for row in (data.get('results') or [])) if r]
            except Exception as exc:
                self.errors.append(f'deepseek({query[:40]}): {str(exc)[:160]}')
                self.provider = 'bing'
        return self._search_bing(query, limit, default_date)

    def _map_deepseek(self, row: dict, default_date: str | None) -> dict | None:
        url = str(row.get('url') or '').strip()
        if not is_http(url):
            return None
        try:
            score = float(row.get('rerank_score') or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        pub_at, pub_date, est = parse_time(str(row.get('date') or ''), default_date)
        return dict(title=html_lib.unescape(str(row.get('title') or ''))[:300],
                    url=url, canonical=canonical_url(url),
                    snippet=str(row.get('snippet') or row.get('summary') or '')[:600],
                    summary=str(row.get('summary') or '')[:1200],
                    text=str(row.get('content') or ''),
                    source=str(row.get('site_name') or source_domain(url)),
                    provider='deepseek_search', date=str(row.get('date') or ''),
                    published_at=pub_at, published_date=pub_date, date_estimated=est,
                    score=score, authority=row.get('authority'))

    def _search_bing(self, query: str, limit: int, default_date: str | None) -> list[dict]:
        from bs4 import BeautifulSoup
        params = {'q': query, 'mkt': 'zh-CN', 'setlang': 'zh-CN'}
        last = None
        for base in ('https://cn.bing.com/search', 'https://www.bing.com/search'):
            url = base + '?' + urllib.parse.urlencode(params)
            try:
                raw = _http('GET', url, None, {'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8'},
                            12, self.transport)
                self.calls += 1
                if isinstance(raw, bytes):
                    raw = raw.decode('utf-8', 'replace')
                if not isinstance(raw, str):
                    continue
                soup = BeautifulSoup(raw, 'html.parser')
                out = []
                for block in soup.select('li.b_algo'):
                    a = block.select_one('h2 a')
                    if not a or not a.get('href'):
                        continue
                    url0 = str(a['href'])
                    if not is_http(url0):
                        continue
                    date_el = block.select_one('.news_dt, .b_algoSlug')
                    pub_at, pub_date, est = parse_time(date_el.get_text(' ', strip=True) if date_el else '', default_date)
                    snippet = block.select_one('.b_caption p, p')
                    out.append(dict(title=a.get_text(' ', strip=True)[:300], url=url0, canonical=canonical_url(url0),
                                    snippet=(snippet.get_text(' ', strip=True) if snippet else '')[:600],
                                    summary='', text='', source=source_domain(url0), provider='bing',
                                    date=date_el.get_text(' ', strip=True) if date_el else '',
                                    published_at=pub_at, published_date=pub_date, date_estimated=est,
                                    score=0.0, authority=None))
                if out:
                    return out[:limit]
            except Exception as exc:
                last = str(exc)[:160]
        if last:
            self.errors.append(f'bing({query[:40]}): {last}')
        return []

    def fetch(self, url: str) -> tuple[str, str]:
        """返回 (正文, content_source)。DeepSeek Fetch 优先，HTML 兜底。"""
        if not is_safe_url(url):
            return '', 'unsafe'
        if self.provider == 'deepseek' and self.key:
            try:
                data = self._post('/tools/fetch', {'url': url})
                self.calls += 1
                text = str(data.get('content') or '')
                if len(text) >= 80:
                    return text, 'deepseek_fetch'
            except Exception as exc:
                self.errors.append(f'fetch({url[:60]}): {str(exc)[:140]}')
        from .fetch import fetch_html
        text = fetch_html(url, timeout=self.timeout, transport=self.transport)
        return text, 'html' if text else ''
