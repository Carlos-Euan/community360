from __future__ import annotations

import unittest
from copy import deepcopy
from typing import Any, Optional

from fastapi.testclient import TestClient

from app.analytics import build_analytics, classify_sentiment, filter_interactions, filter_users
from app.config import Settings
from app.main import create_app
from app.privacy import redact_geography
from app.security import create_access_token, hash_password, verify_access_token, verify_password


class InMemoryAstraClient:
    """Doble de pruebas en memoria compatible con el contrato de AstraDBClient."""

    def __init__(self) -> None:
        self.collections: dict[str, dict[str, dict[str, Any]]] = {
            "usuarios": {
                "U000001": {
                    "_id": "U000001",
                    "id_usuario": "U000001",
                    "alias": "PixelZac83",
                    "estatus": "activo",
                    "plataforma_principal": "Discord",
                    "especie_fursona": "Zorro",
                    "interes_principal": "Arte digital",
                    "rango_edad": "18-24",
                    "es_artista": True,
                    "mensajes_30d": 10,
                    "reacciones_30d": 20,
                    "eventos_asistidos": 2,
                    "comisiones_compradas": 1,
                    "sentimiento_promedio": 0.6,
                    "consentimiento_datos": True,
                    "pais": "México",
                    "estado": "Yucatán",
                    "ciudad": "Mérida",
                    "latitud": 20.9,
                    "longitud": -89.6,
                    "zona_horaria": "America/Merida",
                },
                "U000004": {
                    "_id": "U000004",
                    "id_usuario": "U000004",
                    "alias": "AshNoConsent",
                    "estatus": "en_riesgo",
                    "plataforma_principal": "Telegram",
                    "especie_fursona": "Gato",
                    "interes_principal": "Videojuegos",
                    "rango_edad": "25-31",
                    "es_artista": False,
                    "mensajes_30d": 5,
                    "reacciones_30d": 8,
                    "eventos_asistidos": 0,
                    "comisiones_compradas": 0,
                    "sentimiento_promedio": -0.1,
                    "consentimiento_datos": False,
                    "pais": None,
                    "estado": None,
                    "ciudad": None,
                    "latitud": None,
                    "longitud": None,
                    "zona_horaria": None,
                },
            },
            "interacciones": {
                "I0001": {
                    "_id": "I0001",
                    "id_interaccion": "I0001",
                    "id_usuario": "U000001",
                    "timestamp": "2026-11-05T15:00:00Z",
                    "canal": "Discord",
                    "tipo": "mensaje",
                    "texto": "Excelente comunidad",
                    "tema": "arte_comisiones",
                    "sentimiento": 0.8,
                    "idioma": "es",
                    "pais": None,
                    "estado": None,
                    "ciudad": None,
                    "dispositivo": "Android",
                    "longitud_texto": 19,
                    "reacciones_recibidas": 4,
                    "etiquetas": ["arte", "evento"],
                }
            },
            "auth_users": {
                "admin": {
                    "_id": "admin",
                    "username": "admin",
                    "password_hash": hash_password("AdminPass123"),
                    "role": "admin",
                    "is_active": True,
                },
                "non_admin": {
                    "_id": "non_admin",
                    "username": "non_admin",
                    "password_hash": hash_password("GuestPass123"),
                    "role": "guest",
                    "is_active": True,
                },
            },
        }

    def create_collection(self, name: str) -> None:
        self.collections.setdefault(name, {})

    def find_one(self, collection_name: str, filter_dict: dict[str, Any], retries: int = 1) -> Optional[dict[str, Any]]:
        docs = self.collections.get(collection_name, {})
        for doc in docs.values():
            if all(doc.get(k) == v for k, v in filter_dict.items()):
                return deepcopy(doc)
        return None

    def fetch_all_documents(self, collection_name: str, projection: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
        return [deepcopy(doc) for doc in self.collections.get(collection_name, {}).values()]

    def insert_one(self, collection_name: str, document: dict[str, Any]) -> dict[str, Any]:
        doc_id = str(document["_id"])
        self.collections.setdefault(collection_name, {})[doc_id] = deepcopy(document)
        return {"status": {"insertedIds": [doc_id]}}

    def update_one(self, collection_name: str, filter_dict: dict[str, Any], update: dict[str, Any], upsert: bool = False) -> dict[str, Any]:
        docs = self.collections.get(collection_name, {})
        target_id = filter_dict.get("_id")
        if target_id not in docs:
            return {"status": {"matchedCount": 0, "modifiedCount": 0}}
        docs[target_id].update(deepcopy(update.get("$set", {})))
        return {"status": {"matchedCount": 1, "modifiedCount": 1}}

    def delete_one(self, collection_name: str, filter_dict: dict[str, Any]) -> dict[str, Any]:
        docs = self.collections.get(collection_name, {})
        target_id = filter_dict.get("_id")
        if target_id in docs:
            del docs[target_id]
            return {"status": {"deletedCount": 1}}
        return {"status": {"deletedCount": 0}}


class Community360Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(
            astra_endpoint="https://example-region.apps.astra.datastax.com",
            astra_token="AstraCS:test-token",
            astra_keyspace="community360",
            session_secret="super-secret-testing-key-with-at-least-32-chars",
            session_cookie_secure=False,
        )
        self.astra = InMemoryAstraClient()
        self.app = create_app(settings=self.settings, astra_client=self.astra)

    def test_privacy_redacts_geography_when_no_consent(self) -> None:
        sample = {
            "id_usuario": "U000004",
            "pais": "México",
            "estado": "CDMX",
            "ciudad": "Ciudad de México",
            "latitud": 19.43,
            "longitud": -99.13,
            "zona_horaria": "America/Mexico_City",
        }
        redacted = redact_geography(sample, False)
        for field in ("pais", "estado", "ciudad", "latitud", "longitud", "zona_horaria"):
            self.assertIsNone(redacted[field])

        kept = redact_geography(sample, True)
        self.assertEqual(kept["pais"], "México")

    def test_password_scrypt_and_token_roundtrip(self) -> None:
        hashed = hash_password("Password8")
        self.assertTrue(hashed.startswith("scrypt$"))
        self.assertTrue(verify_password("Password8", hashed))
        self.assertFalse(verify_password("WrongPass", hashed))
        with self.assertRaises(ValueError):
            hash_password("1234567")

        token = create_access_token({"id": "admin", "username": "admin", "role": "admin"}, self.settings.session_secret)
        decoded = verify_access_token(token, self.settings.session_secret)
        self.assertEqual(decoded, {"id": "admin", "username": "admin", "role": "admin"})
        self.assertIsNone(verify_access_token("invalid-token", self.settings.session_secret))

    def test_analytics_and_filters_are_mathematically_consistent(self) -> None:
        users = self.astra.fetch_all_documents("usuarios")
        inters = self.astra.fetch_all_documents("interacciones")
        metrics = build_analytics(users, inters)
        self.assertEqual(metrics["users"]["total"], 2)
        self.assertEqual(metrics["users"]["active"], 1)
        self.assertEqual(metrics["users"]["at_risk"], 1)
        self.assertEqual(metrics["users"]["consent"], {"authorized": 1, "redacted": 1})
        self.assertEqual(metrics["users"]["by_country"], [{"label": "México", "count": 1}])
        self.assertEqual(metrics["interactions"]["total"], 1)
        self.assertEqual(metrics["interactions"]["average_sentiment"], 0.8)
        self.assertEqual(classify_sentiment(0.8), "positivo")
        self.assertEqual(classify_sentiment(-0.5), "negativo")
        self.assertEqual(classify_sentiment(0.0), "neutral")
        self.assertEqual(len(filter_users(users, pais="México")), 1)
        self.assertEqual(len(filter_interactions(inters, dispositivo="Android")), 1)

    def test_rest_rbac_rgpd_and_websocket_lifecycle(self) -> None:
        with TestClient(self.app) as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(client.get("/api/analytics").status_code, 401)
            self.assertEqual(
                client.get("/dashboard", headers={"Accept": "text/html"}, follow_redirects=False).status_code,
                303,
            )

            # Non-admin login & removed registration route are rejected (admin-only system)
            self.assertEqual(
                client.post("/api/auth/login", json={"username": "non_admin", "password": "GuestPass123"}).status_code,
                403,
            )
            self.assertEqual(client.post("/api/auth/register", json={"username": "otro", "password": "Password123"}).status_code, 404)

            # Admin login returns token, sets session & sees unified executive admin dashboard
            r_adm = client.post("/api/auth/login", json={"username": "admin", "password": "AdminPass123"})
            self.assertEqual(r_adm.status_code, 200)
            admin_html = client.get("/dashboard").text
            self.assertIn("exec-body", admin_html)
            self.assertIn("exec-map-svg", admin_html)
            self.assertIn("exec-sentiment-donut", admin_html)
            self.assertNotIn("mag-body", admin_html)
            token = r_adm.json()["access_token"]

            with client.websocket_connect(f"/ws?token={token}") as ws:
                welcome = ws.receive_json()
                self.assertEqual(welcome["type"], "ws.connected")
                self.assertEqual(welcome["role"], "admin")

                # Invalid id_usuario -> 422
                r_422 = client.post(
                    "/api/interactions",
                    json={"id_usuario": "U_NO_EXISTE", "timestamp": "2026-11-26T12:00:00Z"},
                )
                self.assertEqual(r_422.status_code, 422)

                # Create on U000004 (no consent) + placeholder dash cleanup -> 201 + redacted geo + WS
                r_201 = client.post(
                    "/api/interactions",
                    json={
                        "id_usuario": "U000004",
                        "timestamp": "2026-11-26T12:00:00Z",
                        "canal": "Discord",
                        "tipo": "mensaje",
                        "tema": "-",
                        "pais": "México",
                        "ciudad": "Monterrey",
                        "sentimiento": 0.5,
                        "etiquetas": "arte|-|prueba",
                    },
                )
                self.assertEqual(r_201.status_code, 201)
                created = r_201.json()
                self.assertIsNone(created["pais"])
                self.assertIsNone(created["tema"])
                self.assertEqual(created["etiquetas"], ["arte", "prueba"])
                ws_ev1 = ws.receive_json()
                self.assertEqual(ws_ev1["type"], "interaction.created")

                cid = created["id_interaccion"]
                r_put = client.put(f"/api/interactions/{cid}", json={"reacciones_recibidas": 7, "texto": "—"})
                self.assertEqual(r_put.status_code, 200)
                self.assertIsNone(r_put.json()["texto"])
                self.assertEqual(ws.receive_json()["type"], "interaction.updated")

                self.assertEqual(client.delete(f"/api/interactions/{cid}").status_code, 204)
                self.assertEqual(ws.receive_json()["type"], "interaction.deleted")


if __name__ == "__main__":
    unittest.main()
