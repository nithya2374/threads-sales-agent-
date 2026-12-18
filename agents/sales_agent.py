from __future__ import annotations

import os
from typing import Any

from mcp_servers.sheets_mcp import SheetsClient
from mcp_servers.threads_mcp import ThreadsAuthOrRateLimitError, ThreadsClient


class SalesAgent:
    def __init__(
        self,
        sheets: SheetsClient | None = None,
        threads: ThreadsClient | None = None,
    ) -> None:
        self.sheets = sheets or SheetsClient()
        self.threads = threads or ThreadsClient()

    def run_distribution_batch(self, limit: int = 1, dry_run: bool | None = None) -> dict[str, Any]:
        paused = self.threads.is_paused()
        if dry_run is None:
            dry_run = os.environ.get("DRY_RUN", "false").strip().lower() in {"1", "true", "yes"}

        if paused and not dry_run:
            return {"status": "paused", "processed": 0, "reason": "THREADS_PAUSED=true"}

        leased = self.sheets.claim_queued_threads(limit=limit)
        results: list[dict[str, str]] = []

        for row in leased:
            row_num = int(row["_row"])
            thread_id = row.get("Thread_ID", "")
            week_id = row.get("Week_ID", "")
            hook_id = row.get("Hook_ID", "")
            parts = [row.get("Part_1", ""), row.get("Part_2", ""), row.get("Part_3", "")]
            reply_4 = row.get("Reply_4_CTA", "")
            image_urls = [u.strip() for u in (row.get("Image_URLs", "") or "").split(",") if u.strip()]

            try:
                pub = self.threads.publish_chained_thread(
                    parts=parts,
                    reply_4_cta=reply_4,
                    week_id=week_id,
                    hook_id=hook_id,
                    image_urls=image_urls,
                    dry_run=dry_run,
                )
                final_status = "Queued" if dry_run else "Posted"
                self.sheets.finalize_thread_status(
                    row_num=row_num,
                    status=final_status,
                    root_id=pub["root_id"],
                    reply4_id=pub["reply4_id"],
                    last_error="",
                )
                results.append({"thread_id": thread_id, "status": final_status, "root_id": pub["root_id"]})
            except ThreadsAuthOrRateLimitError as exc:
                err_msg = str(exc)
                self.sheets.finalize_thread_status(row_num=row_num, status="Failed", last_error=err_msg)
                self.sheets.log_dead_letter("sales_agent", thread_id, hook_id, err_msg)
                results.append({"thread_id": thread_id, "status": "Failed", "error": err_msg})
                break
            except Exception as exc:
                err_msg = str(exc)
                self.sheets.finalize_thread_status(row_num=row_num, status="Failed", last_error=err_msg)
                self.sheets.log_dead_letter("sales_agent", thread_id, hook_id, err_msg)
                results.append({"thread_id": thread_id, "status": "Failed", "error": err_msg})

        return {"status": "ok", "processed": len(results), "results": results}

    def evaluate_attribution_and_winners(self) -> list[dict[str, Any]]:
        net_sales = self.sheets.compute_net_attributed_sales()
        queue_rows = self.sheets._read_tab("Content_Queue")
        winners: list[dict[str, Any]] = []

        for row in queue_rows:
            if row.get("Status") != "Posted":
                continue
            week_id = row.get("Week_ID", "")
            hook_id = row.get("Hook_ID", "")
            root_id = row.get("Root_ID", "")
            attributed_count = net_sales.get((week_id, hook_id), 0)
            insights = self.threads.get_48h_insights(root_id)

            clone_candidate = attributed_count >= 1
            entry = {
                "Thread_ID": row.get("Thread_ID", ""),
                "Week_ID": week_id,
                "Hook_ID": hook_id,
                "Attributed_Net_Sales": attributed_count,
                "Views_48h": insights["views"],
                "Replies_48h": insights["replies"],
                "Clone_Candidate": clone_candidate,
            }
            if clone_candidate:
                winners.append(entry)

        return winners
