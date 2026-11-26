from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any, Optional

DAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


def parse_timestamp(value: Any) -> datetime:
    """Convierte un timestamp ISO-8601 con zona horaria a UTC."""
    if not isinstance(value, str):
        raise ValueError("Cada interacción debe tener un timestamp ISO-8601.")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Cada interacción debe tener un timestamp ISO-8601 válido.") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Cada timestamp debe incluir zona horaria.")
    return parsed.astimezone(timezone.utc)


def _distribution(documents: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    counts = Counter(
        str(document[field]).strip()
        for document in documents
        if document.get(field) is not None and str(document[field]).strip()
    )
    return [
        {"label": label, "count": count}
        for label, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


def _tags_distribution(interactions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: Counter[str] = Counter()
    for item in interactions:
        tags = item.get("etiquetas")
        if isinstance(tags, list):
            for tag in tags:
                clean = str(tag).strip()
                if clean:
                    counts[clean] += 1
    return [
        {"label": label, "count": count}
        for label, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


def _safe_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    return 0


def classify_sentiment(value: Any) -> Optional[str]:
    """Clasifica el puntaje numérico de sentimiento en positivo, neutral o negativo."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    if value >= 0.2:
        return "positivo"
    if value <= -0.2:
        return "negativo"
    return "neutral"


def filter_users(
    users: list[dict[str, Any]],
    *,
    q: Optional[str] = None,
    estatus: Optional[str] = None,
    plataforma: Optional[str] = None,
    especie: Optional[str] = None,
    interes: Optional[str] = None,
    rango_edad: Optional[str] = None,
    pais: Optional[str] = None,
    es_artista: Optional[bool] = None,
    consent: Optional[bool] = None,
) -> list[dict[str, Any]]:
    """Filtra usuarios por criterios demográficos, de actividad y consentimiento."""
    query = q.strip().lower() if q else ""
    status_filter = estatus.strip().lower() if estatus else ""
    platform_filter = plataforma.strip().lower() if plataforma else ""
    species_filter = especie.strip().lower() if especie else ""
    interest_filter = interes.strip().lower() if interes else ""
    age_filter = rango_edad.strip().lower() if rango_edad else ""
    country_filter = pais.strip().lower() if pais else ""

    filtered: list[dict[str, Any]] = []
    for user in users:
        if status_filter and str(user.get("estatus", "")).strip().lower() != status_filter:
            continue
        if platform_filter and str(user.get("plataforma_principal", "")).strip().lower() != platform_filter:
            continue
        if species_filter and str(user.get("especie_fursona", "")).strip().lower() != species_filter:
            continue
        if interest_filter and str(user.get("interes_principal", "")).strip().lower() != interest_filter:
            continue
        if age_filter and str(user.get("rango_edad", "")).strip().lower() != age_filter:
            continue
        if country_filter:
            if user.get("consentimiento_datos") is not True:
                continue
            if str(user.get("pais", "")).strip().lower() != country_filter:
                continue
        if es_artista is not None and (user.get("es_artista") is True) != es_artista:
            continue
        if consent is not None and (user.get("consentimiento_datos") is True) != consent:
            continue
        if query:
            geo_parts = (
                [user.get("pais"), user.get("estado"), user.get("ciudad")]
                if user.get("consentimiento_datos") is True
                else []
            )
            haystack = " ".join(
                str(val)
                for val in (
                    user.get("id_usuario"),
                    user.get("alias"),
                    user.get("estatus"),
                    user.get("plataforma_principal"),
                    user.get("especie_fursona"),
                    user.get("interes_principal"),
                    user.get("rango_edad"),
                    *geo_parts,
                )
                if val
            ).lower()
            if query not in haystack:
                continue
        filtered.append(user)
    return filtered


def filter_interactions(
    interactions: list[dict[str, Any]],
    *,
    q: Optional[str] = None,
    canal: Optional[str] = None,
    tema: Optional[str] = None,
    tipo: Optional[str] = None,
    etiqueta: Optional[str] = None,
    dispositivo: Optional[str] = None,
    sentiment: Optional[str] = None,
    month: Optional[str] = None,
    weekday: Optional[int] = None,
    hour: Optional[int] = None,
    id_usuario: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Filtra interacciones de forma uniforme por criterios analíticos."""
    query = q.strip().lower() if q else ""
    channel_filter = canal.strip().lower() if canal else ""
    topic_filter = tema.strip().lower() if tema else ""
    type_filter = tipo.strip().lower() if tipo else ""
    tag_filter = etiqueta.strip().lower() if etiqueta else ""
    device_filter = dispositivo.strip().lower() if dispositivo else ""
    sentiment_filter = sentiment.strip().lower() if sentiment else ""
    month_filter = month.strip() if month else ""
    user_filter = id_usuario.strip().lower() if id_usuario else ""

    filtered: list[dict[str, Any]] = []
    for item in interactions:
        if user_filter and str(item.get("id_usuario", "")).strip().lower() != user_filter:
            continue
        if channel_filter and str(item.get("canal", "")).strip().lower() != channel_filter:
            continue
        if topic_filter and str(item.get("tema", "")).strip().lower() != topic_filter:
            continue
        if type_filter and str(item.get("tipo", "")).strip().lower() != type_filter:
            continue
        if device_filter and str(item.get("dispositivo", "")).strip().lower() != device_filter:
            continue
        if tag_filter:
            tags = [str(t).strip().lower() for t in (item.get("etiquetas") or [])]
            if tag_filter not in tags:
                continue
        if sentiment_filter and classify_sentiment(item.get("sentimiento")) != sentiment_filter:
            continue
        if month_filter or weekday is not None or hour is not None:
            ts = parse_timestamp(item.get("timestamp"))
            if month_filter and ts.strftime("%Y-%m") != month_filter:
                continue
            if weekday is not None and ts.weekday() != weekday:
                continue
            if hour is not None and ts.hour != hour:
                continue
        if query:
            tags_str = " ".join(str(t) for t in (item.get("etiquetas") or []))
            haystack = " ".join(
                [
                    str(item.get("id_interaccion") or ""),
                    str(item.get("id_usuario") or ""),
                    str(item.get("canal") or ""),
                    str(item.get("tipo") or ""),
                    str(item.get("tema") or ""),
                    str(item.get("texto") or ""),
                    str(item.get("dispositivo") or ""),
                    str(item.get("idioma") or ""),
                    tags_str,
                ]
            ).lower()
            if query not in haystack:
                continue
        filtered.append(item)
    return filtered


def build_analytics(
    users: list[dict[str, Any]],
    interactions: list[dict[str, Any]],
) -> dict[str, Any]:
    status_counts = Counter(
        str(user.get("estatus", "")).strip().lower()
        for user in users
        if user.get("estatus")
    )
    consented_users = [u for u in users if u.get("consentimiento_datos") is True]
    authorized_consent = len(consented_users)
    redacted_consent = len(users) - authorized_consent
    artist_count = sum(1 for u in users if u.get("es_artista") is True)

    user_sentiments = [
        float(u["sentimiento_promedio"])
        for u in users
        if isinstance(u.get("sentimiento_promedio"), (int, float))
        and not isinstance(u.get("sentimiento_promedio"), bool)
    ]

    sentiments = [
        float(item["sentimiento"])
        for item in interactions
        if isinstance(item.get("sentimiento"), (int, float))
        and not isinstance(item.get("sentimiento"), bool)
    ]
    text_lengths = [
        int(item["longitud_texto"])
        for item in interactions
        if isinstance(item.get("longitud_texto"), (int, float))
        and not isinstance(item.get("longitud_texto"), bool)
    ]
    sentiment_breakdown = Counter(
        label
        for item in interactions
        if (label := classify_sentiment(item.get("sentimiento"))) is not None
    )

    monthly: Counter[str] = Counter()
    heatmap = [[0 for _ in range(24)] for _ in range(7)]

    for interaction in interactions:
        timestamp = parse_timestamp(interaction.get("timestamp"))
        monthly[timestamp.strftime("%Y-%m")] += 1
        heatmap[timestamp.weekday()][timestamp.hour] += 1

    return {
        "users": {
            "total": len(users),
            "active": status_counts.get("activo", 0),
            "at_risk": status_counts.get("en_riesgo", 0),
            "by_status": [
                {"label": label, "count": count}
                for label, count in sorted(status_counts.items())
            ],
            "by_platform": _distribution(users, "plataforma_principal"),
            "by_species": _distribution(users, "especie_fursona"),
            "by_age_range": _distribution(users, "rango_edad"),
            "by_interest": _distribution(users, "interes_principal"),
            "by_country": _distribution(consented_users, "pais"),
            "by_city": _distribution(consented_users, "ciudad")[:12],
            "artists": {
                "artists": artist_count,
                "non_artists": len(users) - artist_count,
            },
            "engagement_totals": {
                "mensajes_30d": sum(_safe_int(u.get("mensajes_30d")) for u in users),
                "reacciones_30d": sum(_safe_int(u.get("reacciones_30d")) for u in users),
                "eventos_asistidos": sum(_safe_int(u.get("eventos_asistidos")) for u in users),
                "comisiones_compradas": sum(_safe_int(u.get("comisiones_compradas")) for u in users),
                "average_user_sentiment": round(sum(user_sentiments) / len(user_sentiments), 3)
                if user_sentiments
                else None,
            },
            "consent": {
                "authorized": authorized_consent,
                "redacted": redacted_consent,
            },
        },
        "interactions": {
            "total": len(interactions),
            "average_sentiment": round(sum(sentiments) / len(sentiments), 3)
            if sentiments
            else None,
            "sentiment_breakdown": {
                "positive": sentiment_breakdown.get("positivo", 0),
                "neutral": sentiment_breakdown.get("neutral", 0),
                "negative": sentiment_breakdown.get("negativo", 0),
            },
            "totals": {
                "reacciones_recibidas": sum(_safe_int(i.get("reacciones_recibidas")) for i in interactions),
                "average_text_length": round(sum(text_lengths) / len(text_lengths), 1)
                if text_lengths
                else 0.0,
            },
            "by_channel": _distribution(interactions, "canal"),
            "by_type": _distribution(interactions, "tipo"),
            "by_topic": _distribution(interactions, "tema"),
            "by_tag": _tags_distribution(interactions),
            "by_device": _distribution(interactions, "dispositivo"),
            "by_language": _distribution(interactions, "idioma"),
            "by_month": [
                {"label": label, "count": monthly[label]}
                for label in sorted(monthly)
            ],
            "heatmap": {"days": list(DAYS), "hours": list(range(24)), "counts": heatmap},
        },
    }
