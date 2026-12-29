"""Canonical editorial-code metadata; no issuance in this stage."""

from __future__ import annotations

import re


class EditorialCodeValidationError(ValueError):
    """An assigned editorial code has an invalid canonical form."""


_CODE = re.compile(r"[A-Z]{3}-(?:00[1-9]|0[1-9][0-9]|[1-9][0-9]{2,})")


def normalize_editorial_code(value: object) -> str | None:
    """Validate an optional already-issued code without rewriting it."""
    if value is None:
        return None
    if not isinstance(value, str) or _CODE.fullmatch(value) is None:
        raise EditorialCodeValidationError("editorial code is invalid")
    return value
