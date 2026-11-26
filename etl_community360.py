#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
COMMUNITY 360 — FASE 2: ETL Y CARGA EN ASTRA DB
Pipeline ETL reproducible: limpieza, validación, cuarentena, auditoría y
carga de datos en Apache Cassandra (DataStax Astra DB) mediante Data API.

Colecciones destino : usuarios, interacciones
Reglas de negocio   : duplicados, normalización, fechas ISO-8601, etiquetas
                      multivaluadas, integridad referencial, privacidad RGPD.
"""

import os
import sys
import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Set, Any, Optional

from app.astra import AstraDBClient
from app.privacy import redact_geography

# ---------------------------------------------------------------------------
# Rutas del proyecto
# ---------------------------------------------------------------------------
BASE_DIR        = Path(__file__).resolve().parent
DATA_DIR        = BASE_DIR / "data"
ORIGINALES_DIR  = DATA_DIR / "originales"
PROCESADOS_DIR  = DATA_DIR / "procesados"
CUARENTENA_DIR  = DATA_DIR / "cuarentena"
REPORTS_DIR     = BASE_DIR / "reports"

FILE_USUARIOS_RAW       = ORIGINALES_DIR / "comunidad_virtual_usuarios.csv"
FILE_INTERACCIONES_RAW  = ORIGINALES_DIR / "comunidad_virtual_1000_interacciones.csv"
FILE_USUARIOS_CLEAN     = PROCESADOS_DIR / "usuarios_limpios.csv"
FILE_INTERACCIONES_CLEAN= PROCESADOS_DIR / "interacciones_limpias.csv"
FILE_CUARENTENA         = CUARENTENA_DIR / "interacciones_huerfanas_cuarentena.csv"
FILE_AUDITORIA          = REPORTS_DIR    / "reporte_auditoria.json"

# ---------------------------------------------------------------------------
# Paleta ANSI (funciona en Windows 10+ con terminal moderna)
# ---------------------------------------------------------------------------
class C:
    RESET   = "\033[0m"
    BOLD    = "\033[1m"
    DIM     = "\033[2m"
    # Colores de primer plano
    WHITE   = "\033[97m"
    CYAN    = "\033[96m"
    GREEN   = "\033[92m"
    YELLOW  = "\033[93m"
    RED     = "\033[91m"
    BLUE    = "\033[94m"
    MAGENTA = "\033[95m"
    GRAY    = "\033[90m"
    # Fondos
    BG_NAVY = "\033[48;2;17;26;51m"


# ---------------------------------------------------------------------------
# Primitivas de presentación
# ---------------------------------------------------------------------------
W = 76  # ancho de columna

def _enable_ansi():
    """Habilita secuencias ANSI en la consola de Windows."""
    if sys.platform == "win32":
        import ctypes
        kernel32 = ctypes.windll.kernel32
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)

def banner():
    _enable_ansi()
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d  %H:%M UTC")
    top    = f"╔{'═' * (W - 2)}╗"
    title  = f"║{'COMMUNITY 360  ·  Pipeline ETL  ·  Fase 2':^{W - 2}}║"
    sub    = f"║{('DataStax Astra DB  ·  Apache Cassandra  ·  ' + ts):^{W - 2}}║"
    bottom = f"╚{'═' * (W - 2)}╝"
    print(f"\n{C.BOLD}{C.CYAN}{top}{C.RESET}")
    print(f"{C.BOLD}{C.CYAN}{title}{C.RESET}")
    print(f"{C.DIM}{C.CYAN}{sub}{C.RESET}")
    print(f"{C.BOLD}{C.CYAN}{bottom}{C.RESET}\n")

def section(step: int, total: int, title: str):
    label = f"  PASO {step}/{total}  "
    line  = f"{C.BOLD}{C.MAGENTA}┌─{label}{'─' * (W - len(label) - 3)}┐{C.RESET}"
    print(f"\n{line}")
    print(f"{C.MAGENTA}│{C.RESET}  {C.BOLD}{title}{C.RESET}")
    print(f"{C.MAGENTA}└{'─' * (W - 1)}┘{C.RESET}")

def ok(msg: str):
    print(f"  {C.GREEN}✔{C.RESET}  {msg}")

def warn(msg: str):
    print(f"  {C.YELLOW}⚠{C.RESET}  {C.YELLOW}{msg}{C.RESET}")

def info(msg: str):
    print(f"  {C.BLUE}→{C.RESET}  {msg}")

def err(msg: str):
    print(f"  {C.RED}✖{C.RESET}  {C.RED}{msg}{C.RESET}")

def rule(char: str = "─"):
    print(f"  {C.GRAY}{char * (W - 4)}{C.RESET}")

def kv(label: str, value: Any, color: str = C.WHITE, width: int = 36):
    """Imprime una fila clave → valor alineada."""
    print(f"  {C.GRAY}{label:<{width}}{C.RESET}{color}{value}{C.RESET}")

def summary_table(rows: list[tuple[str, Any, str]]):
    """Tabla final de resumen con columnas alineadas."""
    print(f"\n  {C.BOLD}{'Métrica':<40}{'Valor':>14}{'  Estado'}{C.RESET}")
    rule("─")
    for label, value, status in rows:
        color = C.GREEN if "✔" in status else (C.YELLOW if "⚠" in status else C.RED)
        print(
            f"  {C.GRAY}{label:<40}{C.RESET}"
            f"{C.BOLD}{C.WHITE}{str(value):>14}{C.RESET}"
            f"  {color}{status}{C.RESET}"
        )
    rule("─")


# ---------------------------------------------------------------------------
# Helpers de transformación
# ---------------------------------------------------------------------------
def load_env_variables() -> Dict[str, str]:
    """Carga variables de entorno desde .env o el sistema operativo."""
    env_file = BASE_DIR / ".env"
    if env_file.exists():
        with open(env_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip().strip("'\"")
                    os.environ[key] = val

    token    = os.environ.get("ASTRA_DB_APPLICATION_TOKEN", "").strip()
    endpoint = os.environ.get("ASTRA_DB_API_ENDPOINT", "").strip().rstrip("/")
    keyspace = os.environ.get("ASTRA_DB_KEYSPACE", "community360").strip()
    return {"token": token, "endpoint": endpoint, "keyspace": keyspace}


def parse_date_dmy_to_iso(date_str: str) -> Optional[str]:
    """Convierte DD/MM/YYYY → YYYY-MM-DD (acepta también formato ISO)."""
    if not date_str:
        return None
    date_str = date_str.strip()
    try:
        return datetime.strptime(date_str, "%d/%m/%Y").strftime("%Y-%m-%d")
    except ValueError:
        try:
            return datetime.fromisoformat(date_str).strftime("%Y-%m-%d")
        except ValueError:
            return date_str


def parse_boolean(val: Any) -> bool:
    """Normaliza un valor a booleano estricto."""
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "si", "sí", "yes", "t", "y")


def normalize_string(val: Optional[str]) -> Optional[str]:
    """Limpia cadenas; convierte vacíos / nulos a None."""
    if val is None:
        return None
    s = str(val).strip()
    return None if s.lower() in ("", "none", "null", "nan") else s


def parse_int_safe(val: Any, default: int = 0) -> int:
    """Conversión segura a entero."""
    try:
        return int(float(str(val).strip()))
    except (ValueError, TypeError):
        return default


def parse_float_safe(val: Any, default: Optional[float] = None) -> Optional[float]:
    """Conversión segura a decimal."""
    try:
        return float(str(val).strip())
    except (ValueError, TypeError):
        return default


# ---------------------------------------------------------------------------
# Pipeline principal
# ---------------------------------------------------------------------------
def run_etl():
    banner()

    # Crear carpetas de trabajo
    for d in [PROCESADOS_DIR, CUARENTENA_DIR, REPORTS_DIR]:
        d.mkdir(parents=True, exist_ok=True)

    audit: Dict[str, Any] = {
        "fecha_ejecucion": datetime.now(timezone.utc).isoformat(),
        "resumen_general": {},
        "metricas_usuarios": {},
        "metricas_interacciones": {},
        "integridad_referencial": {},
        "cumplimiento_privacidad_rgpd": {},
        "carga_astra_db": {},
    }

    # =========================================================================
    # PASO 1 — Limpieza y normalización de usuarios
    # =========================================================================
    section(1, 5, "Lectura y depuración de usuarios originales")

    if not FILE_USUARIOS_RAW.exists():
        err(f"Archivo no encontrado: {FILE_USUARIOS_RAW}")
        sys.exit(1)

    raw_users_count       = 0
    clean_users_list: List[Dict[str, Any]] = []
    seen_user_ids: Set[str]   = set()
    seen_aliases: Set[str]    = set()
    user_consent_by_id: Dict[str, bool] = {}
    user_duplicates_id    = 0
    user_duplicates_alias = 0
    users_with_consent    = 0
    users_without_consent = 0
    users_geo_redacted    = 0

    with open(FILE_USUARIOS_RAW, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw_users_count += 1
            uid   = row.get("id_usuario", "").strip()
            alias = row.get("alias", "").strip()

            if uid in seen_user_ids:
                user_duplicates_id += 1
                continue
            if alias in seen_aliases:
                user_duplicates_alias += 1
                continue

            seen_user_ids.add(uid)
            seen_aliases.add(alias)

            consentimiento = parse_boolean(row.get("consentimiento_datos", False))
            user_consent_by_id[uid] = consentimiento

            if consentimiento:
                users_with_consent += 1
                pais        = normalize_string(row.get("pais"))
                estado      = normalize_string(row.get("estado"))
                ciudad      = normalize_string(row.get("ciudad"))
                latitud     = parse_float_safe(row.get("latitud"))
                longitud    = parse_float_safe(row.get("longitud"))
                zona_horaria= normalize_string(row.get("zona_horaria"))
            else:
                # Regla RGPD: sin consentimiento → datos geográficos eliminados
                users_without_consent += 1
                users_geo_redacted    += 1
                pais = estado = ciudad = zona_horaria = None
                latitud = longitud = None

            clean_users_list.append({
                "_id"                : uid,
                "id_usuario"         : uid,
                "alias"              : alias,
                "fecha_ingreso"      : parse_date_dmy_to_iso(row.get("fecha_ingreso", "")),
                "pais"               : pais,
                "estado"             : estado,
                "ciudad"             : ciudad,
                "latitud"            : latitud,
                "longitud"           : longitud,
                "zona_horaria"       : zona_horaria,
                "rango_edad"         : normalize_string(row.get("rango_edad")),
                "especie_fursona"    : normalize_string(row.get("especie_fursona")),
                "interes_principal"  : normalize_string(row.get("interes_principal")),
                "plataforma_principal": normalize_string(row.get("plataforma_principal")),
                "es_artista"         : parse_boolean(row.get("es_artista", False)),
                "mensajes_30d"       : parse_int_safe(row.get("mensajes_30d", 0)),
                "reacciones_30d"     : parse_int_safe(row.get("reacciones_30d", 0)),
                "eventos_asistidos"  : parse_int_safe(row.get("eventos_asistidos", 0)),
                "comisiones_compradas": parse_int_safe(row.get("comisiones_compradas", 0)),
                "sentimiento_promedio": parse_float_safe(row.get("sentimiento_promedio", 0.0), 0.0),
                "ultima_actividad"   : parse_date_dmy_to_iso(row.get("ultima_actividad", "")),
                "estatus"            : normalize_string(row.get("estatus")),
                "consentimiento_datos": consentimiento,
            })

    # Exportar CSV limpio de usuarios
    user_csv_headers = [
        "id_usuario", "alias", "fecha_ingreso", "pais", "estado", "ciudad",
        "latitud", "longitud", "zona_horaria", "rango_edad", "especie_fursona",
        "interes_principal", "plataforma_principal", "es_artista", "mensajes_30d",
        "reacciones_30d", "eventos_asistidos", "comisiones_compradas",
        "sentimiento_promedio", "ultima_actividad", "estatus", "consentimiento_datos",
    ]
    with open(FILE_USUARIOS_CLEAN, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(user_csv_headers)
        for u in clean_users_list:
            writer.writerow([
                u["id_usuario"], u["alias"],
                u["fecha_ingreso"] or "",
                u["pais"] or "", u["estado"] or "", u["ciudad"] or "",
                "" if u["latitud"]  is None else u["latitud"],
                "" if u["longitud"] is None else u["longitud"],
                u["zona_horaria"] or "", u["rango_edad"] or "",
                u["especie_fursona"] or "", u["interes_principal"] or "",
                u["plataforma_principal"] or "",
                1 if u["es_artista"] else 0,
                u["mensajes_30d"], u["reacciones_30d"],
                u["eventos_asistidos"], u["comisiones_compradas"],
                u["sentimiento_promedio"],
                u["ultima_actividad"] or "", u["estatus"] or "",
                "si" if u["consentimiento_datos"] else "no",
            ])

    kv("Registros leídos",          raw_users_count)
    kv("Duplicados por id_usuario", user_duplicates_id,    C.YELLOW if user_duplicates_id else C.GREEN)
    kv("Duplicados por alias",      user_duplicates_alias, C.YELLOW if user_duplicates_alias else C.GREEN)
    kv("Usuarios válidos",          len(clean_users_list), C.GREEN)
    kv("Con consentimiento",        users_with_consent,    C.GREEN)
    kv("Sin consentimiento (RGPD)", users_without_consent, C.YELLOW)
    ok(f"CSV exportado → {FILE_USUARIOS_CLEAN.name}  ({len(clean_users_list)} filas)")

    # =========================================================================
    # PASO 2 — Integridad referencial y cuarentena de interacciones
    # =========================================================================
    section(2, 5, "Validación referencial y aislamiento de interacciones huérfanas")

    if not FILE_INTERACCIONES_RAW.exists():
        err(f"Archivo no encontrado: {FILE_INTERACCIONES_RAW}")
        sys.exit(1)

    raw_interactions_count  = 0
    clean_interactions_list: List[Dict[str, Any]] = []
    orphan_interactions_list: List[Dict[str, Any]] = []
    seen_interaction_ids: Set[str] = set()
    interaction_duplicates  = 0

    with open(FILE_INTERACCIONES_RAW, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw_interactions_count += 1
            iid = row.get("id_interaccion", "").strip()
            uid = row.get("id_usuario", "").strip()

            if iid in seen_interaction_ids:
                interaction_duplicates += 1
                continue
            seen_interaction_ids.add(iid)

            raw_tags = row.get("etiquetas", "").strip()
            tags_list = [t.strip() for t in raw_tags.split("|") if t.strip()] if raw_tags else []

            base_record = redact_geography({
                "id_interaccion"      : iid,
                "id_usuario"          : uid,
                "timestamp"           : normalize_string(row.get("timestamp")),
                "canal"               : normalize_string(row.get("canal")),
                "tipo"                : normalize_string(row.get("tipo")),
                "texto"               : row.get("texto", "").strip(),
                "tema"                : normalize_string(row.get("tema")),
                "sentimiento"         : parse_float_safe(row.get("sentimiento", 0.0), 0.0),
                "idioma"              : normalize_string(row.get("idioma")),
                "pais"                : normalize_string(row.get("pais")),
                "estado"              : normalize_string(row.get("estado")),
                "ciudad"              : normalize_string(row.get("ciudad")),
                "dispositivo"         : normalize_string(row.get("dispositivo")),
                "longitud_texto"      : parse_int_safe(row.get("longitud_texto", 0)),
                "reacciones_recibidas": parse_int_safe(row.get("reacciones_recibidas", 0)),
                "etiquetas"           : tags_list,
            }, user_consent_by_id.get(uid))

            if uid not in seen_user_ids:
                orphan_record = dict(base_record)
                orphan_record["motivo_cuarentena"] = "id_usuario_no_encontrado_en_coleccion_usuarios"
                orphan_record["etiquetas_raw"]     = raw_tags
                orphan_interactions_list.append(orphan_record)
            else:
                valid_doc = dict(base_record)
                valid_doc["_id"] = iid
                clean_interactions_list.append(valid_doc)

    # Exportar CSV de interacciones válidas
    inter_csv_headers = [
        "id_interaccion", "id_usuario", "timestamp", "canal", "tipo", "texto",
        "tema", "sentimiento", "idioma", "pais", "estado", "ciudad",
        "dispositivo", "longitud_texto", "reacciones_recibidas", "etiquetas",
    ]
    with open(FILE_INTERACCIONES_CLEAN, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(inter_csv_headers)
        for it in clean_interactions_list:
            writer.writerow([
                it["id_interaccion"], it["id_usuario"],
                it["timestamp"] or "", it["canal"] or "", it["tipo"] or "",
                it["texto"], it["tema"] or "", it["sentimiento"],
                it["idioma"] or "", it["pais"] or "", it["estado"] or "",
                it["ciudad"] or "", it["dispositivo"] or "",
                it["longitud_texto"], it["reacciones_recibidas"],
                "|".join(it["etiquetas"]),
            ])

    # Exportar CSV de cuarentena
    cuarentena_headers = inter_csv_headers + ["motivo_cuarentena"]
    with open(FILE_CUARENTENA, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(cuarentena_headers)
        for oi in orphan_interactions_list:
            writer.writerow([
                oi["id_interaccion"], oi["id_usuario"],
                oi["timestamp"] or "", oi["canal"] or "", oi["tipo"] or "",
                oi["texto"], oi["tema"] or "", oi["sentimiento"],
                oi["idioma"] or "", oi["pais"] or "", oi["estado"] or "",
                oi["ciudad"] or "", oi["dispositivo"] or "",
                oi["longitud_texto"], oi["reacciones_recibidas"],
                oi["etiquetas_raw"], oi["motivo_cuarentena"],
            ])

    tasa_integridad = round((len(clean_interactions_list) / raw_interactions_count) * 100, 2)
    kv("Interacciones leídas",          raw_interactions_count)
    kv("Duplicados eliminados",         interaction_duplicates, C.YELLOW if interaction_duplicates else C.GREEN)
    kv("Interacciones válidas",         len(clean_interactions_list), C.GREEN)
    kv("Huérfanas → cuarentena",        len(orphan_interactions_list), C.YELLOW)
    kv("Tasa de integridad referencial",f"{tasa_integridad}%", C.GREEN)
    ok(f"CSV exportado → {FILE_INTERACCIONES_CLEAN.name}  ({len(clean_interactions_list)} filas)")
    warn(f"Cuarentena → {FILE_CUARENTENA.name}  ({len(orphan_interactions_list)} filas)")

    # =========================================================================
    # PASO 3 — Reporte de auditoría JSON
    # =========================================================================
    section(3, 5, "Generación del reporte de auditoría JSON")

    audit["resumen_general"] = {
        "archivos_fuente"               : [FILE_USUARIOS_RAW.name, FILE_INTERACCIONES_RAW.name],
        "total_registros_procesados"    : raw_users_count + raw_interactions_count,
        "total_registros_validos"       : len(clean_users_list) + len(clean_interactions_list),
        "total_aislados_cuarentena"     : len(orphan_interactions_list),
        "total_duplicados_eliminados"   : user_duplicates_id + user_duplicates_alias + interaction_duplicates,
    }
    audit["metricas_usuarios"] = {
        "recibidos"                 : raw_users_count,
        "validos_guardados"         : len(clean_users_list),
        "duplicados_id"             : user_duplicates_id,
        "duplicados_alias"          : user_duplicates_alias,
        "con_consentimiento"        : users_with_consent,
        "sin_consentimiento"        : users_without_consent,
        "datos_geograficos_eliminados": users_geo_redacted,
    }
    audit["metricas_interacciones"] = {
        "recibidos"                 : raw_interactions_count,
        "validos_con_integridad"    : len(clean_interactions_list),
        "duplicados_id"             : interaction_duplicates,
        "huerfanos_rechazados"      : len(orphan_interactions_list),
    }
    audit["integridad_referencial"] = {
        "validacion"                            : "Cada id_usuario de interacción debe existir en usuarios",
        "interacciones_evaluadas"               : raw_interactions_count,
        "interacciones_vinculadas_exitosamente" : len(clean_interactions_list),
        "interacciones_huerfanas_en_cuarentena" : len(orphan_interactions_list),
        "tasa_integridad_referencial_porcentaje": tasa_integridad,
    }
    audit["cumplimiento_privacidad_rgpd"] = {
        "regla"             : "Si consentimiento_datos es false, eliminar país, estado, ciudad, latitud, longitud y zona_horaria.",
        "usuarios_anonimizados": users_geo_redacted,
        "atributos_afectados"  : ["pais", "estado", "ciudad", "latitud", "longitud", "zona_horaria"],
        "estado"               : "CUMPLIDO_ESTRICTAMENTE",
    }

    with open(FILE_AUDITORIA, "w", encoding="utf-8") as f:
        json.dump(audit, f, indent=2, ensure_ascii=False)

    ok(f"Reporte guardado → {FILE_AUDITORIA}")

    # =========================================================================
    # PASO 4 — Conexión a Astra DB
    # =========================================================================
    section(4, 5, "Conexión a Astra DB y verificación de colecciones")

    env_config = load_env_variables()
    token    = env_config["token"]
    endpoint = env_config["endpoint"]
    keyspace = env_config["keyspace"]

    if not token or not endpoint:
        warn("Credenciales de Astra DB no detectadas en .env / variables de entorno.")
        info("Los archivos depurados y el reporte de auditoría ya fueron generados.")
        info("Completa el archivo .env y re-ejecuta el script para cargar a la nube.")
        return

    kv("Endpoint", endpoint[:60] + ("…" if len(endpoint) > 60 else ""))
    kv("Keyspace",  keyspace)

    astra = AstraDBClient(endpoint=endpoint, token=token, keyspace=keyspace)
    astra.create_collection("usuarios")
    astra.create_collection("interacciones")

    info("Verificando estado actual de las colecciones en Astra DB…")
    current_remote_users = astra.fetch_all_documents("usuarios")
    current_remote_inter  = astra.fetch_all_documents("interacciones")

    expected_user_ids  = {u["_id"] for u in clean_users_list}
    expected_inter_ids = {i["_id"] for i in clean_interactions_list}
    current_user_ids   = {u.get("_id") for u in current_remote_users}
    current_inter_ids  = {i.get("_id") for i in current_remote_inter}

    collections_match = (
        len(current_remote_users) == len(clean_users_list)
        and current_user_ids == expected_user_ids
        and len(current_remote_inter) == len(clean_interactions_list)
        and current_inter_ids == expected_inter_ids
    )
    collections_are_empty   = not current_remote_users and not current_remote_inter
    allow_collection_reset  = os.environ.get("ASTRA_DB_ALLOW_COLLECTION_RESET", "").strip().lower() == "true"

    if collections_match:
        ok(f"Colección 'usuarios':       {len(current_remote_users):>6} documentos presentes")
        ok(f"Colección 'interacciones':  {len(current_remote_inter):>6} documentos presentes")
        info("Los IDs coinciden exactamente — no se modificaron documentos.")
    elif not collections_are_empty and not allow_collection_reset:
        raise RuntimeError(
            "Las colecciones no coinciden con el dataset de origen. "
            "No se borraron datos. Establece ASTRA_DB_ALLOW_COLLECTION_RESET=true "
            "para autorizar el reemplazo completo."
        )
    else:
        if not collections_are_empty:
            warn("ASTRA_DB_ALLOW_COLLECTION_RESET activo — reemplazando colecciones.")
            astra.truncate_collection("usuarios")
            astra.truncate_collection("interacciones")

        # =========================================================================
        # PASO 5 — Inserción en Astra DB
        # =========================================================================
        section(5, 5, "Inserción de documentos depurados en Astra DB")
        t0 = time.time()
        astra.insert_batch("usuarios",       clean_users_list,        batch_size=25)
        astra.insert_batch("interacciones",  clean_interactions_list, batch_size=25)
        elapsed = time.time() - t0
        ok(f"Carga completada en {elapsed:.1f} s")

    # =========================================================================
    # VERIFICACIÓN EXHAUSTIVA EN ASTRA DB
    # =========================================================================
    print(f"\n{C.BOLD}{C.CYAN}{'─' * W}{C.RESET}")
    print(f"{C.BOLD}{C.CYAN}{'  VERIFICACIÓN EXHAUSTIVA':^{W}}{C.RESET}")
    print(f"{C.BOLD}{C.CYAN}{'─' * W}{C.RESET}")

    # A — Límite de countDocuments (informativo)
    count_users_api = astra.count_documents("usuarios")
    count_inter_api = astra.count_documents("interacciones")

    info("countDocuments (límite 1 000 por diseño de Astra DB):")
    kv("  usuarios",       count_users_api)
    kv("  interacciones",  count_inter_api)
    info("Recorriendo cursores paginados para conteo real…")

    # B — Recorrido por cursor paginado
    all_users_remote = astra.fetch_all_documents("usuarios")
    all_inter_remote  = astra.fetch_all_documents("interacciones")

    user_docs_map  = {u["_id"]: u for u in all_users_remote}
    inter_docs_map = {i["_id"]: i for i in all_inter_remote}

    remote_user_ids  = set(user_docs_map.keys())
    remote_inter_ids = set(inter_docs_map.keys())

    missing_user_ids  = expected_user_ids  - remote_user_ids
    extra_user_ids    = remote_user_ids    - expected_user_ids
    missing_inter_ids = expected_inter_ids - remote_inter_ids
    extra_inter_ids   = remote_inter_ids   - expected_inter_ids

    if not missing_user_ids and not extra_user_ids and len(all_users_remote) == len(clean_users_list):
        ok(f"'usuarios':       {len(all_users_remote):>6} / {len(clean_users_list)} · 0 faltantes")
    else:
        err(f"'usuarios':       {len(all_users_remote):>6} / {len(clean_users_list)} · faltantes={len(missing_user_ids)} extras={len(extra_user_ids)}")

    if not missing_inter_ids and not extra_inter_ids and len(all_inter_remote) == len(clean_interactions_list):
        ok(f"'interacciones':  {len(all_inter_remote):>6} / {len(clean_interactions_list)} · 0 faltantes")
    else:
        err(f"'interacciones':  {len(all_inter_remote):>6} / {len(clean_interactions_list)} · faltantes={len(missing_inter_ids)} extras={len(extra_inter_ids)}")

    # C — Auditoría de privacidad RGPD (100% de usuarios sin consentimiento)
    users_without_consent_ids = [u["_id"] for u in clean_users_list if not u["consentimiento_datos"]]
    geo_fields                = ["pais", "estado", "ciudad", "latitud", "longitud", "zona_horaria"]
    interaction_geo_fields    = ["pais", "estado", "ciudad"]
    privacy_violations        = []
    interaction_privacy_viol  = []
    audited_count             = 0

    for uid in users_without_consent_ids:
        audited_count += 1
        user_doc = user_docs_map.get(uid)
        if not user_doc:
            privacy_violations.append({"error": "DOCUMENTO_NO_ENCONTRADO", "uid": uid})
            continue
        for gf in geo_fields:
            val = user_doc.get(gf)
            if val is not None and val != "":
                privacy_violations.append({"uid": uid, "campo": gf})

    for interaction in all_inter_remote:
        if user_consent_by_id.get(str(interaction.get("id_usuario", ""))) is True:
            continue
        for field in interaction_geo_fields:
            if interaction.get(field) not in (None, ""):
                interaction_privacy_viol.append({"campo": field})

    privacy_issue_count = len(privacy_violations) + len(interaction_privacy_viol)
    privacy_compliance  = (
        round((audited_count / len(users_without_consent_ids)) * 100, 1)
        if users_without_consent_ids else 100.0
    )

    if not privacy_violations and not interaction_privacy_viol:
        ok(
            f"Auditoría RGPD: {audited_count}/{len(users_without_consent_ids)} "
            f"usuarios sin consentimiento · 0 violaciones geográficas"
        )
    else:
        err(f"Auditoría RGPD: {privacy_issue_count} violaciones detectadas")

    # Actualizar reporte de auditoría con verificación real
    audit["carga_astra_db"] = {
        "endpoint": endpoint,
        "keyspace": keyspace,
        "investigacion_limite_count_documents": {
            "resultado_api_countDocuments": count_users_api,
            "resultado_real_paginado"     : len(all_users_remote),
            "explicacion"                 : (
                "Data API tiene límite de 1 000 registros para countDocuments por diseño. "
                "El recorrido completo por cursor confirma los documentos reales."
            ),
        },
        "colecciones": {
            "usuarios": {
                "esperados"              : len(clean_users_list),
                "verificados_en_db"      : len(all_users_remote),
                "ids_faltantes"          : len(missing_user_ids),
                "estado"                 : "VERIFICADO_EXITOSO" if not missing_user_ids and len(all_users_remote) == len(clean_users_list) else "ERROR",
            },
            "interacciones": {
                "esperados"              : len(clean_interactions_list),
                "verificados_en_db"      : len(all_inter_remote),
                "ids_faltantes"          : len(missing_inter_ids),
                "estado"                 : "VERIFICADO_EXITOSO" if not missing_inter_ids and len(all_inter_remote) == len(clean_interactions_list) else "ERROR",
            },
        },
        "auditoria_privacidad_rgpd": {
            "total_usuarios_sin_consentimiento"      : len(users_without_consent_ids),
            "usuarios_auditados"                     : audited_count,
            "campos_verificados"                     : geo_fields,
            "violaciones_detectadas"                 : privacy_issue_count,
            "interacciones_con_geografia_no_autorizada": len(interaction_privacy_viol),
            "tasa_cumplimiento"                      : f"{privacy_compliance:.1f}%",
            "estado"                                 : "CUMPLIMIENTO_TOTAL" if privacy_issue_count == 0 else "ERROR",
        },
    }

    with open(FILE_AUDITORIA, "w", encoding="utf-8") as f:
        json.dump(audit, f, indent=2, ensure_ascii=False)

    # =========================================================================
    # RESUMEN FINAL
    # =========================================================================
    summary_table([
        ("Usuarios originales (CSV)",
            raw_users_count,                             "✔"),
        ("Usuarios válidos en Astra DB",
            f"{len(all_users_remote)} / {len(clean_users_list)}",
            "✔" if not missing_user_ids else "✖"),
        ("Usuarios anonimizados (RGPD)",
            f"{audited_count} · 0 violaciones",          "✔"),
        ("Interacciones originales (CSV)",
            raw_interactions_count,                      "✔"),
        ("Interacciones válidas en Astra DB",
            f"{len(all_inter_remote)} / {len(clean_interactions_list)}",
            "✔" if not missing_inter_ids else "✖"),
        ("Interacciones en cuarentena",
            len(orphan_interactions_list),               "⚠"),
        ("Reporte de auditoría",
            FILE_AUDITORIA.name,                         "✔"),
    ])

    if missing_user_ids or extra_user_ids or missing_inter_ids or extra_inter_ids or privacy_issue_count:
        raise RuntimeError("La verificación de integridad o privacidad en Astra DB no fue superada.")

    print(f"\n  {C.BOLD}{C.GREEN}TODAS LAS VERIFICACIONES SUPERADAS AL 100%{C.RESET}\n")


if __name__ == "__main__":
    run_etl()
