from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from agents.llm_client import LLMClient


class SheetBlueprint(BaseModel):
    product_id: str
    week_id: str
    title: str
    price_usd: int = Field(default=19, ge=5, le=199)
    score: int = Field(ge=0, le=100)
    tabs: list[str] = Field(min_length=1)
    sample_rows: dict[str, list[list[str]]] = Field(default_factory=dict)
    formulas: dict[str, list[str]] = Field(default_factory=dict)
    buyer_summary: str = ""


def current_week_id() -> str:
    now = datetime.now(timezone.utc)
    year, week, _ = now.isocalendar()
    return f"{year}-W{week:02d}"


def _normalize_blueprint_data(data: dict[str, Any], resolved_week: str) -> dict[str, Any]:
    # 1. Normalize score -> int (0-100)
    raw_score = data.get("score", 80)
    if isinstance(raw_score, dict):
        if "total" in raw_score:
            raw_score = raw_score["total"]
        else:
            raw_score = sum(v for v in raw_score.values() if isinstance(v, (int, float)))
    try:
        score_int = int(round(float(raw_score)))
    except (TypeError, ValueError):
        score_int = 80
    data["score"] = max(0, min(100, score_int))

    # 2. Normalize price_usd -> int (5-199)
    try:
        price_int = int(round(float(data.get("price_usd", 19))))
    except (TypeError, ValueError):
        price_int = 19
    data["price_usd"] = max(5, min(199, price_int))

    # 3. Normalize tabs -> list[str]
    tabs = data.get("tabs")
    if not isinstance(tabs, list) or not tabs:
        tabs = ["Dashboard", "Tracker", "Setup"]
    data["tabs"] = [str(t).strip() for t in tabs if str(t).strip()] or ["Dashboard", "Tracker"]
    default_tab = data["tabs"][0]

    # 4. Normalize sample_rows -> dict[str, list[list[str]]]
    raw_samples = data.get("sample_rows")
    norm_samples: dict[str, list[list[str]]] = {}
    if isinstance(raw_samples, dict):
        for tab, rows in raw_samples.items():
            if isinstance(rows, list):
                cleaned_rows: list[list[str]] = []
                for r in rows:
                    if isinstance(r, list):
                        cleaned_rows.append([str(c) for c in r])
                    elif isinstance(r, dict):
                        if not cleaned_rows:
                            cleaned_rows.append([str(k) for k in r.keys()])
                        cleaned_rows.append([str(v) for v in r.values()])
                if cleaned_rows:
                    norm_samples[str(tab)] = cleaned_rows
    elif isinstance(raw_samples, list):
        for item in raw_samples:
            if isinstance(item, dict):
                tab = str(item.get("tab") or item.get("sheet") or default_tab)
                if isinstance(item.get("rows"), list):
                    norm_samples.setdefault(tab, []).extend(
                        [[str(c) for c in r] if isinstance(r, list) else [str(r)] for r in item["rows"]]
                    )
                else:
                    row_dict = {k: v for k, v in item.items() if k not in ("tab", "sheet")}
                    if row_dict:
                        existing = norm_samples.setdefault(tab, [])
                        if not existing:
                            existing.append([str(k) for k in row_dict.keys()])
                        existing.append([str(v) for v in row_dict.values()])
    data["sample_rows"] = norm_samples

    # 5. Normalize formulas -> dict[str, list[str]]
    raw_formulas = data.get("formulas")
    norm_formulas: dict[str, list[str]] = {}
    if isinstance(raw_formulas, dict):
        for tab, flist in raw_formulas.items():
            if isinstance(flist, list):
                norm_formulas[str(tab)] = [str(f) for f in flist]
            elif isinstance(flist, str):
                norm_formulas[str(tab)] = [flist]
    elif isinstance(raw_formulas, list):
        for item in raw_formulas:
            if isinstance(item, dict):
                tab = str(item.get("tab") or item.get("sheet") or default_tab)
                formula_val = item.get("formula") or item.get("expression") or str(item)
                norm_formulas.setdefault(tab, []).append(str(formula_val))
            elif isinstance(item, str):
                norm_formulas.setdefault(default_tab, []).append(item)
    data["formulas"] = norm_formulas

    data["week_id"] = resolved_week
    if not data.get("product_id"):
        data["product_id"] = f"prod_{resolved_week.lower().replace('-', '_')}_01"
    if not data.get("title"):
        data["title"] = "2026 Automated Budget & Cashflow Tracker"
    data["buyer_summary"] = str(data.get("buyer_summary") or "")
    return data


def validate_and_build_blueprint(
    signals: dict[str, Any],
    week_id: str | None = None,
    llm: LLMClient | None = None,
) -> SheetBlueprint:
    resolved_week = week_id or current_week_id()
    client = llm or LLMClient()

    system_instruction = (
        "You are a spreadsheet product strategist. Score demand strictly on 0-100 "
        "(Pain 30, Intent 25, Seasonal 20, Sheet Fit 15, Demo Clarity 10). "
        "Never invent fake sales or fake user quotes; rely only on supplied signals."
    )
    prompt = (
        f"Week_ID: {resolved_week}\n"
        f"Demand signals JSON:\n{signals}\n\n"
        "Pick the #1 paid spreadsheet product idea and return ONLY valid JSON matching this exact schema:\n"
        "{\n"
        '  "product_id": "prod_2026_w51_01",\n'
        f'  "week_id": "{resolved_week}",\n'
        '  "title": "Product Title",\n'
        '  "price_usd": 19,\n'
        '  "score": 87,\n'
        '  "tabs": ["Dashboard", "Transactions", "Categories"],\n'
        '  "sample_rows": {\n'
        '    "Transactions": [["Date", "Category", "Amount"], ["2026-01-05", "Software", "49.00"]]\n'
        "  },\n"
        '  "formulas": {\n'
        '    "Dashboard": ["=SUM(Transactions!C2:C100)"]\n'
        "  },\n"
        '  "buyer_summary": "One sentence explaining who buys this and why."\n'
        "}"
    )
    data = client.generate_json(prompt=prompt, system_instruction=system_instruction, temperature=0.2)
    normalized = _normalize_blueprint_data(data, resolved_week)
    return SheetBlueprint.model_validate(normalized)
