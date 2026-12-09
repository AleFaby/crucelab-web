import json
import os
import time
from pathlib import Path
import requests
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
APP_NAME = os.getenv("APP_NAME", "CruceLab")
DATA_FILE = Path(__file__).parent / "interacciones_demo.json"

if not TOKEN:
    raise RuntimeError("Falta TELEGRAM_BOT_TOKEN en ~/app-citas/.env")

API_URL = f"https://api.telegram.org/bot{TOKEN}"

PERFILES_DEMO = [
    {"id": "valeria", "titulo": "Valeria, 38", "bio": "Café, lectura y caminatas tranqui. Charlas sin vueltas."},
    {"id": "martin", "titulo": "Martín, 41", "bio": "Guitarra, asados y planes simples. Buscando buena onda."},
    {"id": "camila", "titulo": "Camila, 35", "bio": "Mate, fotografía y tardes al aire libre."},
]

TITULOS_POR_ID = {p["id"]: p["titulo"] for p in PERFILES_DEMO}


def cargar_interacciones() -> list:
    if not DATA_FILE.exists():
        return []
    try:
        datos = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        return datos if isinstance(datos, list) else []
    except Exception:
        return []


def guardar_interaccion(user_id: int, perfil_id: str, accion: str):
    datos = cargar_interacciones()
    datos.append({
        "user_id": user_id,
        "perfil_id": perfil_id,
        "accion": accion,
        "ts": int(time.time()),
    })
    DATA_FILE.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")


def obtener_likes_usuario(user_id: int) -> list:
    datos = cargar_interacciones()
    # Mantenemos el último estado por perfil para ese usuario
    estado_por_perfil = {}
    for item in datos:
        if item.get("user_id") == user_id and item.get("perfil_id"):
            estado_por_perfil[item["perfil_id"]] = item.get("accion")

    likes = []
    for perfil_id, accion in estado_por_perfil.items():
        if accion == "like":
            likes.append(TITULOS_POR_ID.get(perfil_id, perfil_id))
    return likes


def enviar_mensaje(chat_id: int, texto: str, botones: list | None = None):
    payload = {"chat_id": chat_id, "text": texto}
    if botones:
        payload["reply_markup"] = {"inline_keyboard": botones}
    try:
        requests.post(f"{API_URL}/sendMessage", json=payload, timeout=15)
    except requests.RequestException as exc:
        print(f"Error enviando mensaje a {chat_id}: {exc}")


def responder_callback(callback_query_id: str, texto_corto: str = "Listo"):
    try:
        requests.post(
            f"{API_URL}/answerCallbackQuery",
            json={"callback_query_id": callback_query_id, "text": texto_corto},
            timeout=10,
        )
    except requests.RequestException:
        pass


def enviar_tarjeta(chat_id: int, indice: int):
    if indice >= len(PERFILES_DEMO):
        enviar_mensaje(
            chat_id,
            f"Por ahora no hay más perfiles demo en {APP_NAME}.\n"
            "Escribí /explorar para volver a verlos, /likes para ver tus me gusta o /perfil para revisar tu ficha.",
        )
        return

    p = PERFILES_DEMO[indice]
    siguiente = indice + 1
    botones = [[
        {"text": "💚 Me gusta", "callback_data": f"like:{p['id']}:{siguiente}"},
        {"text": "⏭ Pasar", "callback_data": f"pass:{p['id']}:{siguiente}"},
    ]]
    enviar_mensaje(
        chat_id,
        f"✨ {p['titulo']}\n{p['bio']}",
        botones=botones,
    )


def manejar_actualizacion(update: dict):
    if "callback_query" in update:
        cb = update["callback_query"]
        cb_id = cb["id"]
        user_id = cb["from"]["id"]
        chat_id = cb["message"]["chat"]["id"]
        data = (cb.get("data") or "").split(":")

        if len(data) == 3:
            accion, perfil_id, sig_str = data
            guardar_interaccion(user_id, perfil_id, accion)
            aviso = "Te gustó el perfil 💚" if accion == "like" else "Pasaste al siguiente ⏭"
            responder_callback(cb_id, aviso)
            enviar_mensaje(chat_id, f"{aviso} ({perfil_id}).")
            enviar_tarjeta(chat_id, int(sig_str))
        return

    msg = update.get("message")
    if not msg:
        return

    chat_id = msg["chat"]["id"]
    user_id = msg.get("from", {}).get("id", chat_id)
    nombre = msg.get("from", {}).get("first_name", "ahí")
    texto = (msg.get("text") or "").strip()

    if texto.startswith("/start"):
        enviar_mensaje(
            chat_id,
            f"¡Hola {nombre}! Bienvenido a {APP_NAME} ⚡\n\n"
            "Espacio experimental de encuentros en español.\n"
            "Probá con:\n"
            "• /explorar — ver tarjetas interactivas\n"
            "• /likes — ver tus me gusta guardados\n"
            "• /perfil — ver tu estado inicial\n"
            "• /ayuda — cómo arrancar",
        )
    elif texto.startswith("/explorar"):
        enviar_tarjeta(chat_id, 0)
    elif texto.startswith("/likes"):
        likes = obtener_likes_usuario(user_id)
        if not likes:
            enviar_mensaje(chat_id, "Todavía no diste 'Me gusta' a ningún perfil. Probá con /explorar.")
        else:
            listado = "\n".join([f"• 💚 {titulo}" for titulo in likes])
            enviar_mensaje(chat_id, f"Tus me gusta en {APP_NAME}:\n\n{listado}")
    elif texto.startswith("/perfil"):
        enviar_mensaje(
            chat_id,
            f"Perfil en {APP_NAME}:\n"
            f"Nombre: {nombre}\n"
            "Estado: Modo prueba activo.",
        )
    elif texto.startswith("/ayuda"):
        enviar_mensaje(
            chat_id,
            f"{APP_NAME} está en etapa de prueba.\n"
            "Usá /explorar para probar tarjetas, /likes para ver tus me gusta o /perfil para revisar tu ficha.",
        )
    else:
        enviar_mensaje(
            chat_id,
            f"Recibí tu mensaje en {APP_NAME}. Escribí /explorar para ver tarjetas o /likes para tus me gusta.",
        )


def correr_bot():
    offset = None
    print(f"{APP_NAME} bot iniciado...")
    while True:
        try:
            params = {"timeout": 30}
            if offset is not None:
                params["offset"] = offset

            resp = requests.get(f"{API_URL}/getUpdates", params=params, timeout=40)
            data = resp.json()

            if data.get("ok"):
                for upd in data.get("result", []):
                    offset = upd["update_id"] + 1
                    manejar_actualizacion(upd)
            else:
                print("Respuesta no ok de Telegram:", data)
                time.sleep(3)
        except KeyboardInterrupt:
            print("\nBot detenido manualmente.")
            break
        except Exception as exc:
            print(f"Error en polling: {exc}")
            time.sleep(3)


if __name__ == "__main__":
    correr_bot()
