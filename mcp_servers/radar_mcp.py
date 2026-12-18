from __future__ import annotations

import csv
import io
import os
from datetime import datetime, timezone
from typing import Any

import httpx


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_google_autocomplete(query: str, limit: int = 8) -> dict[str, Any]:
    """Fetch raw Google Autocomplete suggestions for demand signals."""
    cleaned = (query or "").strip()
    if not cleaned:
        return {"source": "google_autocomplete", "query": query, "collected_at": _now_iso(), "suggestions": []}

    url = "https://suggestqueries.google.com/complete/search"
    params = {"client": "firefox", "q": cleaned}
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            payload = resp.json()
        suggestions = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
        return {
            "source": "google_autocomplete",
            "query": cleaned,
            "collected_at": _now_iso(),
            "suggestions": [str(s) for s in suggestions[:limit]],
        }
    except Exception as exc:
        return {
            "source": "google_autocomplete",
            "query": cleaned,
            "collected_at": _now_iso(),
            "suggestions": [],
            "error": str(exc)[:300],
        }


def get_trends_momentum(keyword: str, geo: str = "US") -> dict[str, Any]:
    """Fetch Google Trends daily/interest feed if reachable; never fabricates scores."""
    cleaned = (keyword or "").strip()
    url = "https://trends.google.com/trends/api/dailytrends"
    params = {"hl": "en-US", "tz": "-300", "geo": geo, "ns": "15"}
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            text = resp.text
        prefix = ")]}',"
        if text.startswith(prefix):
            text = text[len(prefix):]
        return {
            "source": "google_trends",
            "keyword": cleaned,
            "geo": geo,
            "collected_at": _now_iso(),
            "raw_length": len(text),
            "reachable": True,
        }
    except Exception as exc:
        return {
            "source": "google_trends",
            "keyword": cleaned,
            "geo": geo,
            "collected_at": _now_iso(),
            "reachable": False,
            "error": str(exc)[:300],
        }


def search_threads_painpoints(query: str, limit: int = 10) -> dict[str, Any]:
    """Query Meta Threads API if configured; returns raw evidence snippets only."""
    token = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()
    cleaned = (query or "").strip()
    if not token or not cleaned:
        return {
            "source": "threads_search",
            "query": cleaned,
            "collected_at": _now_iso(),
            "posts": [],
            "note": "Threads API token not configured or empty query; skip synthetic posts.",
        }

    url = "https://graph.threads.net/v1.0/keyword_search"
    params = {
        "q": cleaned,
        "search_type": "TOP",
        "fields": "id,text,timestamp",
        "limit": min(max(limit, 1), 25),
        "access_token": token,
    }
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
        posts = [
            {
                "id": item.get("id", ""),
                "text": (item.get("text") or "")[:280],
                "timestamp": item.get("timestamp", ""),
            }
            for item in (data.get("data") or [])
        ]
        return {
            "source": "threads_search",
            "query": cleaned,
            "collected_at": _now_iso(),
            "posts": posts,
        }
    except Exception as exc:
        return {
            "source": "threads_search",
            "query": cleaned,
            "collected_at": _now_iso(),
            "posts": [],
            "error": str(exc)[:300],
        }


def parse_csv_signals(csv_text: str) -> list[dict[str, str]]:
    """Optional helper for importing manual CSV demand exports cleanly."""
    reader = csv.DictReader(io.StringIO(csv_text or ""))
    return [dict(row) for row in reader]
