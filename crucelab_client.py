import os
import requests

CRUCELAB_API_URL = os.environ.get("CRUCELAB_API_URL", "http://127.0.0.1:8080").rstrip("/")
BOT_API_SECRET = os.environ.get("BOT_API_SECRET", "crucelab-bot-secret-change-me")
ADMIN_TELEGRAM_ID = os.environ.get("ADMIN_TELEGRAM_ID", "").strip()

HEADERS = {"X-Bot-Secret": BOT_API_SECRET, "Content-Type": "application/json"}


def verificar_en_crucelab(codigo: str, telegram_id: int | str, auto_aprobar: bool = False) -> dict:
    r = requests.post(
        f"{CRUCELAB_API_URL}/api/bot/verificar",
        headers=HEADERS,
        json={
            "codigo": codigo.strip(),
            "telegram_id": str(telegram_id),
            "auto_aprobar": auto_aprobar,
        },
        timeout=10,
    )
    return r.json()


def listar_pendientes_crucelab() -> dict:
    r = requests.get(f"{CRUCELAB_API_URL}/api/bot/pendientes", headers=HEADERS, timeout=10)
    return r.json()


def moderar_crucelab(usuario_id: int, accion: str) -> dict:
    r = requests.post(
        f"{CRUCELAB_API_URL}/api/bot/moderar",
        headers=HEADERS,
        json={"usuario_id": usuario_id, "accion": accion},
        timeout=10,
    )
    return r.json()
