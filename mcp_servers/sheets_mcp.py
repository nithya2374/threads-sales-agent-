from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build

from schemas.contracts import (
    ALLOWED_EVENT_TYPES,
    ALLOWED_QUEUE_STATUS,
    CONTENT_QUEUE_HEADERS,
    DEAD_LETTER_HEADERS,
    PRODUCT_PIPELINE_HEADERS,
    SALES_LOG_HEADERS,
    contains_any_url,
    sanitize_cell,
    to_drive_copy_url,
    validate_reply_4_utm,
)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


class SheetsClient:
    def __init__(self, spreadsheet_id: str | None = None, credentials_path: str | None = None) -> None:
        self.spreadsheet_id = spreadsheet_id or os.environ["MASTER_SHEET_ID"]
        creds_path = credentials_path or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "service_account.json")

        raw_json = os.environ.get("GCP_SERVICE_ACCOUNT_JSON", "").strip()
        if raw_json:
            info = json.loads(raw_json)
            creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
        else:
            creds = service_account.Credentials.from_service_account_file(creds_path, scopes=SCOPES)

        self.service = build("sheets", "v4", credentials=creds, cache_discovery=False)

    def _values(self):
        return self.service.spreadsheets().values()

    def ensure_headers(self) -> None:
        tab_headers = {
            "Product_Pipeline": PRODUCT_PIPELINE_HEADERS,
            "Content_Queue": CONTENT_QUEUE_HEADERS,
            "Sales_Log": SALES_LOG_HEADERS,
            "Dead_Letter_Log": DEAD_LETTER_HEADERS,
        }
        for tab, headers in tab_headers.items():
            res = self._values().get(spreadsheetId=self.spreadsheet_id, range=f"{tab}!A1:Z1").execute()
            existing = res.get("values", [])
            if not existing:
                self._values().update(
                    spreadsheetId=self.spreadsheet_id,
                    range=f"{tab}!A1",
                    valueInputOption="USER_ENTERED",
                    body={"values": [headers]},
                ).execute()

    def _read_tab(self, tab: str) -> list[dict[str, str]]:
        res = self._values().get(spreadsheetId=self.spreadsheet_id, range=f"{tab}!A:Z").execute()
        rows = res.get("values", [])
        if len(rows) <= 1:
            return []
        headers = rows[0]
        records: list[dict[str, str]] = []
        for idx, row in enumerate(rows[1:], start=2):
            padded = row + [""] * (len(headers) - len(row))
            record = {headers[i]: padded[i] for i in range(len(headers))}
            record["_row"] = str(idx)
            records.append(record)
        return records

    def append_pipeline_row(self, row_data: dict[str, Any]) -> None:
        copy_url = row_data.get("Copy_URL") or to_drive_copy_url(row_data.get("Drive_Sheet_URL", ""))
        payload = {**row_data, "Copy_URL": copy_url}
        values = [sanitize_cell(payload.get(col, "")) for col in PRODUCT_PIPELINE_HEADERS]
        self._values().append(
            spreadsheetId=self.spreadsheet_id,
            range="Product_Pipeline!A:J",
            valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS",
            body={"values": [values]},
        ).execute()

    def get_live_products_pending_assets(self) -> list[dict[str, str]]:
        rows = self._read_tab("Product_Pipeline")
        return [
            r for r in rows
            if r.get("Status") == "Live" and r.get("Assets") == "Pending"
        ]

    def queue_thread(self, thread_data: dict[str, Any]) -> None:
        for part_key in ("Part_1", "Part_2", "Part_3"):
            part_text = str(thread_data.get(part_key, ""))
            if contains_any_url(part_text):
                raise ValueError(f"{part_key} cannot contain URLs or domains.")

        reply_4 = str(thread_data.get("Reply_4_CTA", ""))
        week_id = str(thread_data.get("Week_ID", ""))
        hook_id = str(thread_data.get("Hook_ID", ""))
        ok, reason = validate_reply_4_utm(reply_4, week_id, hook_id)
        if not ok:
            raise ValueError(f"Invalid Reply_4_CTA UTM contract: {reason}")

        payload = {
            **thread_data,
            "Status": "Queued",
            "Attempt_Count": thread_data.get("Attempt_Count", 0),
            "Last_Error": "",
        }
        values = [sanitize_cell(payload.get(col, "")) for col in CONTENT_QUEUE_HEADERS]
        self._values().append(
            spreadsheetId=self.spreadsheet_id,
            range="Content_Queue!A:N",
            valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS",
            body={"values": [values]},
        ).execute()

    def claim_queued_threads(self, limit: int = 1) -> list[dict[str, str]]:
        """Atomically lease Queued rows by flipping them to Publishing."""
        rows = self._read_tab("Content_Queue")
        claimed: list[dict[str, str]] = []
        for row in rows:
            if row.get("Status") != "Queued":
                continue
            row_num = int(row["_row"])
            attempts = int(row.get("Attempt_Count") or "0") + 1
            self._values().update(
                spreadsheetId=self.spreadsheet_id,
                range=f"Content_Queue!J{row_num}:M{row_num}",
                valueInputOption="USER_ENTERED",
                body={"values": [["Publishing", row.get("Root_ID", ""), row.get("Reply4_ID", ""), attempts]]},
            ).execute()
            row["Status"] = "Publishing"
            row["Attempt_Count"] = str(attempts)
            claimed.append(row)
            if len(claimed) >= limit:
                break
        return claimed

    def finalize_thread_status(
        self,
        row_num: int,
        status: str,
        root_id: str = "",
        reply4_id: str = "",
        last_error: str = "",
    ) -> None:
        if status not in ALLOWED_QUEUE_STATUS:
            raise ValueError(f"Unsupported Content_Queue status: {status}")
        values = [[
            sanitize_cell(status),
            sanitize_cell(root_id),
            sanitize_cell(reply4_id),
            sanitize_cell(last_error),
        ]]
        self._values().update(
            spreadsheetId=self.spreadsheet_id,
            range=f"Content_Queue!J{row_num}:N{row_num}" if False else f"Content_Queue!J{row_num}:L{row_num}",
            valueInputOption="USER_ENTERED",
            body={"values": [[sanitize_cell(status), sanitize_cell(root_id), sanitize_cell(reply4_id)]]},
        ).execute()
        self._values().update(
            spreadsheetId=self.spreadsheet_id,
            range=f"Content_Queue!N{row_num}",
            valueInputOption="USER_ENTERED",
            body={"values": [[sanitize_cell(last_error)]]},
        ).execute()

    def record_payhip_event(self, event: dict[str, Any]) -> bool:
        """Idempotent on (Order_ID, Event_Type). Returns True if newly inserted."""
        event_type = str(event.get("Event_Type", "order")).lower()
        if event_type not in ALLOWED_EVENT_TYPES:
            raise ValueError(f"Invalid Event_Type: {event_type}")

        order_id = str(event.get("Order_ID", "")).strip()
        if not order_id:
            raise ValueError("Order_ID is required.")

        existing = self._read_tab("Sales_Log")
        for row in existing:
            if row.get("Order_ID") == order_id and row.get("Event_Type", "").lower() == event_type:
                return False

        utm_source = str(event.get("UTM_Source", "")).strip()
        attributed = "TRUE" if (event_type == "order" and utm_source == "threads_agent") else "FALSE"
        created_at = event.get("Created_At") or datetime.now(timezone.utc).isoformat()

        payload = {
            "Order_ID": order_id,
            "Event_Type": event_type,
            "Product_ID": event.get("Product_ID", ""),
            "UTM_Source": utm_source,
            "UTM_Campaign": event.get("UTM_Campaign", ""),
            "UTM_Content": event.get("UTM_Content", ""),
            "Amount": event.get("Amount", "0"),
            "Attributed_Thread_Sale": attributed,
            "Created_At": created_at,
        }
        values = [sanitize_cell(payload.get(col, "")) for col in SALES_LOG_HEADERS]
        self._values().append(
            spreadsheetId=self.spreadsheet_id,
            range="Sales_Log!A:I",
            valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS",
            body={"values": [values]},
        ).execute()
        return True

    def compute_net_attributed_sales(self) -> dict[tuple[str, str], int]:
        """Net non-refunded attributed orders keyed by (UTM_Campaign, UTM_Content)."""
        rows = self._read_tab("Sales_Log")
        order_attribution: dict[str, tuple[str, str]] = {}
        net_counts: dict[tuple[str, str], int] = {}

        for row in rows:
            order_id = row.get("Order_ID", "")
            event_type = row.get("Event_Type", "").lower()
            key = (row.get("UTM_Campaign", ""), row.get("UTM_Content", ""))
            if event_type == "order" and row.get("Attributed_Thread_Sale") == "TRUE":
                order_attribution[order_id] = key
                net_counts[key] = net_counts.get(key, 0) + 1
            elif event_type == "refund" and order_id in order_attribution:
                orig_key = order_attribution[order_id]
                net_counts[orig_key] = max(0, net_counts.get(orig_key, 0) - 1)

        return net_counts

    def log_dead_letter(self, source: str, ref_id: str, payload_summary: str, error: str) -> None:
        values = [
            sanitize_cell(source),
            sanitize_cell(ref_id),
            sanitize_cell(payload_summary[:500]),
            sanitize_cell(error[:500]),
            sanitize_cell(datetime.now(timezone.utc).isoformat()),
        ]
        self._values().append(
            spreadsheetId=self.spreadsheet_id,
            range="Dead_Letter_Log!A:E",
            valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS",
            body={"values": [values]},
        ).execute()
