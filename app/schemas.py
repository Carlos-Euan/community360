from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.security import MAX_PASSWORD_LENGTH

PLACEHOLDER_VALUES = {"", "-", "--", "---", "—", "_", "null", "none", "nan", "n/a"}


def _require_timezone(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamp debe incluir zona horaria.")
        return value.astimezone(timezone.utc)
    return value


def _clean_optional_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip()
    if cleaned.lower() in PLACEHOLDER_VALUES:
        return None
    return cleaned


def _clean_tags(values: Any) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        raw_list = values.replace(",", "|").split("|")
    elif isinstance(values, list):
        raw_list = values
    else:
        raise ValueError("etiquetas debe ser una lista de cadenas o texto delimitado por '|'.")
    cleaned = [
        str(value).strip()
        for value in raw_list
        if str(value).strip().lower() not in PLACEHOLDER_VALUES
    ]
    if len(cleaned) > 40:
        raise ValueError("Se permiten como máximo 40 etiquetas.")
    if any(len(value) > 80 for value in cleaned):
        raise ValueError("Cada etiqueta debe tener como máximo 80 caracteres.")
    return cleaned


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class InteractionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id_usuario: str = Field(min_length=1, max_length=80)
    timestamp: datetime
    canal: Optional[str] = Field(default=None, max_length=80)
    tipo: Optional[str] = Field(default=None, max_length=80)
    texto: Optional[str] = Field(default=None, max_length=10000)
    tema: Optional[str] = Field(default=None, max_length=120)
    sentimiento: Optional[float] = Field(default=None, ge=-1, le=1)
    idioma: Optional[str] = Field(default=None, max_length=20)
    pais: Optional[str] = Field(default=None, max_length=120)
    estado: Optional[str] = Field(default=None, max_length=120)
    ciudad: Optional[str] = Field(default=None, max_length=120)
    dispositivo: Optional[str] = Field(default=None, max_length=80)
    longitud_texto: Optional[int] = Field(default=None, ge=0)
    reacciones_recibidas: Optional[int] = Field(default=None, ge=0)
    etiquetas: list[str] = Field(default_factory=list, max_length=40)

    _timestamp_utc = field_validator("timestamp")(_require_timezone)
    _clean_fields = field_validator(
        "canal",
        "tipo",
        "texto",
        "tema",
        "idioma",
        "pais",
        "estado",
        "ciudad",
        "dispositivo",
        mode="before",
    )(_clean_optional_text)

    @field_validator("id_usuario")
    @classmethod
    def strip_user_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or cleaned.lower() in PLACEHOLDER_VALUES:
            raise ValueError("id_usuario no puede estar vacío.")
        return cleaned

    @field_validator("etiquetas", mode="before")
    @classmethod
    def clean_tags(cls, values: Any) -> list[str]:
        return _clean_tags(values)


class InteractionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id_usuario: Optional[str] = Field(default=None, min_length=1, max_length=80)
    timestamp: Optional[datetime] = None
    canal: Optional[str] = Field(default=None, max_length=80)
    tipo: Optional[str] = Field(default=None, max_length=80)
    texto: Optional[str] = Field(default=None, max_length=10000)
    tema: Optional[str] = Field(default=None, max_length=120)
    sentimiento: Optional[float] = Field(default=None, ge=-1, le=1)
    idioma: Optional[str] = Field(default=None, max_length=20)
    pais: Optional[str] = Field(default=None, max_length=120)
    estado: Optional[str] = Field(default=None, max_length=120)
    ciudad: Optional[str] = Field(default=None, max_length=120)
    dispositivo: Optional[str] = Field(default=None, max_length=80)
    longitud_texto: Optional[int] = Field(default=None, ge=0)
    reacciones_recibidas: Optional[int] = Field(default=None, ge=0)
    etiquetas: Optional[list[str]] = Field(default=None, max_length=40)

    _timestamp_utc = field_validator("timestamp")(_require_timezone)
    _clean_fields = field_validator(
        "canal",
        "tipo",
        "texto",
        "tema",
        "idioma",
        "pais",
        "estado",
        "ciudad",
        "dispositivo",
        mode="before",
    )(_clean_optional_text)

    @field_validator("id_usuario")
    @classmethod
    def strip_user_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned or cleaned.lower() in PLACEHOLDER_VALUES:
            raise ValueError("id_usuario no puede estar vacío.")
        return cleaned

    @field_validator("etiquetas", mode="before")
    @classmethod
    def clean_tags(cls, values: Any) -> Optional[list[str]]:
        if values is None:
            return values
        return _clean_tags(values)
