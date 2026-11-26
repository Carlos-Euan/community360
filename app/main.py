from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import HTTPConnection
from starlette.websockets import WebSocketDisconnect

from app.analytics import build_analytics, filter_interactions, filter_users
from app.astra import AstraAPIError, AstraDBClient
from app.config import BASE_DIR, Settings
from app.privacy import redact_geography
from app.realtime import ConnectionManager
from app.schemas import InteractionCreate, InteractionUpdate, LoginInput
from app.security import create_access_token, hash_password, verify_access_token, verify_password

LOGGER = logging.getLogger(__name__)
APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
AUDIT_FILE = BASE_DIR / "reports" / "reporte_auditoria.json"


def _to_iso_utc(value: Any) -> Any:
    if hasattr(value, "astimezone"):
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return value


def _interaction_document(model: InteractionCreate | InteractionUpdate) -> dict[str, Any]:
    document = model.model_dump(exclude_unset=isinstance(model, InteractionUpdate))
    if "timestamp" in document:
        document["timestamp"] = _to_iso_utc(document["timestamp"])
    return document


def _astra_error(exc: AstraAPIError, operation: str) -> HTTPException:
    LOGGER.warning("Astra DB operation failed: %s (status=%s)", operation, exc.status_code)
    return HTTPException(status_code=502, detail="No fue posible completar la operación en la base de datos.")


def _consent_by_user(client: AstraDBClient) -> dict[str, bool]:
    users = client.fetch_all_documents(
        "usuarios",
        projection={"_id": 1, "id_usuario": 1, "consentimiento_datos": 1},
    )
    return {
        str(user.get("_id", user.get("id_usuario", ""))): user.get("consentimiento_datos") is True
        for user in users
    }


def _sanitize_users(users: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        redact_geography(user, user.get("consentimiento_datos") is True)
        for user in users
    ]


def _load_audit_report(keyspace: str) -> dict[str, Any]:
    if not AUDIT_FILE.exists():
        return {"keyspace": keyspace, "disponible": False}
    try:
        with open(AUDIT_FILE, encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"keyspace": keyspace, "disponible": False}

    # Nunca exponer el endpoint privado de Astra DB al frontend
    if isinstance(report.get("carga_astra_db"), dict):
        report["carga_astra_db"].pop("endpoint", None)
    return report


def _extract_bearer_token(conn: HTTPConnection) -> str:
    auth = conn.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _require_user(request: Request) -> dict[str, str]:
    user = request.session.get("user")
    if isinstance(user, dict) and user.get("id"):
        return user
    token = _extract_bearer_token(request)
    token_user = verify_access_token(token, request.app.state.settings.session_secret)
    if token_user:
        return token_user
    raise HTTPException(status_code=401, detail="Autenticación requerida.")


def _require_admin(user: dict[str, str] = Depends(_require_user)) -> dict[str, str]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Se requiere rol de administrador.")
    return user


