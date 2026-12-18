from schemas.contracts import (
    contains_any_url,
    sanitize_cell,
    to_drive_copy_url,
    validate_reply_4_utm,
)


def test_sanitize_cell_blocks_formula_injection():
    assert sanitize_cell("=SUM(A1:A2)") == "'=SUM(A1:A2)"
    assert sanitize_cell("+cmd|'/C calc'!A0") == "'+cmd|'/C calc'!A0"
    assert sanitize_cell("-10") == "'-10"
    assert sanitize_cell("@mention") == "'@mention"
    assert sanitize_cell("Clean spreadsheet title") == "Clean spreadsheet title"


def test_to_drive_copy_url():
    src = "https://docs.google.com/spreadsheets/d/abc123/edit?usp=drivesdk"
    assert to_drive_copy_url(src) == "https://docs.google.com/spreadsheets/d/abc123/copy"


def test_contains_any_url_blocks_links_and_shorteners():
    assert contains_any_url("Check this out at https://payhip.com/b/test") is True
    assert contains_any_url("Go to bit.ly/xyz123 now") is True
    assert contains_any_url("Built a clean tax tracker with zero formulas broken.") is False


def test_validate_reply_4_utm_accepts_valid_and_rejects_bad():
    good = (
        "Grab the sheet here: "
        "https://payhip.com/b/budget-sheet?utm_source=threads_agent&utm_medium=organic_thread&utm_campaign=2026-W51&utm_content=hook_01"
    )
    ok, _ = validate_reply_4_utm(good, "2026-W51", "hook_01")
    assert ok is True

    missing_utm = "Grab the sheet here: https://payhip.com/b/budget-sheet"
    ok2, _ = validate_reply_4_utm(missing_utm, "2026-W51", "hook_01")
    assert ok2 is False

    wrong_domain = (
        "https://example.com/b/budget-sheet?utm_source=threads_agent&utm_campaign=2026-W51&utm_content=hook_01"
    )
    ok3, _ = validate_reply_4_utm(wrong_domain, "2026-W51", "hook_01")
    assert ok3 is False
