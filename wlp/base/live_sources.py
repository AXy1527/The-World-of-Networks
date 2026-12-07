"""Read-only live sources for the production news graph.

The platform usually reads the event library from JSONL / demo cluster files.
For production it can instead connect directly to the existing read-only
MongoDB article store and the Neo4j event-cluster graph:

  kind: mongo_articles   -> crawler_articles (status=INGESTED by default)
  kind: neo4j_clusters   -> EventCluster / EventMention / Episodic

Nothing here writes to the source systems, copies full text into the platform
database, or bypasses the `source_access` audit in ``wlp/base/sources.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import os


def _get(d: dict, path: str) -> Any:
    for key in path.split('.'):
        if not isinstance(d, dict):
            return None
        d = d.get(key)
    return d


def _iso(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat(timespec='seconds')
    return str(value)


def _env(spec: dict, key: str, default: str = '') -> str:
    return os.getenv(str(spec.get(f'{key}_env') or ''), '') or str(spec.get(key) or default)


def _mongo_articles(spec: dict) -> list[dict[str, Any]]:
    from pymongo import MongoClient

    uri = _env(spec, 'uri') or os.getenv('CRAWLER_MONGODB_URI', 'mongodb://mongodb:27017')
    database = _env(spec, 'database') or os.getenv('CRAWLER_MONGODB_DATABASE', 'graphiti_crawler')
    collection = str(spec.get('collection') or 'crawler_articles')
    limit = max(1, int(spec.get('limit') or 5000))
    fields = spec.get('fields') or {
        'id': 'article_id',
        'title': 'title',
        'content': 'content_raw',
        'publish_time': 'publish_time_utc',
        'url': 'canonical_url',
        'source': 'source_name',
    }
    query = dict(spec.get('filter') or {'status': 'INGESTED'})
    projection = {'_id': 0}
    for path in fields.values():
        projection[str(path).split('.')[0]] = 1

    client = MongoClient(uri, serverSelectionTimeoutMS=5000)
    try:
        cursor = (
            client[database][collection]
            .find(query, projection)
            .sort('publish_time_utc', -1)
            .limit(limit)
        )
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in cursor:
            rec = {name: _get(row, path) for name, path in fields.items()}
            rid = str(rec.get('id') or '').strip()
            if not rid or rid in seen:
                continue
            seen.add(rid)
            rec.update(
                id=rid,
                record='article',
                corpus=spec.get('key'),
                raw=None,
                content=str(rec.get('content') or ''),
                publish_time=_iso(rec.get('publish_time')),
                url=str(rec.get('url') or '').strip(),
                source=str(rec.get('source') or '').strip(),
            )
            out.append(rec)
        return out
    finally:
        client.close()


_CLUSTER_QUERY = """
MATCH (c:EventCluster)
WHERE coalesce(c.event_time_start, '') <> ''
  AND datetime(toString(c.event_time_start)) >= datetime($since)
OPTIONAL MATCH (c)-[:HAS_MENTION]->(m:EventMention)-[:FROM_EPISODE]->(ep:Episodic)
WITH c, collect(CASE WHEN m IS NULL THEN null ELSE {
  mention_id: m.mention_id,
  title: coalesce(ep.title, m.title, c.title, ''),
  content_excerpt: substring(toString(coalesce(ep.content, ep.raw_text, '')), 0, 600),
  publish_time: toString(coalesce(ep.publish_time, ep.valid_at, ep.created_at, c.event_time_start)),
  url: coalesce(ep.news_url, ''),
  source: coalesce(ep.news_source, ep.source, '')
} END) AS mentions
RETURN c.cluster_id AS cluster_id,
       coalesce(c.title, '') AS title,
       toString(c.event_time_start) AS event_time_start,
       coalesce(c.event_type, '') AS event_type,
       coalesce(c.subject, '') AS subject,
       coalesce(c.object, '') AS object,
       coalesce(c.fact_status, 'none') AS fact_status,
       coalesce(c.event_status, '') AS event_status,
       mentions
ORDER BY event_time_start DESC
LIMIT $limit
"""


def _neo4j_clusters(spec: dict) -> list[dict[str, Any]]:
    from neo4j import GraphDatabase

    uri = _env(spec, 'uri') or os.getenv('NEWS_GRAPH_NEO4J_URI') or os.getenv('GRAPHITI_NEWS_NEO4J_URI') or os.getenv('NEO4J_URI', '')
    user = _env(spec, 'user') or os.getenv('NEWS_GRAPH_NEO4J_USER') or os.getenv('NEO4J_USER', 'neo4j')
    password = _env(spec, 'password') or os.getenv('NEWS_GRAPH_NEO4J_PASSWORD') or os.getenv('NEO4J_PASSWORD', '')
    if not uri:
        raise RuntimeError('Neo4j URI is not configured (NEWS_GRAPH_NEO4J_URI)')
    days = max(1, int(spec.get('since_days') or 180))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec='seconds')
    limit = max(1, int(spec.get('limit') or 3000))

    driver = GraphDatabase.driver(uri, auth=(user, password), connection_timeout=5)
    try:
        with driver.session() as session:
            rows = [dict(row) for row in session.run(_CLUSTER_QUERY, since=since, limit=limit)]
    finally:
        driver.close()

    out: list[dict[str, Any]] = []
    for row in rows:
        cluster_id = str(row.get('cluster_id') or '').strip()
        if not cluster_id:
            continue
        mentions = [m for m in (row.get('mentions') or []) if isinstance(m, dict) and m.get('mention_id')]
        first = mentions[0] if mentions else {}
        title = str(row.get('title') or first.get('title') or '')
        content = '\n'.join(str(m.get('content_excerpt') or '') for m in mentions[:3])
        raw = {
            'cluster_id': cluster_id,
            'title': title,
            'event_time_start': row.get('event_time_start'),
            'event_type': row.get('event_type'),
            'subject': row.get('subject'),
            'object': row.get('object'),
            'status': row.get('fact_status') or 'none',
            'event_status': row.get('event_status') or '',
            'representative_mention_id': first.get('mention_id'),
            'mentions': mentions,
        }
        out.append(
            {
                'id': cluster_id,
                'title': title,
                'content': content,
                'publish_time': first.get('publish_time') or row.get('event_time_start') or '',
                'url': first.get('url') or '',
                'source': first.get('source') or '',
                'record': 'EventCluster',
                'raw': raw,
            }
        )
    return out


def load_live(kind: str, spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Load records for a live source kind. Read-only; raises on configuration errors."""
    if kind == 'mongo_articles':
        return _mongo_articles(spec)
    if kind == 'neo4j_clusters':
        return _neo4j_clusters(spec)
    raise ValueError(f'unknown live source kind: {kind}')
