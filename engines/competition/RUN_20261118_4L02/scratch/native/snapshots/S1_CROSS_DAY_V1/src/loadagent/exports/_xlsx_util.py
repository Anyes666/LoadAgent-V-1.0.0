"""Shared XLSX cell-safety helpers for offline workbook exports.

Spreadsheet-injection guard: text cells whose first character is one of
``= + - @`` are prefixed with a leading apostrophe so Excel/WPS treats them
as literal text instead of a formula.  All export paths that write
user-controlled strings (cargo names, remarks, ...) into workbooks must go
through :func:`safe_xlsx_text` (or :func:`xlsx_cell`) so the guard cannot be
bypassed by writing a cell directly.
"""

from __future__ import annotations

import json
from typing import Any


# Excel formula-introducing prefixes, see OWASP "CSV Injection" family.
_FORMULA_PREFIXES = ("=", "+", "-", "@")


def safe_xlsx_text(value: Any) -> str:
    """Return ``value`` as text, neutralising spreadsheet-injection prefixes.

    ``None`` becomes ``""`` (callers that need a display fallback such as
    "未提供" apply it themselves).  Non-string scalars are stringified
    without losing falsy values (``0``/``False`` are preserved).
    """
    if value is None:
        return ""
    text = str(value)
    if text.startswith(_FORMULA_PREFIXES):
        return "'" + text
    return text


def xlsx_cell(value: Any) -> Any:
    """Return a cell-safe value mirroring the legacy ``_xlsx_cell`` contract.

    - ``None`` -> the display fallback ``"未提供"`` (existing behaviour).
    - ``dict``/``list``/``tuple`` -> compact deterministic JSON text.
    - anything else -> :func:`safe_xlsx_text` (injection-guarded, ``0`` kept).
    """
    if value is None:
        return "未提供"
    if isinstance(value, (dict, list, tuple)):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
        return safe_xlsx_text(text)
    return safe_xlsx_text(value)
