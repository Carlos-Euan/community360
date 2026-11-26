from __future__ import annotations

from typing import Any, Optional

GEOGRAPHIC_FIELDS = ("pais", "estado", "ciudad", "latitud", "longitud", "zona_horaria")


def redact_geography(
    document: dict[str, Any],
    consent: Optional[bool],
) -> dict[str, Any]:
    sanitized = dict(document)
    if consent is not True:
        for field in GEOGRAPHIC_FIELDS:
            if field in sanitized:
                sanitized[field] = None
    return sanitized
