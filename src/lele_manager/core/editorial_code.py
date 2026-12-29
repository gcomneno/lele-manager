"""Canonical editorial-code metadata; no issuance in this stage."""

from __future__ import annotations

import re
from uuid import UUID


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


def editorial_metadata(code: object, issuance: object) -> tuple[str | None, str | None]:
    """The visible code and internal issuance event are an inseparable pair."""
    code_value = normalize_editorial_code(code)
    if code_value is None and issuance is None:
        return None, None
    if code_value is None or not isinstance(issuance, str):
        raise EditorialCodeValidationError("editorial code has no issuance identity")
    try:
        if str(UUID(issuance)) != issuance:
            raise ValueError("noncanonical UUID")
    except ValueError as exc:
        raise EditorialCodeValidationError("editorial issuance identity is invalid") from exc
    return code_value, issuance
