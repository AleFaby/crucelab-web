import hmac
import json
import os
import random
import sqlite3
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
DB_PATH = Path(os.environ.get("DB_PATH", str(BASE_DIR / "crucelab.db")))
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8080"))

BOT_USERNAME = os.environ.get("BOT_USERNAME", "").strip().lstrip("@")
BOT_API_SECRET = os.environ.get("BOT_API_SECRET", "crucelab-bot-secret-change-me")
ADMIN_TELEGRAM_ID = os.environ.get("ADMIN_TELEGRAM_ID", "").strip()
CODE_TTL_SECONDS = 900  # 15 minutos

PERFILES_INICIALES = [
    ("valeria", "Valeria, 38", "Café, lectura y caminatas tranqui. Charlas sin vueltas."),
    ("martin", "Martín, 41", "Guitarra, asados y planes simples. Buscando buena onda."),
    ("camila", "Camila, 35", "Mate, fotografía y tardes al aire libre."),
]


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS perfiles (
                id TEXT PRIMARY KEY,
                titulo TEXT NOT NULL,
                bio TEXT NOT NULL,
                es_demo INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS usuarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT NOT NULL,
                edad INTEGER NOT NULL,
                bio TEXT NOT NULL,
                contacto_ref TEXT NOT NULL,
                telegram_id TEXT,
                verificado INTEGER NOT NULL DEFAULT 0,
                aprobado INTEGER NOT NULL DEFAULT 0,
                estado TEXT NOT NULL DEFAULT 'pendiente',
                codigo_vinculo TEXT,
                codigo_expires_at INTEGER,
                created_at INTEGER NOT NULL,
                verified_at INTEGER
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS votos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                voter_key TEXT NOT NULL,
                perfil_id TEXT NOT NULL,
                accion TEXT NOT NULL,
                created_at INTEGER NOT NULL
            )
        """)

        now = int(time.time())
        for pid, titulo, bio in PERFILES_INICIALES:
            conn.execute(
                """
                INSERT OR IGNORE INTO perfiles (id, titulo, bio, es_demo, created_at)
                VALUES (?, ?, ?, 1, ?)
                """,
                (pid, titulo, bio, now),
            )
        conn.commit()


def sincronizar_perfil_activo(conn: sqlite3.Connection, usuario_row: sqlite3.Row):
    perfil_id = f"user-{usuario_row['id']}"
    if usuario_row["verificado"] == 1 and usuario_row["aprobado"] == 1 and usuario_row["estado"] == "activo":
        titulo = f"{usuario_row['nombre']}, {usuario_row['edad']}"
        conn.execute(
            """
            INSERT OR REPLACE INTO perfiles (id, titulo, bio, es_demo, created_at)
            VALUES (?, ?, ?, 0, ?)
            """,
            (perfil_id, titulo, usuario_row["bio"], int(time.time())),
        )
    else:
        conn.execute("DELETE FROM perfiles WHERE id = ?", (perfil_id,))


def obtener_estado() -> dict:
    with get_conn() as conn:
        perfiles_rows = conn.execute(
            "SELECT id, titulo, bio FROM perfiles ORDER BY es_demo DESC, created_at ASC"
        ).fetchall()
        perfiles = [dict(r) for r in perfiles_rows]
        titulos_por_id = {p["id"]: p["titulo"] for p in perfiles}

        votos_rows = conn.execute(
            "SELECT perfil_id, accion FROM votos WHERE voter_key = 'default' ORDER BY id ASC"
        ).fetchall()
        ultimo_voto = {}
        for r in votos_rows:
            ultimo_voto[r["perfil_id"]] = r["accion"]

        likes = [
            {"id": pid, "titulo": titulos_por_id.get(pid, pid)}
            for pid, acc in ultimo_voto.items()
            if acc == "like"
        ]

        subs_rows = conn.execute(
            """
            SELECT id, nombre, edad, bio, verificado, aprobado, estado
            FROM usuarios
            WHERE estado != 'rechazado'
            ORDER BY id DESC
            """
        ).fetchall()
        suscriptores = [
            {
                "id": r["id"],
                "nombre": r["nombre"],
                "edad": r["edad"],
                "bio": r["bio"],
                "verificado": bool(r["verificado"]),
                "aprobado": bool(r["aprobado"]),
                "estado": r["estado"],
            }
            for r in subs_rows
        ]

        return {
            "perfiles": perfiles,
            "likes": likes,
            "suscriptores": suscriptores,
            "bot_username": BOT_USERNAME,
            "storage": "SQLite + Telegram",
        }


def bot_autorizado(headers) -> bool:
    token = headers.get("X-Bot-Secret", "")
    if not BOT_API_SECRET or not token:
        return False
    return hmac.compare_digest(token.encode("utf-8"), BOT_API_SECRET.encode("utf-8"))


class CruceLabHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def _enviar_json(self, payload: dict, status: int = 200):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/estado":
            self._enviar_json(obtener_estado())
            return
        if parsed.path == "/health":
            self._enviar_json({"ok": True, "service": "crucelab"})
            return
        if parsed.path == "/api/bot/pendientes":
            if not bot_autorizado(self.headers):
                self._enviar_json({"ok": False, "error": "No autorizado"}, status=401)
                return
            with get_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT id, nombre, edad, bio, contacto_ref, telegram_id,
                           verificado, aprobado, estado, codigo_vinculo, created_at
                    FROM usuarios
                    WHERE estado != 'rechazado'
                    ORDER BY id DESC
                    LIMIT 30
                    """
                ).fetchall()
            self._enviar_json({"ok": True, "usuarios": [dict(r) for r in rows]})
            return
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        cuerpo = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"

        try:
            data = json.loads(cuerpo)
        except Exception:
            self._enviar_json({"ok": False, "error": "JSON inválido"}, status=400)
            return

        if parsed.path == "/api/votar":
            perfil_id = data.get("perfil_id")
            accion = data.get("accion")
            if accion not in ("like", "pass"):
                self._enviar_json({"ok": False, "error": "Acción inválida"}, status=400)
                return

            with get_conn() as conn:
                existe = conn.execute("SELECT 1 FROM perfiles WHERE id = ?", (perfil_id,)).fetchone()
                if not existe:
                    self._enviar_json({"ok": False, "error": "Perfil no encontrado"}, status=404)
                    return
                conn.execute(
                    "INSERT INTO votos (voter_key, perfil_id, accion, created_at) VALUES ('default', ?, ?, ?)",
                    (perfil_id, accion, int(time.time())),
                )
                conn.commit()

            estado = obtener_estado()
            self._enviar_json({"ok": True, "likes": estado["likes"]})
            return

        if parsed.path == "/api/solicitar-acceso":
            nombre = str(data.get("nombre", "")).strip()
            contacto_ref = str(data.get("contacto", "")).strip()
            bio = str(data.get("bio", "")).strip()
            try:
                edad = int(data.get("edad", 0))
            except Exception:
                edad = 0

            if len(nombre) < 2:
                self._enviar_json({"ok": False, "error": "Ingresá tu nombre (mínimo 2 letras)."}, status=400)
                return
            if edad < 18 or edad > 110:
                self._enviar_json({"ok": False, "error": "La edad debe ser de 18 años o más."}, status=400)
                return
            if len(contacto_ref) < 4:
                self._enviar_json({
                    "ok": False,
                    "error": "Indicá un correo, móvil o @usuario de referencia para control.",
                }, status=400)
                return
            if len(bio) < 4:
                self._enviar_json({"ok": False, "error": "Escribí una presentación breve (mínimo 4 caracteres)."}, status=400)
                return

            codigo = f"{random.randint(100000, 999999)}"
            ahora = int(time.time())
            expira = ahora + CODE_TTL_SECONDS

            with get_conn() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO usuarios (
                        nombre, edad, bio, contacto_ref, verificado, aprobado,
                        estado, codigo_vinculo, codigo_expires_at, created_at
                    ) VALUES (?, ?, ?, ?, 0, 0, 'pendiente', ?, ?, ?)
                    """,
                    (nombre, edad, bio, contacto_ref, codigo, expira, ahora),
                )
                usuario_id = cur.lastrowid
                conn.commit()

            deep_link = f"https://t.me/{BOT_USERNAME}?start={codigo}" if BOT_USERNAME else None
            estado = obtener_estado()
            self._enviar_json({
                "ok": True,
                "usuario_id": usuario_id,
                "codigo_vinculo": codigo,
                "deep_link": deep_link,
                "bot_username": BOT_USERNAME or None,
                "admin_telegram_id": ADMIN_TELEGRAM_ID or None,
                "suscriptores": estado["suscriptores"],
            })
            return

        if parsed.path == "/api/bot/verificar":
            if not bot_autorizado(self.headers):
                self._enviar_json({"ok": False, "error": "No autorizado"}, status=401)
                return

            codigo = str(data.get("codigo", "")).strip()
            telegram_id = str(data.get("telegram_id", "")).strip()
            auto_aprobar = bool(data.get("auto_aprobar", False))

            if not codigo or not telegram_id:
                self._enviar_json({"ok": False, "error": "Falta código o telegram_id"}, status=400)
                return

            ahora = int(time.time())
            with get_conn() as conn:
                user = conn.execute(
                    """
                    SELECT id, nombre, edad, bio, verificado, aprobado, estado, codigo_expires_at
                    FROM usuarios
                    WHERE codigo_vinculo = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (codigo,),
                ).fetchone()

                if not user:
                    self._enviar_json({"ok": False, "error": "Código no encontrado"}, status=404)
                    return
                if user["codigo_expires_at"] and ahora > user["codigo_expires_at"]:
                    self._enviar_json({"ok": False, "error": "Código vencido"}, status=400)
                    return

                nuevo_aprobado = 1 if (auto_aprobar or user["aprobado"] == 1) else 0
                nuevo_estado = "activo" if nuevo_aprobado == 1 else "en_revision"

                conn.execute(
                    """
                    UPDATE usuarios
                    SET telegram_id = ?, verificado = 1, aprobado = ?, estado = ?,
                        verified_at = COALESCE(verified_at, ?), codigo_vinculo = NULL
                    WHERE id = ?
                    """,
                    (telegram_id, nuevo_aprobado, nuevo_estado, ahora, user["id"]),
                )
                actualizado = conn.execute("SELECT * FROM usuarios WHERE id = ?", (user["id"],)).fetchone()
                sincronizar_perfil_activo(conn, actualizado)
                conn.commit()

            self._enviar_json({
                "ok": True,
                "usuario_id": user["id"],
                "nombre": user["nombre"],
                "edad": user["edad"],
                "bio": user["bio"],
                "aprobado": bool(nuevo_aprobado),
                "estado": nuevo_estado,
            })
            return

        if parsed.path == "/api/bot/moderar":
            if not bot_autorizado(self.headers):
                self._enviar_json({"ok": False, "error": "No autorizado"}, status=401)
                return

            try:
                usuario_id = int(data.get("usuario_id", 0))
            except Exception:
                usuario_id = 0
            accion = str(data.get("accion", "")).strip().lower()

            if usuario_id <= 0 or accion not in ("aprobar", "rechazar", "suspender"):
                self._enviar_json({"ok": False, "error": "Parámetros inválidos"}, status=400)
                return

            with get_conn() as conn:
                user = conn.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
                if not user:
                    self._enviar_json({"ok": False, "error": "Usuario no encontrado"}, status=404)
                    return

                if accion == "aprobar":
                    conn.execute(
                        "UPDATE usuarios SET aprobado = 1, verificado = 1, estado = 'activo' WHERE id = ?",
                        (usuario_id,),
                    )
                elif accion == "suspender":
                    conn.execute(
                        "UPDATE usuarios SET aprobado = 0, estado = 'suspendido' WHERE id = ?",
                        (usuario_id,),
                    )
                elif accion == "rechazar":
                    conn.execute(
                        "UPDATE usuarios SET aprobado = 0, estado = 'rechazado' WHERE id = ?",
                        (usuario_id,),
                    )

                actualizado = conn.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
                sincronizar_perfil_activo(conn, actualizado)
                conn.commit()

            self._enviar_json({"ok": True, "usuario_id": usuario_id, "estado": actualizado["estado"]})
            return

        if parsed.path == "/api/reset":
            with get_conn() as conn:
                conn.execute("DELETE FROM votos WHERE voter_key = 'default'")
                conn.commit()
            self._enviar_json({"ok": True, "likes": []})
            return

        self._enviar_json({"ok": False, "error": "Ruta no encontrada"}, status=404)


def run():
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), CruceLabHandler)
    print(f"CruceLab real (SQLite + Bot Telegram) corriendo en http://{HOST}:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")
    finally:
        server.server_close()


if __name__ == "__main__":
    run()
