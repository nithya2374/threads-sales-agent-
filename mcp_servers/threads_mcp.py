from __future__ import annotations

import os
import random
import time
from typing import Any

import httpx

from schemas.contracts import contains_any_url, validate_reply_4_utm


class ThreadsAuthOrRateLimitError(RuntimeError):
    """Raised on HTTP 401/403/429 so workflows halt without tight retry loops."""


class ThreadsClient:
    BASE_URL = "https://graph.threads.net/v1.0"

    def __init__(
        self,
        user_id: str | None = None,
        access_token: str | None = None,
        timeout_s: float = 30.0,
    ) -> None:
        self.user_id = (user_id or os.environ.get("THREADS_USER_ID", "")).strip()
        self.access_token = (access_token or os.environ.get("THREADS_ACCESS_TOKEN", "")).strip()
        self.timeout_s = timeout_s

    @staticmethod
    def is_paused() -> bool:
        return os.environ.get("THREADS_PAUSED", "true").strip().lower() in {"1", "true", "yes", "on"}

    def _request(self, method: str, path: str, params: dict[str, Any] | None = None, data: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.user_id or not self.access_token:
            raise ThreadsAuthOrRateLimitError("THREADS_USER_ID or THREADS_ACCESS_TOKEN is missing.")

        query = {"access_token": self.access_token, **(params or {})}
        url = f"{self.BASE_URL}/{path.lstrip('/')}"

        with httpx.Client(timeout=self.timeout_s) as client:
            resp = client.request(method=method, url=url, params=query, data=data)

        if resp.status_code in (401, 403, 429):
            raise ThreadsAuthOrRateLimitError(f"Threads API halted on status {resp.status_code}: {resp.text[:250]}")

        resp.raise_for_status()
        return resp.json()

    def _create_and_publish(
        self,
        text: str,
        reply_to_id: str | None = None,
        image_url: str | None = None,
    ) -> str:
        payload: dict[str, Any] = {
            "media_type": "IMAGE" if image_url else "TEXT",
            "text": text,
        }
        if image_url:
            payload["image_url"] = image_url
        if reply_to_id:
            payload["reply_to_id"] = reply_to_id

        container = self._request("POST", f"{self.user_id}/threads", data=payload)
        creation_id = container.get("id")
        if not creation_id:
            raise RuntimeError("Threads container creation did not return an ID.")

        published = self._request(
            "POST",
            f"{self.user_id}/threads_publish",
            data={"creation_id": creation_id},
        )
        post_id = published.get("id")
        if not post_id:
            raise RuntimeError("Threads publish did not return a post ID.")
        return str(post_id)

    def publish_chained_thread(
        self,
        parts: list[str],
        reply_4_cta: str,
        week_id: str,
        hook_id: str,
        image_urls: list[str] | None = None,
        pacing_seconds: float = 12.0,
        dry_run: bool = False,
    ) -> dict[str, str]:
        if len(parts) != 3:
            raise ValueError("Expected exactly 3 thread parts before reply_4_cta.")

        for idx, part in enumerate(parts, start=1):
            if contains_any_url(part):
                raise ValueError(f"Blocked URL/domain in Part_{idx}.")

        ok, reason = validate_reply_4_utm(reply_4_cta, week_id, hook_id)
        if not ok:
            raise ValueError(f"Blocked Reply_4_CTA: {reason}")

        if self.is_paused() and not dry_run:
            raise RuntimeError("THREADS_PAUSED=true; refusing to publish live thread.")

        imgs = [u.strip() for u in (image_urls or []) if u.strip()]
        if dry_run:
            return {
                "root_id": "DRY_RUN_ROOT",
                "reply4_id": "DRY_RUN_REPLY4",
                "mode": "dry_run",
            }

        root_id = self._create_and_publish(parts[0], image_url=imgs[0] if imgs else None)
        parent_id = root_id

        for idx, part in enumerate(parts[1:], start=2):
            jitter = random.uniform(1.0, 4.0)
            time.sleep(pacing_seconds + jitter)
            img = imgs[idx - 1] if idx - 1 < len(imgs) else None
            parent_id = self._create_and_publish(part, reply_to_id=parent_id, image_url=img)

        time.sleep(pacing_seconds + random.uniform(1.0, 4.0))
        reply4_id = self._create_and_publish(reply_4_cta, reply_to_id=parent_id)

        return {
            "root_id": root_id,
            "reply4_id": reply4_id,
            "mode": "live",
        }

    def get_48h_insights(self, media_id: str) -> dict[str, int]:
        if not media_id or media_id.startswith("DRY_RUN"):
            return {"views": 0, "replies": 0}
        try:
            data = self._request(
                "GET",
                f"{media_id}/insights",
                params={"metric": "views,replies"},
            )
        except Exception:
            return {"views": 0, "replies": 0}

        metrics: dict[str, int] = {"views": 0, "replies": 0}
        for item in data.get("data") or []:
            name = item.get("name")
            values = item.get("values") or []
            if name in metrics and values:
                metrics[name] = int(values[0].get("value") or 0)
        return metrics
