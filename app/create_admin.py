from __future__ import annotations

import getpass
from datetime import datetime, timezone

from app.astra import AstraAPIError, AstraDBClient
from app.config import Settings
from app.security import MIN_PASSWORD_LENGTH, hash_password


def main() -> None:
    settings = Settings.from_env()
    client = AstraDBClient(
        settings.astra_endpoint,
        settings.astra_token,
        settings.astra_keyspace,
    )
    username = input("Usuario administrador: ").strip().lower()
    if not username or len(username) > 120:
        raise SystemExit("El usuario debe tener entre 1 y 120 caracteres.")
    password = getpass.getpass(f"Contraseña (mínimo {MIN_PASSWORD_LENGTH} caracteres): ")
    confirmation = getpass.getpass("Confirma la contraseña: ")
    if password != confirmation:
        raise SystemExit("Las contraseñas no coinciden.")

    client.create_collection("auth_users")
    try:
        existing = client.find_one("auth_users", {"username": username})
        if existing:
            raise SystemExit("Ese usuario ya existe.")
        client.insert_one(
            "auth_users",
            {
                "_id": username,
                "username": username,
                "password_hash": hash_password(password),
                "role": "admin",
                "is_active": True,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    except AstraAPIError as exc:
        raise SystemExit("No se pudo crear el usuario en Astra DB.") from exc
    print("Cuenta administradora creada. No se almacenó la contraseña en texto plano.")


if __name__ == "__main__":
    main()
