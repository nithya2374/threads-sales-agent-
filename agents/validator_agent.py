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
        "Pick the #1 paid spreadsheet product idea and return JSON with keys:\n"
        "product_id, week_id, title, price_usd, score, tabs, sample_rows, formulas, buyer_summary."
    )
    data = client.generate_json(prompt=prompt, system_instruction=system_instruction, temperature=0.2)
    data["week_id"] = resolved_week
    if not data.get("product_id"):
        data["product_id"] = f"prod_{resolved_week.lower().replace('-', '_')}_01"
    return SheetBlueprint.model_validate(data)
