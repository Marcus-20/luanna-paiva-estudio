import json
import os
import re
import shutil
import uuid
from datetime import datetime, timedelta
from functools import wraps

from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from waitress import serve
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from watermark import process_event_photo

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DATA_FILE = os.path.join(BASE_DIR, "database.json")
PRIVATE_DIR = os.path.join(BASE_DIR, "private_originals")
PREVIEW_DIR = os.path.join(BASE_DIR, "static", "previews")
TEMP_UPLOAD_DIR = os.path.join(BASE_DIR, "temp_uploads")
LOGO_PATH = os.path.join(BASE_DIR, "static", "logo", "logo_lp.jpg")

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get(
    "FLASK_SECRET_KEY", os.urandom(32).hex()
)
app.config["MAX_CONTENT_LENGTH"] = 250 * 1024 * 1024  # Até 250 MB por lote de upload
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# Gera o hash da palavra-passe a partir do .env na inicialização
raw_admin_password = os.environ.get("ADMIN_PASSWORD", "luanna2026")
ADMIN_PASSWORD_HASH = generate_password_hash(raw_admin_password)
WHATSAPP_NUMBER = os.environ.get("WHATSAPP_NUMBER", "5583999999999")
CLEANUP_TOKEN = os.environ.get("CLEANUP_TOKEN", "").strip()

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["200 per minute"],
    storage_uri="memory://",
)

os.makedirs(PRIVATE_DIR, exist_ok=True)
os.makedirs(PREVIEW_DIR, exist_ok=True)
os.makedirs(TEMP_UPLOAD_DIR, exist_ok=True)
os.makedirs(os.path.dirname(LOGO_PATH), exist_ok=True)


def load_db() -> dict:
    if not os.path.exists(DATA_FILE):
        initial = {"events": [], "orders": []}
        save_db(initial)
        return initial
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_db(data: dict) -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def is_event_expired(event: dict) -> bool:
    expires_at = datetime.fromisoformat(event["expires_at"])
    return datetime.now() >= expires_at


def cleanup_expired_events(data: dict) -> bool:
    """Remove ficheiros de eventos expirados e marca como expirados."""
    changed = False
    for event in data.get("events", []):
        if is_event_expired(event) and not event.get("cleaned_up", False):
            event_id = event["id"]
            priv_path = os.path.join(PRIVATE_DIR, event_id)
            prev_path = os.path.join(PREVIEW_DIR, event_id)
            if os.path.exists(priv_path):
                shutil.rmtree(priv_path, ignore_errors=True)
            if os.path.exists(prev_path):
                shutil.rmtree(prev_path, ignore_errors=True)
            event["photos"] = []
            event["cleaned_up"] = True
            changed = True
    if changed:
        save_db(data)
    return changed


def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get("is_admin"):
            if request.is_json:
                return jsonify({"error": "Autenticação necessária"}), 401
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)

    return decorated_function


