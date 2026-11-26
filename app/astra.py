from __future__ import annotations

import threading
import time
from typing import Any, Optional
from urllib.parse import quote

import requests


class AstraAPIError(RuntimeError):
    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class AstraDBClient:
    def __init__(self, endpoint: str, token: str, keyspace: str, timeout: int = 20):
        self.base_url = f"{endpoint.rstrip('/')}/api/json/v1/{quote(keyspace, safe='')}"
        self.headers = {"Token": token, "Content-Type": "application/json"}
        self.timeout = timeout
        self._thread_local = threading.local()

    def _session(self) -> requests.Session:
        session = getattr(self._thread_local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update(self.headers)
            self._thread_local.session = session
        return session

    def _post(self, path: str, payload: dict[str, Any], retries: int = 1) -> dict[str, Any]:
        collection = path.strip("/")
        url = f"{self.base_url}/{quote(collection, safe='')}" if collection else self.base_url

        for attempt in range(1, retries + 1):
            try:
                response = self._session().post(
                    url,
                    json=payload,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                if attempt < retries:
                    time.sleep(attempt)
                    continue
                raise AstraAPIError("No fue posible conectar con Astra DB.") from exc

            if response.status_code == 409 and "createCollection" in payload:
                return response.json()
            if (response.status_code == 429 or response.status_code >= 500) and attempt < retries:
                time.sleep(attempt)
                continue
            if not 200 <= response.status_code < 300:
                raise AstraAPIError(
                    "Astra DB rechazó la operación.",
                    status_code=response.status_code,
                )

            try:
                result = response.json()
            except ValueError as exc:
                raise AstraAPIError("Astra DB devolvió una respuesta JSON inválida.") from exc

            if not isinstance(result, dict):
                raise AstraAPIError("Astra DB devolvió una respuesta inesperada.")
            if result.get("errors"):
                raise AstraAPIError("Astra DB informó un error en la operación.")
            return result

        raise AstraAPIError("Astra DB agotó los reintentos de la operación.")

    def list_collections(self) -> list[str]:
        result = self._post("", {"findCollections": {}})
        collections = result.get("status", {}).get("collections")
        if not isinstance(collections, list):
            raise AstraAPIError("Astra DB no devolvió la lista de colecciones.")
        return [name for name in collections if isinstance(name, str)]

    def create_collection(self, name: str) -> None:
        if name not in self.list_collections():
            self._post("", {"createCollection": {"name": name}}, retries=1)

    def truncate_collection(self, collection_name: str) -> None:
        self._post(collection_name, {"deleteMany": {"filter": {}}}, retries=1)

    def insert_batch(
        self,
        collection_name: str,
        documents: list[dict[str, Any]],
        batch_size: int = 25,
    ) -> int:
        total = len(documents)
        inserted = 0
        if batch_size < 1:
            raise ValueError("batch_size debe ser mayor que cero.")
        BAR_WIDTH = 32
        GREEN  = "\033[92m"
        GRAY   = "\033[90m"
        BOLD   = "\033[1m"
        RESET  = "\033[0m"
        print(f"  {GRAY}→{RESET}  Insertando {BOLD}{total}{RESET} docs en '{collection_name}' · lotes de {batch_size}")
        for start in range(0, total, batch_size):
            result = self._post(
                collection_name,
                {"insertMany": {"documents": documents[start : start + batch_size]}},
                retries=1,
            )
            status = result.get("status", {})
            inserted_ids = status.get("insertedIds")
            if isinstance(inserted_ids, (list, dict)):
                inserted += len(inserted_ids)
            elif isinstance(status.get("insertedCount"), int):
                inserted += status["insertedCount"]
            else:
                raise AstraAPIError("Astra DB no confirmó los documentos insertados.")
            processed  = min(start + batch_size, total)
            pct        = (processed / total) if total else 1.0
            filled     = int(BAR_WIDTH * pct)
            bar        = f"{'█' * filled}{'░' * (BAR_WIDTH - filled)}"
            pct_str    = f"{pct * 100:5.1f}%"
            print(
                f"     {GREEN}[{bar}]{RESET} {pct_str}  {GRAY}{processed}/{total}{RESET}  ",
                end="\r",
            )
        if total:
            print()  # nueva línea al terminar
        if inserted != total:
            raise AstraAPIError(
                f"Astra DB confirmó {inserted} de {total} documentos insertados."
            )
        print(f"  \033[92m✔\033[0m  '{collection_name}'  →  {BOLD}{inserted}{RESET} documentos confirmados")
        return inserted

    def insert_one(self, collection_name: str, document: dict[str, Any]) -> dict[str, Any]:
        return self._post(
            collection_name,
            {"insertOne": {"document": document}},
            retries=1,
        )

    def update_one(
        self,
        collection_name: str,
        filter_dict: dict[str, Any],
        update: dict[str, Any],
        upsert: bool = False,
    ) -> dict[str, Any]:
        operation: dict[str, Any] = {"filter": filter_dict, "update": update}
        if upsert:
            operation["options"] = {"upsert": True}
        return self._post(collection_name, {"updateOne": operation}, retries=1)

    def delete_one(self, collection_name: str, filter_dict: dict[str, Any]) -> dict[str, Any]:
        return self._post(
            collection_name,
            {"deleteOne": {"filter": filter_dict}},
            retries=1,
        )

    def count_documents(self, collection_name: str) -> int:
        result = self._post(collection_name, {"countDocuments": {}}, retries=1)
        count = result.get("status", {}).get("count")
        if not isinstance(count, int):
            raise AstraAPIError("Astra DB no devolvió un conteo válido.")
        return count

    def find_one(
        self,
        collection_name: str,
        filter_dict: dict[str, Any],
        retries: int = 1,
    ) -> Optional[dict[str, Any]]:
        result = self._post(
            collection_name,
            {"findOne": {"filter": filter_dict}},
            retries=retries,
        )
        document = result.get("data", {}).get("document")
        if document is not None and not isinstance(document, dict):
            raise AstraAPIError("Astra DB devolvió un documento inválido.")
        return document

    def fetch_all_documents(
        self,
        collection_name: str,
        projection: Optional[dict[str, Any]] = None,
    ) -> list[dict[str, Any]]:
        documents: list[dict[str, Any]] = []
        page_state: Optional[str] = None

        while True:
            find: dict[str, Any] = {}
            if projection:
                find["projection"] = projection
            if page_state:
                find["options"] = {"pageState": page_state}
            result = self._post(collection_name, {"find": find}, retries=1)
            data = result.get("data", {})
            page = data.get("documents", [])
            if not isinstance(page, list) or any(not isinstance(doc, dict) for doc in page):
                raise AstraAPIError("Astra DB devolvió una página de documentos inválida.")
            documents.extend(page)

            next_page_state = data.get("nextPageState")
            if not next_page_state:
                return documents
            if next_page_state == page_state:
                raise AstraAPIError("Astra DB repitió el cursor de paginación.")
            if not isinstance(next_page_state, str):
                raise AstraAPIError("Astra DB devolvió un cursor de paginación inválido.")
            page_state = next_page_state
