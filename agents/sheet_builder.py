from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from playwright.sync_api import sync_playwright

from agents.validator_agent import SheetBlueprint
from schemas.contracts import sanitize_cell, to_drive_copy_url

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def _load_credentials() -> service_account.Credentials:
    raw_json = os.environ.get("GCP_SERVICE_ACCOUNT_JSON", "").strip()
    if raw_json:
        return service_account.Credentials.from_service_account_info(json.loads(raw_json), scopes=SCOPES)
    creds_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "service_account.json")
    return service_account.Credentials.from_service_account_file(creds_path, scopes=SCOPES)


class SheetBuilder:
    def __init__(self, drafts_folder_id: str | None = None, output_dir: str = "output") -> None:
        self.drafts_folder_id = drafts_folder_id or os.environ["DRAFTS_FOLDER_ID"]
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        creds = _load_credentials()
        self.sheets = build("sheets", "v4", credentials=creds, cache_discovery=False)
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)

    def create_draft_sheet(self, blueprint: SheetBlueprint) -> dict[str, str]:
        # Create spreadsheet directly inside the user-shared Drafts folder to avoid 403 root-quota block
        created_file = (
            self.drive.files()
            .create(
                body={
                    "name": f"[{blueprint.week_id}] {blueprint.title}",
                    "mimeType": "application/vnd.google-apps.spreadsheet",
                    "parents": [self.drafts_folder_id],
                },
                fields="id",
                supportsAllDrives=True,
            )
            .execute()
        )
        sheet_id = created_file["id"]
        drive_url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"
        copy_url = to_drive_copy_url(drive_url)

        # Configure tabs (rename default Sheet1 to first tab, then add remaining tabs)
        meta = self.sheets.spreadsheets().get(spreadsheetId=sheet_id).execute()
        first_sheet_id = meta["sheets"][0]["properties"]["sheetId"]
        requests: list[dict[str, Any]] = [
            {
                "updateSheetProperties": {
                    "properties": {"sheetId": first_sheet_id, "title": blueprint.tabs[0]},
                    "fields": "title",
                }
            }
        ]
        for tab in blueprint.tabs[1:]:
            requests.append({"addSheet": {"properties": {"title": tab}}})

        self.sheets.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id,
            body={"requests": requests},
        ).execute()

        # Populate sample rows & live formulas via USER_ENTERED
        for tab in blueprint.tabs:
            rows = blueprint.sample_rows.get(tab, [])
            if rows:
                safe_rows = [[sanitize_cell(cell) for cell in r] for r in rows]
                self.sheets.spreadsheets().values().update(
                    spreadsheetId=sheet_id,
                    range=f"{tab}!A1",
                    valueInputOption="USER_ENTERED",
                    body={"values": safe_rows},
                ).execute()

            formulas = blueprint.formulas.get(tab, [])
            if formulas:
                start_row = len(rows) + 2
                formula_rows = [[f] for f in formulas]
                self.sheets.spreadsheets().values().update(
                    spreadsheetId=sheet_id,
                    range=f"{tab}!A{start_row}",
                    valueInputOption="USER_ENTERED",
                    body={"values": formula_rows},
                ).execute()

        access_pdf_url = self._build_and_upload_access_pdf(blueprint, copy_url)
        return {
            "Product_ID": blueprint.product_id,
            "Week_ID": blueprint.week_id,
            "Title": blueprint.title,
            "Score": str(blueprint.score),
            "Drive_Sheet_URL": drive_url,
            "Copy_URL": copy_url,
            "Access_PDF_URL": access_pdf_url,
            "Payhip_URL": "",
            "Status": "Draft Review",
            "Assets": "Pending",
        }

    def _build_and_upload_access_pdf(self, blueprint: SheetBlueprint, copy_url: str) -> str:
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

        media = MediaFileUpload(str(pdf_path), mimetype="application/pdf", resumable=False)
        uploaded = (
            self.drive.files()
            .create(
                body={"name": pdf_path.name, "parents": [self.drafts_folder_id]},
                media_body=media,
                fields="id, webViewLink",
                supportsAllDrives=True,
            )
            .execute()
        )
        file_id = uploaded["id"]
        self.drive.permissions().create(
            fileId=file_id,
            body={"role": "reader", "type": "anyone"},
            supportsAllDrives=True,
        ).execute()
        return uploaded.get("webViewLink") or f"https://drive.google.com/file/d/{file_id}/view"