def slugify_code(title: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", title.strip().lower()).strip("-")
    suffix = uuid.uuid4().hex[:4]
    return f"{clean[:18] or 'evento'}-{suffix}"


@app.route("/")
def index():
    data = load_db()
    cleanup_expired_events(data)
    active_events = [
        ev for ev in data.get("events", []) if not is_event_expired(ev)
    ]
    return render_template(
        "index.html",
        events=active_events,
        is_admin=bool(session.get("is_admin")),
        whatsapp_number=WHATSAPP_NUMBER,
        has_logo=os.path.exists(LOGO_PATH),
    )


@app.route("/admin/login", methods=["GET", "POST"])
@limiter.limit("5 per minute")
def admin_login():
    if session.get("is_admin"):
        return redirect(url_for("admin_dashboard"))

    error = None
    if request.method == "POST":
        password = request.form.get("password", "")
        if check_password_hash(ADMIN_PASSWORD_HASH, password):
            session.clear()
            session["is_admin"] = True
            session.permanent = True
            app.permanent_session_lifetime = timedelta(days=7)
            return redirect(url_for("admin_dashboard"))
        error = "Palavra-passe incorreta. Tente novamente com atenção."

    return render_template("admin_login.html", error=error)


@app.route("/admin/logout")
def admin_logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    data = load_db()
    cleanup_expired_events(data)
    return render_template(
        "admin.html",
        events=data.get("events", []),
        orders=data.get("orders", []),
        whatsapp_number=WHATSAPP_NUMBER,
        has_logo=os.path.exists(LOGO_PATH),
    )


@app.route("/admin/events/create", methods=["POST"])
@admin_required
def create_event():
    title = request.form.get("title", "").strip()
    event_date = request.form.get("event_date", "").strip()
    days_valid = int(request.form.get("days_valid", "15"))
    price_per_photo = float(
        request.form.get("price_per_photo", "15.0").replace(",", ".")
    )

    if not title:
        flash("Informe o nome do evento ou ensaio.", "error")
        return redirect(url_for("admin_dashboard"))

    days_valid = max(1, min(days_valid, 180))
    now = datetime.now()
    expires_at = now + timedelta(days=days_valid)

    event_id = str(uuid.uuid4())
    code = slugify_code(title)

    new_event = {
        "id": event_id,
        "code": code,
        "title": title,
        "event_date": event_date or now.strftime("%d/%m/%Y"),
        "days_valid": days_valid,
        "created_at": now.isoformat(),
        "expires_at": expires_at.isoformat(),
        "price_per_photo": round(price_per_photo, 2),
        "photos": [],
        "cleaned_up": False,
    }

    data = load_db()
    data["events"].insert(0, new_event)
    save_db(data)

    flash(f"Evento '{title}' criado! Código do cliente: {code}", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/events/<event_id>/upload", methods=["POST"])
@admin_required
def upload_photos(event_id):
    data = load_db()
    target_event = next(
        (ev for ev in data["events"] if ev["id"] == event_id), None
    )
    if not target_event:
        return jsonify({"error": "Evento não encontrado"}), 404

    if is_event_expired(target_event):
        return jsonify({"error": "Este evento já expirou."}), 400

    if not os.path.exists(LOGO_PATH):
        return jsonify({
            "error": "Logo LP não encontrada em static/logo/logo_lp.jpg."
        }), 400

    files = request.files.getlist("photos")
    if not files:
        return jsonify({"error": "Nenhuma foto enviada."}), 400

    saved_count = 0
    errors = []

    for file in files:
        if not file or not file.filename:
            continue
        safe_name = secure_filename(file.filename)
        _, ext = os.path.splitext(safe_name.lower())
        if ext not in ALLOWED_EXTENSIONS:
            errors.append(f"{file.filename}: formato não suportado")
            continue

        photo_id = uuid.uuid4().hex[:10]
        stored_filename = f"{photo_id}{ext}"
        preview_filename = f"{photo_id}.jpg"

        temp_path = os.path.join(
            TEMP_UPLOAD_DIR, f"{uuid.uuid4().hex}_{safe_name}"
        )
        private_path = os.path.join(PRIVATE_DIR, event_id, stored_filename)
        public_path = os.path.join(PREVIEW_DIR, event_id, preview_filename)

        try:
            file.save(temp_path)
            process_event_photo(
                source_path=temp_path,
                private_output_path=private_path,
                public_output_path=public_path,
                logo_path=LOGO_PATH,
                max_preview_width=1000,
            )
            target_event["photos"].append({
                "id": photo_id,
                "original_name": safe_name,
                "preview_url": url_for(
                    "static", filename=f"previews/{event_id}/{preview_filename}"
                ),
            })
            saved_count += 1
        except Exception as exc:
            errors.append(f"{file.filename}: erro ao processar ({exc})")
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    save_db(data)
    return jsonify({
        "uploaded": saved_count,
        "total_photos": len(target_event["photos"]),
        "errors": errors,
    })


@app.route("/admin/events/<event_id>/delete", methods=["POST"])
@admin_required
def delete_event(event_id):
    data = load_db()
    data["events"] = [ev for ev in data["events"] if ev["id"] != event_id]

    shutil.rmtree(os.path.join(PRIVATE_DIR, event_id), ignore_errors=True)
    shutil.rmtree(os.path.join(PREVIEW_DIR, event_id), ignore_errors=True)

    save_db(data)
    flash("Evento e ficheiros associados removidos.", "success")
    return redirect(url_for("admin_dashboard"))


@app.route("/galeria/<code>")
def client_gallery(code):
    data = load_db()
    cleanup_expired_events(data)
    event = next((ev for ev in data["events"] if ev["code"] == code), None)

    if not event or is_event_expired(event):
        return render_template("expired.html", code=code), 404

    expires_dt = datetime.fromisoformat(event["expires_at"])
    remaining_days = max(0, (expires_dt - datetime.now()).days)

    return render_template(
        "gallery.html",
        event=event,
        remaining_days=remaining_days,
        whatsapp_number=WHATSAPP_NUMBER,
    )


@app.route("/api/orders", methods=["POST"])
def create_order():
    payload = request.get_json(silent=True) or {}
    event_code = payload.get("event_code", "").strip()
    client_name = payload.get("client_name", "").strip()
    selected_photo_ids = payload.get("photo_ids", [])

    if not client_name or not selected_photo_ids:
        return jsonify({
            "error": "Informe o seu nome e selecione pelo menos uma foto."
        }), 400

    data = load_db()
    event = next((ev for ev in data["events"] if ev["code"] == event_code), None)
    if not event or is_event_expired(event):
        return jsonify({"error": "Galeria indisponível ou expirada."}), 400

    valid_ids = {p["id"] for p in event["photos"]}
    chosen_ids = [pid for pid in selected_photo_ids if pid in valid_ids]
    if not chosen_ids:
        return jsonify({"error": "Nenhuma foto válida selecionada."}), 400

    total_amount = round(len(chosen_ids) * float(event["price_per_photo"]), 2)
    order = {
        "id": uuid.uuid4().hex[:8].upper(),
        "event_id": event["id"],
        "event_code": event["code"],
        "event_title": event["title"],
        "client_name": client_name,
        "photo_ids": chosen_ids,
        "photo_count": len(chosen_ids),
        "total_amount": total_amount,
        "created_at": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "status": "Aguardando pagamento / envio",
    }

    data["orders"].insert(0, order)
    save_db(data)

    return jsonify({"ok": True, "order": order})


@app.route("/api/cleanup-expired", methods=["POST"])
def api_cleanup_expired():
    """Rota auxiliar para limpar eventos vencidos (via token ou sessão admin)."""
    provided_token = request.headers.get("X-Cleanup-Token", "").strip()
    if CLEANUP_TOKEN:
        if provided_token != CLEANUP_TOKEN:
            return jsonify({"error": "Token inválido"}), 401