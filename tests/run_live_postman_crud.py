"""
Ejecutor automático de pruebas CRUD + WebSocket sobre el servidor en vivo,
leyendo directamente los 12 pasos definidos en docs/Community360_Postman_Collection.json.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Any

import httpx
import websockets

BASE_URL = "http://127.0.0.1:8000"
COLLECTION_PATH = Path(__file__).resolve().parents[1] / "docs" / "Community360_Postman_Collection.json"


def _render_vars(raw: str, variables: dict[str, str]) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: variables.get(m.group(1), m.group(0)), raw)


async def run_collection() -> None:
    collection = json.loads(COLLECTION_PATH.read_text(encoding="utf-8"))
    variables: dict[str, str] = {v["key"]: v["value"] for v in collection.get("variable", [])}
    variables["baseUrl"] = BASE_URL

    ws_conn = None
    ws_events: list[dict[str, Any]] = []

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            for item in collection["item"]:
                name = item["name"]
                req = item["request"]
                method = req["method"]
                url = _render_vars(req["url"], variables)
                headers = {
                    h["key"]: _render_vars(h["value"], variables)
                    for h in req.get("header", [])
                }
                body_str = req.get("body", {}).get("raw")
                json_body = json.loads(_render_vars(body_str, variables)) if body_str else None

                t0 = time.perf_counter()
                resp = await client.request(method, url, headers=headers, json=json_body)
                elapsed_ms = (time.perf_counter() - t0) * 1000

                payload = None
                if resp.content:
                    try:
                        payload = resp.json()
                    except ValueError:
                        payload = resp.text

                # Aserciones por paso + captura de eventos WebSocket en vivo
                ws_note = "—"
                if name.startswith("1. AUTH - Login"):
                    assert resp.status_code == 200, resp.text
                    variables["token"] = payload["access_token"]
                    ws_url = f"ws://127.0.0.1:8000/ws?token={variables['token']}"
                    ws_conn = await websockets.connect(ws_url)
                    welcome = json.loads(await asyncio.wait_for(ws_conn.recv(), timeout=5))
                    assert welcome["type"] == "ws.connected"
                    ws_note = f"WS conectado ({welcome['type']})"
                elif name.startswith("2. AUTH - Sesión"):
                    assert resp.status_code == 200 and payload["username"] == "admin"
                elif name.startswith("3. ANALYTICS"):
                    assert resp.status_code == 200 and payload["users"]["total"] >= 1068
                elif name.startswith("4. CREATE"):
                    assert resp.status_code == 201, resp.text
                    assert payload["pais"] is None and payload["ciudad"] is None
                    variables["last_interaction_id"] = payload["id_interaccion"]
                    ev = json.loads(await asyncio.wait_for(ws_conn.recv(), timeout=5))
                    assert ev["type"] == "interaction.created" and ev["id"] == payload["id_interaccion"]
                    assert ev["interaction"]["pais"] is None
                    ws_events.append(ev)
                    ws_note = f"{ev['type']} ({ev['id'][:8]}…)"
                elif name.startswith("5. READ - Consultar"):
                    assert resp.status_code == 200 and payload["id_interaccion"] == variables["last_interaction_id"]
                elif name.startswith("6. READ - Listar"):
                    assert resp.status_code == 200 and payload["total"] >= 208
                elif name.startswith("7. UPDATE (PATCH)"):
                    assert resp.status_code == 200 and payload["reacciones_recibidas"] == 14
                    ev = json.loads(await asyncio.wait_for(ws_conn.recv(), timeout=5))
                    assert ev["type"] == "interaction.updated" and ev["interaction"]["reacciones_recibidas"] == 14
                    ws_events.append(ev)
                    ws_note = f"{ev['type']} (reacciones=14)"
                elif name.startswith("8. UPDATE (PUT)"):
                    assert resp.status_code == 200 and payload["reacciones_recibidas"] == 20
                    ev = json.loads(await asyncio.wait_for(ws_conn.recv(), timeout=5))
                    assert ev["type"] == "interaction.updated" and ev["interaction"]["reacciones_recibidas"] == 20
                    ws_events.append(ev)
                    ws_note = f"{ev['type']} (reacciones=20)"
                elif name.startswith("9. DELETE"):
                    assert resp.status_code == 204
                    ev = json.loads(await asyncio.wait_for(ws_conn.recv(), timeout=5))
                    assert ev["type"] == "interaction.deleted" and ev["id"] == variables["last_interaction_id"]
                    ws_events.append(ev)
                    ws_note = f"{ev['type']} ({ev['id'][:8]}…)"
                elif name.startswith("10. VERIFY DELETE"):
                    assert resp.status_code == 404
                elif name.startswith("11. VALIDACIÓN 422"):
                    assert resp.status_code == 422
                elif name.startswith("12. PRIVACIDAD RGPD"):
                    assert resp.status_code == 200
                    u4 = payload["items"][0]
                    for gf in ("pais", "estado", "ciudad", "latitud", "longitud", "zona_horaria"):
                        assert u4[gf] is None, f"Campo no anonimizado: {gf}={u4[gf]}"

                print(f"[PASS] HTTP {resp.status_code} ({elapsed_ms:6.1f} ms) | WS: {ws_note:<34} | {name}")
    finally:
        if ws_conn is not None:
            await ws_conn.close()

    print(f"\nRESUMEN: 12/12 peticiones Postman CRUD aprobadas · {len(ws_events)} eventos WebSocket recibidos en tiempo real.")


if __name__ == "__main__":
    asyncio.run(run_collection())
