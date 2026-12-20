from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build
from playwright.sync_api import sync_playwright

from agents.validator_agent import SheetBlueprint
from schemas.contracts import sanitize_cell, to_drive_copy_url

_AUTH_URL = "https://" + ".".join(["www", "googleapis", "com"]) + "/auth/"
SCOPES = [
    _AUTH_URL + "spreadsheets",
    _AUTH_URL + "drive",
]


def _load_credentials() -> service_account.Credentials:
    raw_json = os.environ.get("GCP_SERVICE_ACCOUNT_JSON", "").strip()
    if raw_json:
        return service_account.Credentials.from_service_account_info(json.loads(raw_json), scopes=SCOPES)
    creds_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "service_account.json")
    return service_account.Credentials.from_service_account_file(creds_path, scopes=SCOPES)


class SheetBuilder:
    def __init__(self, drafts_folder_id: str | None = None, output_dir: str = "output") -> None:
        self.master_sheet_id = os.environ["MASTER_SHEET_ID"].strip()
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        creds = _load_credentials()
        self.sheets = build("sheets", "v4", credentials=creds, cache_discovery=False)

    def create_draft_sheet(self, blueprint: SheetBlueprint) -> dict[str, str]:
        tab_title = f"Draft_{blueprint.week_id}"[:95]
        meta = self.sheets.spreadsheets().get(spreadsheetId=self.master_sheet_id).execute()
        existing_titles = {s["properties"]["title"]: s["properties"]["sheetId"] for s in meta.get("sheets", [])}

        if tab_title not in existing_titles:
            res = (
                self.sheets.spreadsheets()
                .batchUpdate(
                    spreadsheetId=self.master_sheet_id,
                    body={"requests": [{"addSheet": {"properties": {"title": tab_title}}}]},
                )
                .execute()
            )
            tab_gid = res["replies"][0]["addSheet"]["properties"]["sheetId"]
        else:
            tab_gid = existing_titles[tab_title]

        rows_to_write: list[list[Any]] = [
            ["PRODUCT BLUEPRINT", blueprint.title],
            ["Product ID", blueprint.product_id],
            ["Week ID", blueprint.week_id],
            ["Target Price (USD)", f"${blueprint.price_usd}"],
            ["Validation Score", f"{blueprint.score}/100"],
            ["Buyer Summary", blueprint.buyer_summary],
            ["Recommended Tabs", ", ".join(blueprint.tabs)],
            [],
        ]

        for sub_tab in blueprint.tabs:
            rows_to_write.append([f"=== TAB: {sub_tab} ==="])
            for r in blueprint.sample_rows.get(sub_tab, []):
                rows_to_write.append([sanitize_cell(c) for c in r])
            for formula in blueprint.formulas.get(sub_tab, []):
                rows_to_write.append(["Formula:", formula])
            rows_to_write.append([])

        self.sheets.spreadsheets().values().update(
            spreadsheetId=self.master_sheet_id,
            range=f"{tab_title}!A1",
            valueInputOption="USER_ENTERED",
            body={"values": rows_to_write},
        ).execute()

        base_sheet = "https://" + ".".join(["docs", "google", "com"]) + "/spreadsheets/d/"
        drive_url = f"{base_sheet}{self.master_sheet_id}/edit#gid={tab_gid}"
        copy_url = to_drive_copy_url(f"{base_sheet}{self.master_sheet_id}/edit")
        pdf_local_path = self._build_local_access_pdf(blueprint, copy_url)

        return {
            "Product_ID": blueprint.product_id,
            "Week_ID": blueprint.week_id,
            "Title": blueprint.title,
            "Score": str(blueprint.score),
            "Drive_Sheet_URL": drive_url,
            "Copy_URL": copy_url,
            "Access_PDF_URL": pdf_local_path,
            "Payhip_URL": "",
            "Status": "Draft Review",
            "Assets": "Pending",
        }

    def _build_local_access_pdf(self, blueprint: SheetBlueprint, copy_url: str) -> str:
        template_path = Path("templates/access_pdf_template.html")
        if template_path.exists():
            html = template_path.read_text(encoding="utf-8")
            html = (
                html.replace("{{TITLE}}", blueprint.title)
                .replace("{{COPY_URL}}", copy_url)
                .replace("{{WEEK_ID}}", blueprint.week_id)
                .replace("{{SUMMARY}}", blueprint.buyer_summary)
            )
        else:
            html = (
                f"<html><body style='font-family:Arial,sans-serif;padding:40px;'>"
                f"<h1>{blueprint.title}</h1>"
                f"<p>{blueprint.buyer_summary}</p>"
                f"<p><strong>Make your copy:</strong> <a href='{copy_url}'>{copy_url}</a></p>"
                f"</body></html>"
            )

        pdf_path = self.output_dir / f"{blueprint.product_id}_access.pdf"
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.set_content(html, wait_until="load")
            page.pdf(path=str(pdf_path), format="A4", print_background=True)
            browser.close()

        return str(pdf_path)
