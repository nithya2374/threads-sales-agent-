from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

PRODUCT_PIPELINE_HEADERS = [
    "Product_ID",
    "Week_ID",
    "Title",
    "Score",
    "Drive_Sheet_URL",
    "Copy_URL",
    "Access_PDF_URL",
    "Payhip_URL",
    "Status",
    "Assets",
]

CONTENT_QUEUE_HEADERS = [
    "Thread_ID",
    "Product_ID",
    "Week_ID",
    "Hook_ID",
    "Part_1",
    "Part_2",
    "Part_3",
    "Reply_4_CTA",
    "Image_URLs",
    "Status",
    "Root_ID",
    "Reply4_ID",
    "Attempt_Count",
    "Last_Error",
]

SALES_LOG_HEADERS = [
    "Order_ID",
    "Event_Type",
    "Product_ID",
    "UTM_Source",
    "UTM_Campaign",
    "UTM_Content",
    "Amount",
    "Attributed_Thread_Sale",
    "Created_At",
]

DEAD_LETTER_HEADERS = [
    "Source",
    "Ref_ID",
    "Payload_Summary",
    "Error",
    "Timestamp",
]

ALLOWED_PIPELINE_STATUS = {"Draft Review", "Live", "Paused"}
ALLOWED_ASSETS_STATUS = {"Pending", "Ready"}
ALLOWED_QUEUE_STATUS = {"Queued", "Publishing", "Posted", "Failed"}
ALLOWED_EVENT_TYPES = {"order", "refund"}

URL_PATTERN = re.compile(
    r"(https?://\S+|www\.\S+|\b[a-z0-9-]+\.(?:com|net|org|io|co|ly|be|gl|me|link|shop|store|payhip)\b(?:/\S*)?)",
    re.IGNORECASE,
)

SHORTENER_DOMAINS = {
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "goo.gl",
    "ow.ly",
    "buff.ly",
    "rb.gy",
    "cutt.ly",
    "is.gd",
}


def sanitize_cell(value: object) -> str:
    """Prevent Google Sheets formula injection while preserving normal text."""
    text = "" if value is None else str(value)
    stripped = text.lstrip(" \t\r\n")
    if stripped.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + text
    return text


def to_drive_copy_url(drive_url: str) -> str:
    """Convert a Google Sheets /edit... URL into a /copy link."""
    cleaned = (drive_url or "").strip()
    if not cleaned:
        return ""
    if "/edit" in cleaned:
        return re.sub(r"/edit.*$", "/copy", cleaned)
    return cleaned


def contains_any_url(text: str) -> bool:
    return bool(URL_PATTERN.search(text or ""))


def validate_reply_4_utm(reply_4_cta: str, expected_week_id: str, expected_hook_id: str) -> tuple[bool, str]:
    """Ensure Reply_4_CTA contains a valid UTM-tagged Payhip URL."""
    matches = re.findall(r"https?://[^\s)\]>]+", reply_4_cta or "")
    if len(matches) != 1:
        return False, f"Reply_4_CTA must contain exactly 1 URL, found {len(matches)}."

    parsed = urlparse(matches[0])
    host = (parsed.hostname or "").lower()
    if host != "payhip.com" and not host.endswith(".payhip.com"):
        return False, f"Reply_4_CTA URL must point to payhip.com, got {host}."
    if host in SHORTENER_DOMAINS:
        return False, "Shortened URLs are not allowed in Reply_4_CTA."

    params = parse_qs(parsed.query)
    utm_source = (params.get("utm_source") or [""])[0]
    utm_campaign = (params.get("utm_campaign") or [""])[0]
    utm_content = (params.get("utm_content") or [""])[0]

    if utm_source != "threads_agent":
        return False, "Missing or invalid utm_source=threads_agent."
    if expected_week_id and utm_campaign != expected_week_id:
        return False, f"utm_campaign mismatch: expected {expected_week_id}, got {utm_campaign}."
    if expected_hook_id and utm_content != expected_hook_id:
        return False, f"utm_content mismatch: expected {expected_hook_id}, got {utm_content}."

    return True, "OK"
