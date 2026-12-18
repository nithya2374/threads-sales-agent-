from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

from agents.llm_client import LLMClient
from agents.renderer import AssetRenderer
from schemas.contracts import contains_any_url, validate_reply_4_utm


def _strip_urls(text: str) -> str:
    cleaned = re.sub(r"https?://\S+|www\.\S+", "", text or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def build_reply_4_cta(payhip_url: str, week_id: str, hook_id: str, cta_prefix: str = "Grab the sheet:") -> str:
    base_url = (payhip_url or "").strip().split("?", 1)[0]
    query = urlencode(
        {
            "utm_source": "threads_agent",
            "utm_medium": "organic_thread",
            "utm_campaign": week_id,
            "utm_content": hook_id,
        }
    )
    return f"{cta_prefix} {base_url}?{query}"


class CreativeAgent:
    def __init__(self, llm: LLMClient | None = None, renderer: AssetRenderer | None = None) -> None:
        self.llm = llm or LLMClient()
        self.renderer = renderer or AssetRenderer()

    def build_thread_pack(
        self,
        product_row: dict[str, str],
        clone_from_hook_id: str | None = None,
        count: int = 2,
    ) -> list[dict[str, Any]]:
        product_id = product_row["Product_ID"]
        week_id = product_row["Week_ID"]
        title = product_row["Title"]
        payhip_url = product_row["Payhip_URL"]

        system_instruction = (
            "You write high-signal Threads sales threads for paid spreadsheets. "
            "CRITICAL: Never include URLs, domains, or link shorteners in part_1, part_2, or part_3."
        )
        clone_note = (
            f"Clone and improve upon winning hook '{clone_from_hook_id}' with a fresh opening angle."
            if clone_from_hook_id
            else "Create distinct conversion-focused hooks."
        )
        prompt = (
            f"Product: {title} (Product_ID: {product_id}, Week_ID: {week_id})\n"
            f"Generate {count} thread drafts. {clone_note}\n"
            "Return JSON: {\"threads\": [{\"hook_base\": \"hook_01\", \"part_1\": \"\", "
            "\"part_2\": \"\", \"part_3\": \"\", \"slides\": [\"\", \"\"]}]}"
        )
        data = self.llm.generate_json(prompt=prompt, system_instruction=system_instruction, temperature=0.5)
        raw_threads = data.get("threads") or []

        cover_url = self.renderer.render_and_upload_cover(
            product_id=product_id,
            title=title,
            subtitle="Ready-to-use Google Sheet system",
        )

        queued_items: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_threads[:count], start=1):
            base_hook = re.sub(r"[^a-zA-Z0-9_]", "_", str(item.get("hook_base") or f"hook_{idx:02d}"))
            hook_id = f"{base_hook}_v2" if clone_from_hook_id else base_hook
            thread_id = f"{product_id}_{hook_id}"

            part_1 = _strip_urls(str(item.get("part_1") or ""))
            part_2 = _strip_urls(str(item.get("part_2") or ""))
            part_3 = _strip_urls(str(item.get("part_3") or ""))
            if contains_any_url(part_1) or contains_any_url(part_2) or contains_any_url(part_3):
                raise ValueError(f"Link guard tripped while building {thread_id}.")

            reply_4 = build_reply_4_cta(payhip_url=payhip_url, week_id=week_id, hook_id=hook_id)
            ok, reason = validate_reply_4_utm(reply_4, week_id, hook_id)
            if not ok:
                raise ValueError(f"UTM validation failed for {thread_id}: {reason}")

            slides = [str(s) for s in (item.get("slides") or []) if str(s).strip()][:2]
            slide_urls = self.renderer.render_and_upload_slides(thread_id, slides) if slides else []
            image_urls = [cover_url, *slide_urls]

            queued_items.append(
                {
                    "Thread_ID": thread_id,
                    "Product_ID": product_id,
                    "Week_ID": week_id,
                    "Hook_ID": hook_id,
                    "Part_1": part_1,
                    "Part_2": part_2,
                    "Part_3": part_3,
                    "Reply_4_CTA": reply_4,
                    "Image_URLs": ",".join(image_urls),
                }
            )
        return queued_items
