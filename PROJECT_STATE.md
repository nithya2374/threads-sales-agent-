# Project State — Threads Sales Agent

- **Current Phase:** Step 1 (Foundation & Guardrails)
- **Threads Account Status:** Not created yet — manual warm-up required before API/cron posting
- **Kill-Switch:** `THREADS_PAUSED=true` (keep enabled during warm-up and dry runs)

## Locked Master Sheet Schemas
- **Product_Pipeline:** `Product_ID`, `Week_ID`, `Title`, `Score`, `Drive_Sheet_URL`, `Copy_URL`, `Access_PDF_URL`, `Payhip_URL`, `Status` (`Draft Review` | `Live` | `Paused`), `Assets` (`Pending` | `Ready`)
- **Content_Queue:** `Thread_ID`, `Product_ID`, `Week_ID`, `Hook_ID`, `Part_1`, `Part_2`, `Part_3`, `Reply_4_CTA`, `Image_URLs`, `Status` (`Queued` | `Publishing` | `Posted` | `Failed`), `Root_ID`, `Reply4_ID`, `Attempt_Count`, `Last_Error`
- **Sales_Log:** `Order_ID`, `Event_Type` (`order` | `refund`), `Product_ID`, `UTM_Source`, `UTM_Campaign`, `UTM_Content`, `Amount`, `Attributed_Thread_Sale`, `Created_At`
- **Dead_Letter_Log:** `Source`, `Ref_ID`, `Payload_Summary`, `Error`, `Timestamp`

## Applied Fixes & Contracts
- Full Google Sheets/Drive scopes and `_sanitize_cell()` formula-injection protection.
- Zero URLs in Parts 1–3; single UTM Payhip URL strictly in `Reply_4_CTA`.
- `flag_winning_hooks()` requires `attributed_count >= 1` net (non-refunded) sale.
- Stage 1 builds the 1-page Access PDF with `/copy` link before Stage 2 Payhip listing.

## Next Step
- Step 2: `requirements.txt`, `schemas/contracts.py`, and `mcp_servers/sheets_mcp.py`.