def create_app(
    settings: Settings | None = None,
    astra_client: AstraDBClient | None = None,
) -> FastAPI:
    app_settings = settings or Settings.from_env()
    app_settings.validate()
    app = FastAPI(title="COMMUNITY 360")
    app.state.settings = app_settings
    app.state.astra = astra_client or AstraDBClient(
        app_settings.astra_endpoint,
        app_settings.astra_token,
        app_settings.astra_keyspace,
    )
    app.state.connections = ConnectionManager()
    app.add_middleware(
        SessionMiddleware,
        secret_key=app_settings.session_secret,
        session_cookie="community360_session",
        max_age=8 * 60 * 60,
        same_site="lax",
        https_only=app_settings.session_cookie_secure,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self' ws: wss:; img-src 'self' data:; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
        )
        return response

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")

    @app.get("/", include_in_schema=False)
    def home(request: Request) -> Response:
        if not request.session.get("user"):
            return RedirectResponse("/login", status_code=303)
        return RedirectResponse("/dashboard", status_code=303)

    @app.get("/login", include_in_schema=False)
    def login_page(request: Request) -> Response:
        if request.session.get("user"):
            return RedirectResponse("/dashboard", status_code=303)
        return FileResponse(STATIC_DIR / "login.html", headers={"Cache-Control": "no-store"})

    @app.get("/dashboard", include_in_schema=False)
    def dashboard_page(request: Request) -> Response:
        user = request.session.get("user")
        if not isinstance(user, dict) or not user.get("id") or user.get("role") != "admin":
            if "text/html" in request.headers.get("accept", "").lower():
                return RedirectResponse("/login", status_code=303)
            raise HTTPException(status_code=401, detail="Autenticación de administrador requerida.")
        return FileResponse(STATIC_DIR / "dashboard_admin.html", headers={"Cache-Control": "no-store"})

    @app.post("/api/auth/login")
    def login(payload: LoginInput, request: Request) -> dict[str, str]:
        username = payload.username.strip().lower()
        try:
            account = request.app.state.astra.find_one(
                "auth_users",
                {"username": username},
                retries=1,
            )
        except AstraAPIError as exc:
            raise _astra_error(exc, "login") from exc

        if (
            not account
            or account.get("is_active") is not True
            or not verify_password(payload.password, str(account.get("password_hash", "")))
        ):
            raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos.")

        if str(account.get("role", "")) != "admin":
            raise HTTPException(status_code=403, detail="Acceso exclusivo para administradores autorizados.")

        request.session.clear()
        session_user = {
            "id": str(account.get("_id", "")),
            "username": username,
            "role": "admin",
        }
        request.session["user"] = session_user
        token = create_access_token(session_user, request.app.state.settings.session_secret)
        return {
            "username": username,
            "role": "admin",
            "access_token": token,
            "token_type": "bearer",
        }

    @app.post("/api/auth/logout", status_code=204)
    def logout(request: Request, user: dict[str, str] = Depends(_require_admin)) -> Response:
        request.session.clear()
        return Response(status_code=204)

    @app.get("/api/auth/me")
    def current_session(user: dict[str, str] = Depends(_require_admin)) -> dict[str, str]:
        return {"username": user["username"], "role": user["role"]}

    @app.get("/api/analytics")
    def analytics(
        request: Request,
        estatus: Optional[str] = Query(default=None),
        plataforma: Optional[str] = Query(default=None),
        especie: Optional[str] = Query(default=None),
        interes: Optional[str] = Query(default=None),
        rango_edad: Optional[str] = Query(default=None),
        pais: Optional[str] = Query(default=None),
        es_artista: Optional[bool] = Query(default=None),
        canal: Optional[str] = Query(default=None),
        tema: Optional[str] = Query(default=None),
        tipo: Optional[str] = Query(default=None),
        etiqueta: Optional[str] = Query(default=None),
        dispositivo: Optional[str] = Query(default=None),
        sentiment: Optional[str] = Query(default=None),
        month: Optional[str] = Query(default=None),
        weekday: Optional[int] = Query(default=None, ge=0, le=6),
        hour: Optional[int] = Query(default=None, ge=0, le=23),
        q: Optional[str] = Query(default=None),
        user: dict[str, str] = Depends(_require_admin),
    ) -> dict[str, Any]:
        try:
            users = _sanitize_users(
                request.app.state.astra.fetch_all_documents(
                    "usuarios",
                    projection={
                        "_id": 1,
                        "id_usuario": 1,
                        "alias": 1,
                        "estatus": 1,
                        "plataforma_principal": 1,
                        "especie_fursona": 1,
                        "rango_edad": 1,
                        "interes_principal": 1,
                        "pais": 1,
                        "estado": 1,
                        "ciudad": 1,
                        "es_artista": 1,
                        "mensajes_30d": 1,
                        "reacciones_30d": 1,
                        "eventos_asistidos": 1,
                        "comisiones_compradas": 1,
                        "sentimiento_promedio": 1,
                        "consentimiento_datos": 1,
                    },
                )
            )
            interactions = request.app.state.astra.fetch_all_documents(
                "interacciones",
                projection={
                    "_id": 1,
                    "id_interaccion": 1,
                    "id_usuario": 1,
                    "timestamp": 1,
                    "canal": 1,
                    "tipo": 1,
                    "tema": 1,
                    "texto": 1,
                    "etiquetas": 1,
                    "dispositivo": 1,
                    "idioma": 1,
                    "longitud_texto": 1,
                    "reacciones_recibidas": 1,
                    "sentimiento": 1,
                    "pais": 1,
                    "estado": 1,
                    "ciudad": 1,
                },
            )
            consents = {
                str(record.get("_id", record.get("id_usuario", ""))):
                    record.get("consentimiento_datos") is True
                for record in users
            }
            safe_interactions = [
                redact_geography(record, consents.get(str(record.get("id_usuario", ""))))
                for record in interactions
            ]
            filtered_users = filter_users(
                users,
                q=q,
                estatus=estatus,
                plataforma=plataforma,
                especie=especie,
                interes=interes,
                rango_edad=rango_edad,
                pais=pais,
                es_artista=es_artista,
            )
            filtered_interactions = filter_interactions(
                safe_interactions,
                q=q,
                canal=canal,
                tema=tema,
                tipo=tipo,
                etiqueta=etiqueta,
                dispositivo=dispositivo,
                sentiment=sentiment,
                month=month,
                weekday=weekday,
                hour=hour,
            )
            return build_analytics(filtered_users, filtered_interactions)
        except AstraAPIError as exc:
            raise _astra_error(exc, "analytics") from exc
        except ValueError as exc:
            LOGGER.warning("Stored analytics data is invalid: %s", exc)
            raise HTTPException(status_code=502, detail="Los datos de análisis almacenados no son válidos.") from exc

    @app.get("/api/dashboard/overview")
    def dashboard_overview(
        request: Request,
        user: dict[str, str] = Depends(_require_admin),
    ) -> dict[str, Any]:
        """Carga integral en una sola consulta a Astra DB para render e interacción instantánea."""
        try:
            raw_users = request.app.state.astra.fetch_all_documents("usuarios")
            raw_interactions = request.app.state.astra.fetch_all_documents("interacciones")
            users = _sanitize_users(raw_users)
            consents = {
                str(record.get("_id", record.get("id_usuario", ""))):
                    record.get("consentimiento_datos") is True
                for record in users
            }
            safe_interactions = [
                redact_geography(record, consents.get(str(record.get("id_usuario", ""))))
                for record in raw_interactions
            ]
            safe_interactions.sort(
                key=lambda item: str(item.get("timestamp", "")),
                reverse=True,
            )
            metrics = build_analytics(users, safe_interactions)
            audit = _load_audit_report(request.app.state.settings.astra_keyspace)
            return {
                "analytics": metrics,
                "users": users,
                "interactions": safe_interactions,
                "audit": audit,
            }
        except AstraAPIError as exc:
            raise _astra_error(exc, "dashboard_overview") from exc
        except ValueError as exc:
            LOGGER.warning("Stored overview data is invalid: %s", exc)
            raise HTTPException(status_code=502, detail="Los datos almacenados no son válidos.") from exc

    @app.get("/api/users")
    def list_users(
        request: Request,
        q: Optional[str] = Query(default=None),
        estatus: Optional[str] = Query(default=None),
        plataforma: Optional[str] = Query(default=None),
        especie: Optional[str] = Query(default=None),
        interes: Optional[str] = Query(default=None),
        rango_edad: Optional[str] = Query(default=None),
        pais: Optional[str] = Query(default=None),
        es_artista: Optional[bool] = Query(default=None),
        consent: Optional[bool] = Query(default=None),
        limit: int = Query(default=50, ge=1, le=1200),
        offset: int = Query(default=0, ge=0),
        user: dict[str, str] = Depends(_require_admin),
    ) -> dict[str, Any]:
        try:
            records = _sanitize_users(request.app.state.astra.fetch_all_documents("usuarios"))
        except AstraAPIError as exc:
            raise _astra_error(exc, "list_users") from exc
        filtered = filter_users(
            records,
            q=q,
            estatus=estatus,
            plataforma=plataforma,
            especie=especie,
            interes=interes,
            rango_edad=rango_edad,
            pais=pais,
            es_artista=es_artista,
            consent=consent,
        )
        filtered.sort(key=lambda item: str(item.get("id_usuario", "")))
        return {
            "items": filtered[offset : offset + limit],
            "total": len(filtered),
            "limit": limit,
            "offset": offset,
        }

    @app.get("/api/audit")
    def audit_summary(
        request: Request,
        user: dict[str, str] = Depends(_require_admin),
    ) -> dict[str, Any]:
        return _load_audit_report(request.app.state.settings.astra_keyspace)

    @app.get("/api/interactions")
    def list_interactions(
        request: Request,
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        q: Optional[str] = Query(default=None),
        canal: Optional[str] = Query(default=None),
        tema: Optional[str] = Query(default=None),
        tipo: Optional[str] = Query(default=None),
        etiqueta: Optional[str] = Query(default=None),
        dispositivo: Optional[str] = Query(default=None),
        sentiment: Optional[str] = Query(default=None),
        month: Optional[str] = Query(default=None),
        weekday: Optional[int] = Query(default=None, ge=0, le=6),
        hour: Optional[int] = Query(default=None, ge=0, le=23),
        id_usuario: Optional[str] = Query(default=None),
        user: dict[str, str] = Depends(_require_admin),
    ) -> dict[str, Any]:
        try:
            records = request.app.state.astra.fetch_all_documents("interacciones")
            consents = _consent_by_user(request.app.state.astra)
        except AstraAPIError as exc:
            raise _astra_error(exc, "list_interactions") from exc
        safe_records = [
            redact_geography(item, consents.get(str(item.get("id_usuario", ""))))
            for item in records
        ]
        filtered = filter_interactions(
            safe_records,
            q=q,
            canal=canal,
            tema=tema,
            tipo=tipo,
            etiqueta=etiqueta,
            dispositivo=dispositivo,
            sentiment=sentiment,
            month=month,
            weekday=weekday,
            hour=hour,
            id_usuario=id_usuario,
        )
        filtered.sort(key=lambda item: str(item.get("timestamp", "")), reverse=True)
        return {
            "items": filtered[offset : offset + limit],
            "total": len(filtered),
            "limit": limit,
            "offset": offset,
        }

    @app.get("/api/interactions/{interaction_id}")
    def get_interaction(
        interaction_id: str,
        request: Request,
        user: dict[str, str] = Depends(_require_admin),
    ) -> dict[str, Any]:
        client: AstraDBClient = request.app.state.astra
        try:
            record = client.find_one("interacciones", {"_id": interaction_id}, retries=1)
            if not record:
                raise HTTPException(status_code=404, detail="Interacción no encontrada.")
            user_record = client.find_one(
                "usuarios",
                {"_id": str(record.get("id_usuario", ""))},
                retries=1,
            )
        except AstraAPIError as exc:
            raise _astra_error(exc, "get_interaction") from exc
        consent = user_record.get("consentimiento_datos") is True if user_record else False
        return redact_geography(record, consent)

    @app.post("/api/interactions", status_code=201)
    async def create_interaction(
        payload: InteractionCreate,
        request: Request,
        user: dict[str, str] = Depends(_require_admin),
    ) -> dict[str, Any]:
        client: AstraDBClient = request.app.state.astra
        try:
            user_record = client.find_one("usuarios", {"_id": payload.id_usuario}, retries=1)
            if not user_record:
                raise HTTPException(status_code=422, detail="id_usuario no existe.")
            consent = user_record.get("consentimiento_datos") is True
            document = _interaction_document(payload)
            document["id_interaccion"] = str(uuid4())
            document["_id"] = document["id_interaccion"]
            document = redact_geography(document, consent)
            result = client.insert_one("interacciones", document)
            status = result.get("status", {})
            inserted_ids = status.get("insertedIds")
            if not status.get("insertedId") and not (
                isinstance(inserted_ids, list) and document["_id"] in inserted_ids
            ):
                raise AstraAPIError("Astra DB no confirmó la nueva interacción.")
        except AstraAPIError as exc:
            raise _astra_error(exc, "create_interaction") from exc

        safe_created = redact_geography(document, consent)
        await request.app.state.connections.broadcast(
            {
                "type": "interaction.created",
                "id": document["id_interaccion"],
                "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "interaction": safe_created,
            }
        )
        return safe_created

    @app.patch("/api/interactions/{interaction_id}")
    @app.put("/api/interactions/{interaction_id}")
    async def update_interaction(
        interaction_id: str,
        payload: InteractionUpdate,
        request: Request,
        user: dict[str, str] = Depends(_require_admin),
    ) -> dict[str, Any]:
        client: AstraDBClient = request.app.state.astra
        updates = _interaction_document(payload)
        if not updates:
            raise HTTPException(status_code=422, detail="Debe enviar al menos un campo para actualizar.")
        if "id_usuario" in updates and not updates["id_usuario"]:
            raise HTTPException(status_code=422, detail="id_usuario no puede estar vacío.")
        try:
            existing = client.find_one("interacciones", {"_id": interaction_id}, retries=1)
            if not existing:
                raise HTTPException(status_code=404, detail="Interacción no encontrada.")
            merged = {**existing, **updates}
            user_record = client.find_one("usuarios", {"_id": merged["id_usuario"]}, retries=1)
            if not user_record:
                raise HTTPException(status_code=422, detail="id_usuario no existe.")
            consent = user_record.get("consentimiento_datos") is True
            merged = redact_geography(merged, consent)
            editable_fields = set(InteractionCreate.model_fields) - {"id_usuario"}
            update_fields = {
                field: merged.get(field)
                for field in editable_fields
                if field in merged
            }
            update_fields["id_usuario"] = merged["id_usuario"]
            result = client.update_one(
                "interacciones",
                {"_id": interaction_id},
                {"$set": update_fields},
            )
            if result.get("status", {}).get("matchedCount") != 1:
                raise HTTPException(status_code=404, detail="Interacción no encontrada.")
        except AstraAPIError as exc:
            raise _astra_error(exc, "update_interaction") from exc

        safe_updated = redact_geography(merged, consent)
        await request.app.state.connections.broadcast(
            {
                "type": "interaction.updated",
                "id": interaction_id,
                "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "interaction": safe_updated,
            }
        )
        return safe_updated

    @app.delete("/api/interactions/{interaction_id}", status_code=204)
    async def delete_interaction(
        interaction_id: str,
        request: Request,
        user: dict[str, str] = Depends(_require_admin),
    ) -> Response:
        client: AstraDBClient = request.app.state.astra
        try:
            existing = client.find_one("interacciones", {"_id": interaction_id}, retries=1)
            if not existing:
                raise HTTPException(status_code=404, detail="Interacción no encontrada.")
            result = client.delete_one("interacciones", {"_id": interaction_id})
            if result.get("status", {}).get("deletedCount") != 1:
                raise HTTPException(status_code=404, detail="Interacción no encontrada.")
        except AstraAPIError as exc:
            raise _astra_error(exc, "delete_interaction") from exc

        await request.app.state.connections.broadcast(
            {
                "type": "interaction.deleted",
                "id": interaction_id,
                "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
        )
        return Response(status_code=204)

    @app.websocket("/ws")
    async def websocket_updates(websocket: WebSocket) -> None:
        token = websocket.query_params.get("token", "").strip() or _extract_bearer_token(websocket)
        token_user = verify_access_token(token, websocket.app.state.settings.session_secret)
        if token_user:
            ws_user = token_user
        else:
            origin = websocket.headers.get("origin")
            if origin and urlparse(origin).netloc != websocket.headers.get("host"):
                await websocket.close(code=4403)
                return
            session_user = websocket.session.get("user")
            if not isinstance(session_user, dict) or not session_user.get("id") or session_user.get("role") != "admin":
                await websocket.close(code=4401)
                return
            ws_user = session_user

        manager: ConnectionManager = websocket.app.state.connections
        await manager.connect(websocket)
        await websocket.send_json(
            {
                "type": "ws.connected",
                "user": ws_user.get("username", ""),
                "role": "admin",
                "connections": manager.count,
                "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
        )
        try:
            while True:
                msg = await websocket.receive_text()
                if msg.strip().lower() != "keepalive":
                    await websocket.send_json(
                        {
                            "type": "ws.pong",
                            "echo": msg,
                            "connections": manager.count,
                            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                        }
                    )
        except WebSocketDisconnect:
            pass
        finally:
            manager.disconnect(websocket)

    return app


app = create_app()
