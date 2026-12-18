from __future__ import annotations

import json
import os
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from playwright.sync_api import sync_playwright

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


class AssetRenderer:
    def __init__(self, assets_folder_id: str | None = None, output_dir: str = "output") -> None:
        self.assets_folder_id = assets_folder_id or os.environ["ASSETS_FOLDER_ID"]
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        creds = _load_credentials()
        self.drive = build("drive", "v3", credentials=creds, cache_discovery=False)

    def render_png(self, html: str, filename: str, width: int = 1080, height: int = 1350) -> Path:
        safe_name = filename if filename.endswith(".png") else f"{filename}.png"
        out_path = self.output_dir / safe_name
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=2)
            page.set_content(html, wait_until="load")
            page.screenshot(path=str(out_path), full_page=False)
            browser.close()
        return out_path

    def upload_public_png(self, local_path: Path) -> str:
        media = MediaFileUpload(str(local_path), mimetype="image/png", resumable=False)
        uploaded = (
            self.drive.files()
            .create(
                body={"name": local_path.name, "parents": [self.assets_folder_id]},
                media_body=media,
                fields="id, webViewLink, webContentLink",
            )
            .execute()
        )
        file_id = uploaded["id"]
        self.drive.permissions().create(
            fileId=file_id,
            body={"role": "reader", "type": "anyone"},
        ).execute()
        return f"https://drive.google.com/uc?export=view&id={file_id}"

    def render_and_upload_cover(self, product_id: str, title: str, subtitle: str) -> str:
        html = (
            "<!doctype html><html><body style='margin:0;width:1200px;height:1200px;"
            "display:flex;flex-direction:column;justify-content:center;padding:88px;"
            "box-sizing:border-box;background:#0f172a;color:#f8fafc;font-family:Arial,sans-serif;'>"
            "<div style='color:#2dd4bf;font-size:24px;font-weight:700;letter-spacing:2px;'>SPREADSHEET SYSTEM</div>"
            f"<h1 style='font-size:68px;line-height:1.12;margin:24px 0;'>{title}</h1>"
            f"<p style='font-size:32px;color:#cbd5e1;line-height:1.4;'>{subtitle}</p>"
            "</body></html>"
        )
        png_path = self.render_png(html, f"{product_id}_cover.png", width=1200, height=1200)
        return self.upload_public_png(png_path)

    def render_and_upload_slides(self, product_id: str, slides: list[str]) -> list[str]:
        urls: list[str] = []
        for idx, text in enumerate(slides, start=1):
            html = (
                "<!doctype html><html><body style='margin:0;width:1080px;height:1350px;"
                "display:flex;flex-direction:column;justify-content:center;padding:80px;"
                "box-sizing:border-box;background:#f8fafc;color:#0f172a;font-family:Arial,sans-serif;'>"
                f"<div style='font-size:24px;color:#0f766e;font-weight:700;'>SLIDE {idx}</div>"
                f"<p style='font-size:48px;line-height:1.35;margin-top:24px;'>{text}</p>"
                "</body></html>"
            )
            png_path = self.render_png(html, f"{product_id}_slide_{idx}.png", width=1080, height=1350)
            urls.append(self.upload_public_png(png_path))
        return urls
