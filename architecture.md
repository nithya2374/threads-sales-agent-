# Threads Sales Agent — System Architecture & File Map

## 1. End-to-End Working Flow (5 Stages)

All stages are decoupled and communicate through **one Master Google Sheet** (`Product_Pipeline`, `Content_Queue`, `Sales_Log`, and `Dead_Letter_Log`) acting as the single source of truth[cite: 1].

```text
[Stage 1: Weekly Demand Radar] (GitHub Actions: Sunday cron, workflow_dispatch enabled)
  radar_mcp.py (Threads Search + Google Autocomplete + Google Trends)
  -> validator_agent.py (Gemini scores 0-100, picks #1 winner, builds Sheet JSON)
  -> sheet_builder.py (Creates draft Sheet in "Drafts - Pending Review", builds /copy link & 1-page Access PDF)
  -> sheets_mcp.py (Appends row to Product_Pipeline with Status = "Draft Review")
  -> Optional webhook/email alert when draft is ready
       |
       v
[Stage 2: Human Quality Gate] (Manual — ~15 mins/week)
  Open Drive_Sheet_URL -> polish formulas/layout -> set sharing to Viewer
  -> upload Access PDF + Cover to Payhip -> paste Payhip_URL
  -> flip Status dropdown: "Draft Review" -> "Live"
       |
       v
[Stage 3: Creative & Visual Engine] (GitHub Actions: Daily poll)
  Polls Product_Pipeline for (Status = "Live" AND Assets = "Pending")
  -> creative_agent.py (Gemini writes HTML/CSS + 4-part thread copy; clones <hook_id>_v2 for winners)
  -> renderer.py (Playwright renders cover PNG, carousel PNGs -> uploads to public Drive for HTTPS URLs)
  -> sheets_mcp.py (Validates UTMs, writes 4-part threads to Content_Queue, sets Assets = "Ready")
       |
       v
[Stage 4: Distribution Engine] (GitHub Actions: Peak US buyer hours, respects THREADS_PAUSED)
  Windows: 8:00-11:00 AM ET & 6:00-9:00 PM ET (mapped to IST cron slots; start low-volume after warm-up)
  -> sales_agent.py (Leases Content_Queue: Queued -> Publishing -> Posted/Failed)
  -> threads_mcp.py (Blocks URLs in Parts 1-3; UTM Payhip URL ONLY in reply_4; 12s + jitter pacing)
  -> sheets_mcp.py (Saves Root_ID, Reply4_ID, Attempt_Count, Last_Error)
       |
       v
[Stage 5: Sales, Attribution & Hook-Cloning Loop]
  Real-time: Payhip webhook -> webhooks/payhip_worker.js -> Sales_Log (idempotent on Order_ID; handles refunds)
  Sets Attributed_Thread_Sale = TRUE only when UTM_Source = "threads_agent" and Event_Type = "order"
  48h cron: sales_agent.py joins 48h Threads insights with net non-refunded Sales_Log
  on (UTM_Campaign = Week_ID, UTM_Content = Hook_ID)
  Flags winners with Clone_Candidate = TRUE only when attributed_count >= 1 -> feeds <hook_id>_v2
