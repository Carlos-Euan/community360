from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    astra_endpoint: str
    astra_token: str = field(repr=False)
    astra_keyspace: str
    session_secret: str = field(repr=False)
    session_cookie_secure: bool = False

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv(BASE_DIR / ".env", override=False)
        settings = cls(
            astra_endpoint=os.getenv("ASTRA_DB_API_ENDPOINT", "").strip().rstrip("/"),
            astra_token=os.getenv("ASTRA_DB_APPLICATION_TOKEN", "").strip(),
            astra_keyspace=os.getenv("ASTRA_DB_KEYSPACE", "community360").strip(),
            session_secret=os.getenv("SESSION_SECRET", "").strip(),
            session_cookie_secure=_parse_bool(
                os.getenv("SESSION_COOKIE_SECURE", "false"),
                "SESSION_COOKIE_SECURE",
            ),
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        parsed_endpoint = urlparse(self.astra_endpoint)
        if parsed_endpoint.scheme != "https" or not parsed_endpoint.netloc:
            raise ValueError("ASTRA_DB_API_ENDPOINT debe ser una URL HTTPS válida.")
        if not self.astra_token:
            raise ValueError("Falta ASTRA_DB_APPLICATION_TOKEN en el entorno.")
        if not self.astra_keyspace:
            raise ValueError("Falta ASTRA_DB_KEYSPACE en el entorno.")
        if len(self.session_secret) < 32:
            raise ValueError("SESSION_SECRET debe tener al menos 32 caracteres.")


def _parse_bool(value: str, name: str) -> bool:
    normalized = value.strip().lower()
    if normalized not in {"true", "false"}:
        raise ValueError(f"{name} debe ser true o false.")
    return normalized == "true"
