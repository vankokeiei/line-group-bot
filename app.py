from flask import (
    Flask,
    request,
    session,
    redirect,
    url_for,
    render_template_string
)
from linebot import LineBotApi, WebhookHandler
from linebot.models import (
    MessageEvent, TextMessage,
    TextSendMessage, ImageSendMessage
)
import os
import json
import re
import secrets
from functools import wraps
from botocore.exceptions import ClientError
import hashlib
from urllib.parse import urlencode
import uuid
import boto3
import io
import hmac
from datetime import datetime, timezone, timedelta
from PIL import Image
from botocore.config import Config

from linebot.exceptions import InvalidSignatureError
app = Flask(__name__)
# =====================================
# LINE RECIPIENT MANAGER CONFIG
# =====================================

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "").strip()
FLASK_SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "").strip()

RECIPIENTS_R2_KEY = "config/line_recipients.json"

app.config.update(
    SECRET_KEY=FLASK_SECRET_KEY or None,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=True,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8)
)


line_bot_api = LineBotApi(os.getenv("LINE_ACCESS_TOKEN"))
handler = WebhookHandler(os.getenv("LINE_CHANNEL_SECRET"))
# =====================================
# APPWATCH + CLOUDFLARE R2 CONFIG
# =====================================

R2_ACCOUNT_ID = os.getenv("R2_ACCOUNT_ID")
R2_ACCESS_KEY_ID = os.getenv("R2_ACCESS_KEY_ID")
R2_SECRET_ACCESS_KEY = os.getenv("R2_SECRET_ACCESS_KEY")
R2_BUCKET_NAME = os.getenv("R2_BUCKET_NAME")
R2_ENDPOINT = os.getenv("R2_ENDPOINT")

APPWATCH_UPLOAD_TOKEN = os.getenv("APPWATCH_UPLOAD_TOKEN")
APPWATCH_NOTIFY_TOKEN = os.getenv(
    "APPWATCH_NOTIFY_TOKEN", ""
).strip()
LINE_USER_ID = os.getenv("LINE_USER_ID")
APPWATCH_IMAGE_TOKEN = os.getenv("APPWATCH_IMAGE_TOKEN")
APPWATCH_IMAGE_WORKER_URL = os.getenv("APPWATCH_IMAGE_WORKER_URL")

# =====================================
# TRAINING ASSISTANT LINE PAIRING CONFIG
# =====================================
# Training mappings are stored separately from AppWatch recipients.
TRAINING_API_TOKEN = os.getenv("TRAINING_API_TOKEN", "").strip()
TRAINING_PAIRINGS_R2_KEY = "config/training_pairings.json"
TRAINING_PAIR_CODE_TTL_SECONDS = 600

r2 = None

if all([
    R2_ACCOUNT_ID,
    R2_ACCESS_KEY_ID,
    R2_SECRET_ACCESS_KEY,
    R2_BUCKET_NAME,
    R2_ENDPOINT
]):
    r2 = boto3.client(
        "s3",
        endpoint_url=R2_ENDPOINT,
        aws_access_key_id=R2_ACCESS_KEY_ID,
        aws_secret_access_key=R2_SECRET_ACCESS_KEY,
        region_name="auto",
        config=Config(signature_version="s3v4")
    )
    # =====================================
# LINE RECIPIENT STORAGE
# =====================================



def load_line_recipients():

    if r2 is None:
        raise RuntimeError("Cloudflare R2 is not configured")

    try:
        response = r2.get_object(
            Bucket=R2_BUCKET_NAME,
            Key=RECIPIENTS_R2_KEY
        )

        data = json.loads(
            response["Body"].read().decode("utf-8")
        )

        recipients = data.get("recipients", [])

        if not isinstance(recipients, list):
            raise ValueError("Invalid recipients data")

        return recipients

    except ClientError as error:

        error_code = error.response.get(
            "Error", {}
        ).get("Code")

        if error_code in ("NoSuchKey", "404", "NotFound"):

            legacy_recipients = []

            if LINE_USER_ID and is_valid_line_user_id(LINE_USER_ID):

                legacy_recipients.append({
                    "user_id": LINE_USER_ID,
                    "name": "ผู้รับเดิม",
                    "enabled": True
                })

            if legacy_recipients:
                save_line_recipients(legacy_recipients)

            return legacy_recipients

        raise


def save_line_recipients(recipients):

    if r2 is None:
        raise RuntimeError("Cloudflare R2 is not configured")

    data = {
        "recipients": recipients,
        "updated_at": datetime.now(
            timezone.utc
        ).isoformat()
    }

    r2.put_object(
        Bucket=R2_BUCKET_NAME,
        Key=RECIPIENTS_R2_KEY,
        Body=json.dumps(
            data,
            ensure_ascii=False,
            indent=2
        ).encode("utf-8"),
        ContentType="application/json"
    )


def is_valid_line_user_id(user_id):
    """
    รองรับ LINE User ID และ LINE Group ID
    U = User
    C = Group
    """

    return bool(
        re.fullmatch(r"[UC][0-9a-fA-F]{32}", user_id)
    )

 
    # =====================================
# ADMIN LOGIN SYSTEM
# =====================================

def admin_required(func):

    @wraps(func)
    def wrapper(*args, **kwargs):

        if not session.get("admin_logged_in"):
            return redirect(url_for("admin_login"))

        return func(*args, **kwargs)

    return wrapper


@app.route("/admin", methods=["GET"])
def admin_home():

    if not ADMIN_PASSWORD or not FLASK_SECRET_KEY:
        return "Admin environment settings missing", 503

    if session.get("admin_logged_in"):
        return redirect(url_for("admin_recipients"))

    return redirect(url_for("admin_login"))


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():

    if not ADMIN_PASSWORD or not FLASK_SECRET_KEY:
        return "Admin environment settings missing", 503

    error = ""

    if request.method == "POST":

        submitted_token = request.form.get(
            "csrf_token", ""
        )

        saved_token = session.get(
            "login_csrf", ""
        )

        if not saved_token or not secrets.compare_digest(
            submitted_token, saved_token
        ):
            error = "Session หมดอายุ กรุณาลองใหม่"

        else:

            password = request.form.get("password", "")

            if secrets.compare_digest(
                password.encode("utf-8"),
                ADMIN_PASSWORD.encode("utf-8")
):
           

                session.clear()
                session.permanent = True
                session["admin_logged_in"] = True

                return redirect(
                    url_for("admin_recipients")
                )

            error = "รหัสผ่านไม่ถูกต้อง"

    csrf_token = secrets.token_urlsafe(32)
    session["login_csrf"] = csrf_token

    return render_template_string("""
    <!DOCTYPE html>
    <html lang="th">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport"
              content="width=device-width, initial-scale=1">

        <title>AppWatch Admin Login</title>

        <style>
            body {
                font-family: Arial, sans-serif;
                background: #101827;
                color: white;
                display: flex;
                justify-content: center;
                align-items: center;
                min-height: 100vh;
                margin: 0;
            }

            .box {
                background: #1e293b;
                padding: 30px;
                border-radius: 14px;
                width: 330px;
                max-width: calc(100% - 60px);
            }

            input, button {
                width: 100%;
                box-sizing: border-box;
                padding: 13px;
                margin-top: 12px;
                border-radius: 8px;
                font-size: 16px;
            }

            input {
                border: 1px solid #475569;
                background: #0f172a;
                color: white;
            }

            button {
                background: #2563eb;
                color: white;
                border: none;
                cursor: pointer;
            }

            .error {
                color: #f87171;
            }
        </style>
    </head>

    <body>
        <div class="box">

            <h2>APPWATCH MONITOR</h2>
            <p>Admin Login</p>

            {% if error %}
                <p class="error">{{ error }}</p>
            {% endif %}

            <form method="POST">

                <input
                    type="hidden"
                    name="csrf_token"
                    value="{{ csrf_token }}"
                >

                <input
                    type="password"
                    name="password"
                    placeholder="รหัสผ่านผู้ดูแล"
                    required
                >

                <button type="submit">
                    เข้าสู่ระบบ
                </button>

            </form>

        </div>
    </body>
    </html>
    """, error=error, csrf_token=csrf_token)

    
# =====================================
# LINE RECIPIENT MANAGER
# =====================================

def get_admin_csrf_token():

    token = session.get("admin_csrf")

    if not token:
        token = secrets.token_urlsafe(32)
        session["admin_csrf"] = token

    return token


def check_admin_csrf():

    submitted = request.form.get("csrf_token", "")
    saved = session.get("admin_csrf", "")

    return bool(saved) and secrets.compare_digest(
        submitted, saved
    )


@app.route("/admin/recipients", methods=["GET"])
@admin_required
def admin_recipients():

    try:
        recipients = load_line_recipients()

    except Exception:
        app.logger.exception("Cannot load LINE recipients")
        return "Cannot load recipient data", 500

    notices = {
        "test_sent": "ส่งข้อความทดสอบสำเร็จแล้ว",
"test_failed": "ส่งข้อความทดสอบไม่สำเร็จ กรุณาตรวจสอบ Logs",
        "added": "เพิ่มผู้รับเรียบร้อยแล้ว",
        "deleted": "ลบผู้รับเรียบร้อยแล้ว",
        "duplicate": "LINE ID นี้มีอยู่แล้ว",
        "invalid": "รูปแบบ LINE User ID ไม่ถูกต้อง",
        "missing": "กรุณากรอก LINE User ID",
        "limit": "มีผู้รับครบ 50 คนแล้ว",
        "error": "เกิดข้อผิดพลาด กรุณาลองใหม่"
    }

    notice = notices.get(request.args.get("status", ""))

    return render_template_string("""
    <!DOCTYPE html>
    <html lang="th">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport"
              content="width=device-width, initial-scale=1">

        <title>LINE Recipient Manager</title>

        <style>
            body {
                font-family: Arial, sans-serif;
                background: #101827;
                color: white;
                padding: 20px;
                margin: 0;
            }

            .container {
                max-width: 650px;
                margin: 30px auto;
            }

            .card {
                background: #1e293b;
                padding: 22px;
                border-radius: 14px;
                margin-bottom: 18px;
            }

            input, button {
                box-sizing: border-box;
                width: 100%;
                padding: 13px;
                margin-top: 10px;
                border-radius: 8px;
                font-size: 15px;
            }

            input {
                background: #0f172a;
                color: white;
                border: 1px solid #475569;
            }

            button {
                border: none;
                cursor: pointer;
                color: white;
                background: #2563eb;
            }

            .delete {
                background: #dc2626;
            }

            .logout {
                background: #475569;
            }

            .recipient {
                background: #0f172a;
                padding: 14px;
                border-radius: 9px;
                margin-top: 12px;
                overflow-wrap: anywhere;
            }

            .notice {
                color: #86efac;
            }

            .muted {
                color: #94a3b8;
                font-size: 13px;
            }
        </style>
    </head>

    <body>
    <div class="container">

        <h2>APPWATCH MONITOR</h2>
        <p class="muted">LINE Recipient Manager</p>
        <p><a href="{{ url_for('admin_training_users') }}" style="color:#93c5fd;">จัดการ LINE ของ Training Assistant</a></p>

        {% if notice %}
            <p class="notice">{{ notice }}</p>
        {% endif %}

        <div class="card">

            <h3>เพิ่มผู้รับแจ้งเตือน</h3>

            <form method="POST"
                  action="{{ url_for('admin_add_recipient') }}">

                <input type="hidden"
                       name="csrf_token"
                       value="{{ csrf_token }}">

                <input
                    type="text"
                    name="name"
                    placeholder="ชื่อผู้รับ เช่น หัวหน้า"
                    maxlength="50"
                >

                <input
                    type="text"
                    name="user_id"
                    placeholder="LINE ID (U... บุคคล / C... กลุ่ม)"
                    required
                    maxlength="33"
                >

                <button type="submit">
                    + เพิ่มผู้รับ
                </button>

            </form>

        </div>

        <div class="card">

            <h3>รายชื่อผู้รับ ({{ recipients|length }}/50)</h3>

            {% for recipient in recipients %}

                <div class="recipient">

                    <strong>{{ recipient.name }}</strong>

                    <p class="muted">
                        {{ recipient.user_id }}
                    </p>


<form method="POST"
      action="{{ url_for('admin_test_recipient') }}">

    <input type="hidden"
           name="csrf_token"
           value="{{ csrf_token }}">

    <input type="hidden"
           name="user_id"
           value="{{ recipient.user_id }}">

    <button type="submit">
        🧪 ส่งข้อความทดสอบ
    </button>

</form>

                    <form method="POST"
                          action="{{ url_for('admin_delete_recipient') }}">

                        <input type="hidden"
                               name="csrf_token"
                               value="{{ csrf_token }}">

                        <input type="hidden"
                               name="user_id"
                               value="{{ recipient.user_id }}">

                        <button class="delete" type="submit">
                            ลบผู้รับคนนี้
                        </button>

                    </form>

                </div>

            {% else %}

                <p class="muted">
                    ยังไม่มีรายชื่อผู้รับแจ้งเตือน
                </p>

            {% endfor %}

        </div>

        <div class="card">

            <form method="POST"
                  action="{{ url_for('admin_logout') }}">

                <input type="hidden"
                       name="csrf_token"
                       value="{{ csrf_token }}">

                <button class="logout" type="submit">
                    ออกจากระบบ
                </button>

            </form>

        </div>

    </div>
    </body>
    </html>
    """,
    recipients=recipients,
    notice=notice,
    csrf_token=get_admin_csrf_token()
    )


@app.route("/admin/recipients/add", methods=["POST"])
@admin_required
def admin_add_recipient():

    if not check_admin_csrf():
        return "Invalid CSRF token", 403

    user_id = request.form.get("user_id", "").strip()
    name = request.form.get("name", "").strip()

    if not user_id:
        return redirect(url_for(
            "admin_recipients", status="missing"
        ))

    if not is_valid_line_user_id(user_id):
        return redirect(url_for(
            "admin_recipients", status="invalid"
        ))

    try:
        recipients = load_line_recipients()

        if any(r.get("user_id") == user_id for r in recipients):
            return redirect(url_for(
                "admin_recipients", status="duplicate"
            ))

        if len(recipients) >= 50:
            return redirect(url_for(
                "admin_recipients", status="limit"
            ))

        recipients.append({
            "user_id": user_id,
            "name": name or "ผู้รับแจ้งเตือน",
            "enabled": True
        })

        save_line_recipients(recipients)

        return redirect(url_for(
            "admin_recipients", status="added"
        ))

    except Exception:
        app.logger.exception("Add LINE recipient failed")
        return redirect(url_for(
            "admin_recipients", status="error"
        ))


@app.route("/admin/recipients/delete", methods=["POST"])
@admin_required
def admin_delete_recipient():

    if not check_admin_csrf():
        return "Invalid CSRF token", 403

    user_id = request.form.get("user_id", "").strip()

    try:
        recipients = load_line_recipients()

        updated = [
            r for r in recipients
            if r.get("user_id") != user_id
        ]

        if len(updated) != len(recipients):
            save_line_recipients(updated)

        return redirect(url_for(
            "admin_recipients", status="deleted"
        ))

    except Exception:
        app.logger.exception("Delete LINE recipient failed")
        return redirect(url_for(
            "admin_recipients", status="error"
        ))




# =====================================
# TEST LINE RECIPIENT
# =====================================

@app.route("/admin/recipients/test", methods=["POST"])
@admin_required
def admin_test_recipient():

    if not check_admin_csrf():
        return "Invalid CSRF token", 403

    user_id = request.form.get("user_id", "").strip()

    try:
        recipients = load_line_recipients()

        # ตรวจสอบว่าผู้รับมีอยู่จริงและเปิดใช้งาน
        recipient = next(
            (
                item for item in recipients
                if isinstance(item, dict)
                and item.get("user_id") == user_id
                and item.get("enabled") is True
            ),
            None
        )

        if not recipient or not is_valid_line_user_id(user_id):
            return redirect(url_for(
                "admin_recipients",
                status="test_failed"
            ))



        # ข้อความทดสอบ
        test_message = (
            "🧪 APPWATCH TEST NOTIFICATION\n\n"
            "นี่คือข้อความทดสอบระบบแจ้งเตือน LINE\n\n"
            f"ผู้รับ: {recipient.get('name', 'ไม่ระบุชื่อ')}\n\n"
            "หากได้รับข้อความนี้ แสดงว่า Bot "
            "สามารถส่งข้อความถึงผู้รับนี้ได้แล้ว"
        )

        # ส่งเฉพาะผู้รับที่เลือก
        line_bot_api.push_message(
            user_id,
            [
                TextSendMessage(text=test_message)
            ]
        )

        app.logger.info(
            "LINE test message sent: %s",
            recipient.get("name", "Unknown")
        )

        return redirect(url_for(
            "admin_recipients",
            status="test_sent"
        ))

    except Exception:
        app.logger.exception("LINE test message failed")

        return redirect(url_for(
            "admin_recipients",
            status="test_failed"
        ))
@app.route("/admin/logout", methods=["POST"])
@admin_required

def admin_logout():

    if not check_admin_csrf():
        return "Invalid CSRF token", 403

    session.clear()

    return redirect(url_for("admin_login"))

# =====================================
# TRAINING ASSISTANT USER MANAGER
# =====================================

@app.route("/admin/training-users", methods=["GET"])
@admin_required
def admin_training_users():
    try:
        pairings = load_training_pairings()
    except Exception:
        app.logger.exception("Cannot load Training users")
        return "Cannot load Training user data", 500

    users = pairings.get("users", {})
    notification_enabled = pairings.get("notification_enabled", {})
    rows = []

    for client_id, line_user_id in users.items():
        if not isinstance(line_user_id, str) or not re.fullmatch(
            r"U[0-9a-fA-F]{32}", line_user_id
        ):
            continue
        rows.append({
            "client_id": client_id,
            "line_user_id": line_user_id,
            "enabled": notification_enabled.get(client_id, True) is not False
        })

    notices = {
        "enabled": "เปิดรับแจ้งเตือนให้ผู้ใช้งานแล้ว",
        "disabled": "ปิดรับแจ้งเตือนให้ผู้ใช้งานแล้ว",
        "error": "ไม่สามารถบันทึกสถานะได้ กรุณาลองใหม่"
    }

    return render_template_string("""
    <!DOCTYPE html>
    <html lang="th">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Training Assistant Users</title>
        <style>
            body { font-family: Arial, sans-serif; background:#101827; color:white; padding:20px; margin:0; }
            .container { max-width:700px; margin:30px auto; }
            .card { background:#1e293b; padding:22px; border-radius:14px; margin-bottom:16px; }
            .user { background:#0f172a; padding:15px; border-radius:9px; margin-top:12px; overflow-wrap:anywhere; }
            .muted { color:#94a3b8; font-size:13px; }
            .notice { color:#86efac; }
            button { border:0; border-radius:8px; padding:10px 15px; color:white; cursor:pointer; margin-top:10px; }
            .on { background:#b45309; }
            .off { background:#15803d; }
            a { color:#93c5fd; }
            .status-on { color:#86efac; }
            .status-off { color:#fca5a5; }
        </style>
    </head>
    <body>
      <div class="container">
        <h2>TRAINING ASSISTANT</h2>
        <p class="muted">จัดการการรับแจ้งเตือน LINE รายบุคคล</p>
        {% if notice %}<p class="notice">{{ notice }}</p>{% endif %}
        <div class="card">
          <h3>ผู้ใช้งานที่ผูก LINE แล้ว ({{ rows|length }})</h3>
          {% for row in rows %}
            <div class="user">
              <div class="muted">LINE User ID</div>
              <div>{{ row.line_user_id }}</div>
              <p>สถานะ: {% if row.enabled %}<strong class="status-on">เปิดรับแจ้งเตือน</strong>{% else %}<strong class="status-off">ปิดรับแจ้งเตือน</strong>{% endif %}</p>
              <form method="POST" action="{{ url_for('admin_training_user_toggle') }}">
                <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
                <input type="hidden" name="client_id" value="{{ row.client_id }}">
                <input type="hidden" name="enabled" value="{{ '0' if row.enabled else '1' }}">
                {% if row.enabled %}
                  <button class="on" type="submit">ปิดรับแจ้งเตือน</button>
                {% else %}
                  <button class="off" type="submit">เปิดรับแจ้งเตือน</button>
                {% endif %}
              </form>
            </div>
          {% else %}
            <p class="muted">ยังไม่มีผู้ใช้งานที่ผูก LINE</p>
          {% endfor %}
        </div>
        <p><a href="{{ url_for('admin_recipients') }}">กลับไปหน้า AppWatch Recipient Manager</a></p>
      </div>
    </body>
    </html>
    """, rows=rows, notice=notices.get(request.args.get("status", "")),
       csrf_token=get_admin_csrf_token())


@app.route("/admin/training-users/toggle", methods=["POST"])
@admin_required
def admin_training_user_toggle():
    if not check_admin_csrf():
        return "Invalid CSRF token", 403

    client_id = request.form.get("client_id", "").strip()
    enabled_value = request.form.get("enabled", "")
    if not valid_training_client_id(client_id) or enabled_value not in ("0", "1"):
        return "Invalid request", 400

    try:
        pairings = load_training_pairings()
        if client_id not in pairings.get("users", {}):
            return redirect(url_for("admin_training_users", status="error"))

        pairings.setdefault("notification_enabled", {})[client_id] = (
            enabled_value == "1"
        )
        save_training_pairings(pairings)

        return redirect(url_for(
            "admin_training_users",
            status="enabled" if enabled_value == "1" else "disabled"
        ))
    except Exception:
        app.logger.exception("Training notification setting update failed")
        return redirect(url_for("admin_training_users", status="error"))


def create_worker_image_url(key):
    if not APPWATCH_IMAGE_TOKEN or not APPWATCH_IMAGE_WORKER_URL:
       raise ValueError("AppWatch image Worker configuration missing")
    
    exp = int(datetime.now(timezone.utc).timestamp()) + 86400

    message = f"{key}:{exp}".encode("utf-8")

    signature = hmac.new(
        APPWATCH_IMAGE_TOKEN.encode("utf-8"),
        message,
        hashlib.sha256
    ).hexdigest()

    params = urlencode({
        "key": key,
        "exp": exp,
        "sig": signature
    })

    return f"{APPWATCH_IMAGE_WORKER_URL}?{params}"

# =====================================
# TRAINING ASSISTANT PAIRING + NOTIFY API
# =====================================

def training_api_authorized():
    if not TRAINING_API_TOKEN:
        return False
    auth = request.headers.get("Authorization", "")
    return hmac.compare_digest(auth, f"Bearer {TRAINING_API_TOKEN}")


def load_training_pairings():
    """Read Training mappings from a dedicated R2 object."""
    if r2 is None:
        raise RuntimeError("Cloudflare R2 is not configured")
    try:
        response = r2.get_object(
            Bucket=R2_BUCKET_NAME,
            Key=TRAINING_PAIRINGS_R2_KEY
        )
        data = json.loads(response["Body"].read().decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Invalid Training pairing data")
        pending = data.get("pending", {})
        users = data.get("users", {})
        notification_enabled = data.get("notification_enabled", {})
        if (
            not isinstance(pending, dict)
            or not isinstance(users, dict)
            or not isinstance(notification_enabled, dict)
        ):
            raise ValueError("Invalid Training pairing structure")
        return {
            "pending": pending,
            "users": users,
            "notification_enabled": notification_enabled
        }
    except ClientError as error:
        error_code = error.response.get("Error", {}).get("Code")
        if error_code in ("NoSuchKey", "404", "NotFound"):
            return {
                "pending": {},
                "users": {},
                "notification_enabled": {}
            }
        raise


def save_training_pairings(data):
    """Write Training mappings to a dedicated R2 object."""
    if r2 is None:
        raise RuntimeError("Cloudflare R2 is not configured")
    payload = {
        "pending": data.get("pending", {}),
        "users": data.get("users", {}),
        "notification_enabled": data.get("notification_enabled", {}),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    r2.put_object(
        Bucket=R2_BUCKET_NAME,
        Key=TRAINING_PAIRINGS_R2_KEY,
        Body=json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
        ContentType="application/json"
    )


def valid_training_client_id(client_id):
    return isinstance(client_id, str) and bool(
        re.fullmatch(r"[A-Za-z0-9_-]{16,80}", client_id)
    )


def clean_expired_training_codes(data):
    now = datetime.now(timezone.utc)
    for code, item in list(data["pending"].items()):
        try:
            expires_at = datetime.fromisoformat(
                str(item.get("expires_at", "")).replace("Z", "+00:00")
            )
            if expires_at <= now:
                data["pending"].pop(code, None)
        except (TypeError, ValueError, AttributeError):
            data["pending"].pop(code, None)


@app.route("/training/pairing/create", methods=["POST"])
def training_pairing_create():
    if not training_api_authorized():
        return {"error": "Unauthorized"}, 401
    if r2 is None:
        return {"error": "R2 configuration missing"}, 500

    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return {"error": "Invalid JSON"}, 400
    client_id = body.get("client_id")
    if not valid_training_client_id(client_id):
        return {"error": "Invalid client_id"}, 400

    try:
        pairings = load_training_pairings()
        clean_expired_training_codes(pairings)

        # Keep only one pending code per local installation.
        for old_code, item in list(pairings["pending"].items()):
            if item.get("client_id") == client_id:
                pairings["pending"].pop(old_code, None)

        code = f"{secrets.randbelow(1000000):06d}"
        while code in pairings["pending"]:
            code = f"{secrets.randbelow(1000000):06d}"

        expires_at = datetime.now(timezone.utc) + timedelta(
            seconds=TRAINING_PAIR_CODE_TTL_SECONDS
        )
        pairings["pending"][code] = {
            "client_id": client_id,
            "expires_at": expires_at.isoformat()
        }
        save_training_pairings(pairings)

        return {
            "success": True,
            "client_id": client_id,
            "pairing_code": code,
            "expires_in_seconds": TRAINING_PAIR_CODE_TTL_SECONDS,
            "expires_at": expires_at.isoformat()
        }, 200
    except Exception:
        app.logger.exception("Training pairing code creation failed")
        return {"error": "Could not create pairing code"}, 500


@app.route("/training/pairing/status", methods=["GET"])
def training_pairing_status():
    if not training_api_authorized():
        return {"error": "Unauthorized"}, 401
    client_id = request.args.get("client_id", "").strip()
    if not valid_training_client_id(client_id):
        return {"error": "Invalid client_id"}, 400

    try:
        pairings = load_training_pairings()
        clean_expired_training_codes(pairings)
        save_training_pairings(pairings)
        line_user_id = pairings["users"].get(client_id)
        linked = isinstance(line_user_id, str) and bool(
            re.fullmatch(r"U[0-9a-fA-F]{32}", line_user_id)
        )
        return {"success": True, "linked": linked, "client_id": client_id}, 200
    except Exception:
        app.logger.exception("Training pairing status check failed")
        return {"error": "Could not check pairing status"}, 500


@app.route("/training/notify", methods=["POST"])
def training_notify():
    if not training_api_authorized():
        return {"error": "Unauthorized"}, 401
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return {"error": "Invalid JSON"}, 400

    client_id = body.get("client_id")
    message = body.get("message")
    if not valid_training_client_id(client_id):
        return {"error": "Invalid client_id"}, 400
    if not isinstance(message, str) or not message.strip():
        return {"error": "Message is required"}, 400
    if len(message) > 5000:
        return {"error": "Message too long"}, 400

    try:
        pairings = load_training_pairings()
        line_user_id = pairings["users"].get(client_id)
        if not isinstance(line_user_id, str) or not re.fullmatch(
            r"U[0-9a-fA-F]{32}", line_user_id
        ):
            return {"error": "LINE account is not paired"}, 409

        # Admin can pause notifications for an individual Training user.
        if pairings.get("notification_enabled", {}).get(client_id, True) is False:
            return {"success": True, "sent": False, "disabled": True}, 200

        line_bot_api.push_message(
            line_user_id,
            [TextSendMessage(text=message.strip())]
        )
        return {"success": True, "sent": True}, 200
    except Exception:
        app.logger.exception("Training LINE notification failed")
        return {"error": "LINE notification failed"}, 502


@app.route("/callback", methods=["POST"])
def callback():
    signature = request.headers.get("X-Line-Signature")

    if not signature:
        return "Missing signature", 400

    body = request.get_data(as_text=True)

    try:
        handler.handle(body, signature)
    except InvalidSignatureError:
        app.logger.exception("LINE Invalid Signature")
        return "Invalid signature", 400
    except Exception:
        app.logger.exception("Webhook processing error")
        return "Webhook error", 500

    return "OK", 200

    # =====================================
# APPWATCH IMAGE UPLOAD API
# =====================================

def cleanup_old_r2_images():
    """ลบภาพ AppWatch ที่เก่ากว่า 24 ชั่วโมง"""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)

    paginator = r2.get_paginator("list_objects_v2")

    for page in paginator.paginate(
        Bucket=R2_BUCKET_NAME,
        Prefix="appwatch/"
    ):
        for obj in page.get("Contents", []):
            if obj["LastModified"] < cutoff:
                r2.delete_object(
                    Bucket=R2_BUCKET_NAME,
                    Key=obj["Key"]
                )


@app.route("/appwatch/upload", methods=["POST"])
def appwatch_upload():

    # ตรวจสอบ Token
    auth = request.headers.get("Authorization", "")
    expected = f"Bearer {APPWATCH_UPLOAD_TOKEN or ''}"

    if not APPWATCH_UPLOAD_TOKEN or not hmac.compare_digest(auth, expected):
        return "Unauthorized", 401

    if r2 is None:
        return "R2 configuration missing", 500

    # โหลดรายชื่อผู้รับ
    try:
        recipients = load_line_recipients()

    except Exception:
        app.logger.exception("Cannot load LINE recipients")
        return "Cannot load recipients", 500

    active_recipients = [
        recipient for recipient in recipients
        if isinstance(recipient, dict)
        and recipient.get("enabled") is True
        and is_valid_line_user_id(
            str(recipient.get("user_id", ""))
        )
    ]

    if not active_recipients:
        return "No active LINE recipients", 409

    image_data = request.get_data()

    if not image_data or len(image_data) > 10 * 1024 * 1024:
        return "Invalid image size", 400

    try:
        # ตรวจสอบภาพ
        Image.open(io.BytesIO(image_data)).verify()

        img = Image.open(io.BytesIO(image_data))
        img.load()

        original = io.BytesIO()
        img.save(original, format="PNG", optimize=True)
        original_data = original.getvalue()

        # สร้างภาพตัวอย่าง
        preview_img = img.convert("RGB")
        preview_img.thumbnail((240, 240))

        preview = io.BytesIO()
        preview_img.save(
            preview,
            format="JPEG",
            quality=85,
            optimize=True
        )

        # สร้างชื่อไฟล์
        now = datetime.now(timezone.utc)
        file_id = uuid.uuid4().hex

        key = (
            f"appwatch/{now.strftime('%Y/%m/%d')}/"
            f"overview_{now.strftime('%H%M%S')}_{file_id}.png"
        )

        preview_key = key.replace(".png", "_preview.jpg")

        # อัปโหลดภาพเข้า R2
        r2.put_object(
            Bucket=R2_BUCKET_NAME,
            Key=key,
            Body=original_data,
            ContentType="image/png"
        )

        r2.put_object(
            Bucket=R2_BUCKET_NAME,
            Key=preview_key,
            Body=preview.getvalue(),
            ContentType="image/jpeg"
        )

        # สร้าง Signed URL
        original_url = create_worker_image_url(key)
        preview_url = create_worker_image_url(preview_key)

        # ส่งภาพให้ผู้รับทุกคน
        sent_count = 0
        failed_count = 0

        for recipient in active_recipients:

            try:
                line_bot_api.push_message(
                    recipient["user_id"],
                    [
                        TextSendMessage(
                            text=(
                                f"📊 AppWatch Overview\n"
                                f"เวลา: {now.strftime('%d/%m/%Y %H:%M:%S')} UTC"
                            )
                        ),
                        ImageSendMessage(
                            original_content_url=original_url,
                            preview_image_url=preview_url
                        )
                    ]
                )

                sent_count += 1

            except Exception:
                failed_count += 1
                app.logger.exception(
                    "Overview image delivery failed"
                )

        app.logger.info(
            "Overview image delivery: sent=%s failed=%s",
            sent_count,
            failed_count
        )

        # ลบภาพเก่ากว่า 24 ชั่วโมง
        try:
            cleanup_old_r2_images()
        except Exception:
            app.logger.exception("R2 cleanup failed")

        if sent_count == 0:
            return "LINE image delivery failed", 502

        return "Image uploaded and sent", (
            200 if failed_count == 0 else 207
        )

    except Exception:
        app.logger.exception("AppWatch image upload failed")
        return "Image upload failed", 500


# =====================================
# APPWATCH MULTI-RECIPIENT NOTIFY API
# =====================================

@app.route("/appwatch/notify", methods=["POST"])
def appwatch_notify():

    # ตรวจสอบ Token
    auth = request.headers.get("Authorization", "")
    expected = f"Bearer {APPWATCH_NOTIFY_TOKEN or ''}"

    if not APPWATCH_NOTIFY_TOKEN or not hmac.compare_digest(
        auth, expected
    ):
        return {"error": "Unauthorized"}, 401

    # ตรวจสอบข้อความ
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return {"error": "Invalid JSON"}, 400

    message = data.get("message")

    if not isinstance(message, str) or not message.strip():
        return {"error": "Message is required"}, 400

    if len(message) > 5000:
        return {"error": "Message too long"}, 400

    # อ่านรายชื่อผู้รับจาก R2
    try:
        recipients = load_line_recipients()

    except Exception:
        app.logger.exception("Cannot load LINE recipients")
        return {"error": "Cannot load recipients"}, 500

    active_recipients = [
        recipient for recipient in recipients
        if isinstance(recipient, dict)
        and recipient.get("enabled") is True
        and is_valid_line_user_id(
            str(recipient.get("user_id", ""))
        )
    ]

    if not active_recipients:
        return {"error": "No active recipients"}, 409

    # ส่งข้อความให้ผู้รับทุกคน
    success_count = 0
    failed_count = 0

    for recipient in active_recipients:

        user_id = recipient["user_id"]

        try:
            line_bot_api.push_message(
                user_id,
                [
                    TextSendMessage(text=message)
                ]
            )

            success_count += 1

        except Exception:
            failed_count += 1

            app.logger.exception(
                "LINE notification failed for recipient"
            )

    app.logger.info(
        "AppWatch notification result: sent=%s failed=%s",
        success_count,
        failed_count
    )

    return {
        "success": failed_count == 0,
        "sent": success_count,
        "failed": failed_count,
        "total": len(active_recipients)
    }, 200 if failed_count == 0 else 207


@handler.add(MessageEvent, message=TextMessage)
def handle_message(event):
    user_id = getattr(event.source, "user_id", None)
    print("LINE USER ID:", user_id, flush=True)

    group_id = getattr(event.source, "group_id", None)

    if group_id:
        print("LINE GROUP ID:", group_id, flush=True)

    raw_text = event.message.text.strip()
    text = raw_text.lower()
    if not text:
        return

    # Pairing is allowed only in a private 1:1 LINE chat.
    pair_match = re.fullmatch(r"(?:ผูกบัญชี|ผูก)\s+(\d{6})", raw_text)
    if pair_match:
        source_type = getattr(event.source, "type", None)
        if source_type != "user" or not user_id or not re.fullmatch(
            r"U[0-9a-fA-F]{32}", user_id
        ):
            line_bot_api.reply_message(
                event.reply_token,
                TextSendMessage(text="กรุณาส่งรหัสผูกบัญชีในแชตส่วนตัวกับ LINE Bot เท่านั้น")
            )
            return

        code = pair_match.group(1)
        try:
            pairings = load_training_pairings()
            clean_expired_training_codes(pairings)
            pairing = pairings["pending"].pop(code, None)

            if not pairing:
                save_training_pairings(pairings)
                line_bot_api.reply_message(
                    event.reply_token,
                    TextSendMessage(
                        text="รหัสไม่ถูกต้องหรือหมดอายุแล้ว กรุณาสร้างรหัสใหม่จาก Training Assistant"
                    )
                )
                return

            client_id = pairing.get("client_id")
            if not valid_training_client_id(client_id):
                save_training_pairings(pairings)
                line_bot_api.reply_message(
                    event.reply_token,
                    TextSendMessage(text="ไม่สามารถผูกบัญชีได้ กรุณาสร้างรหัสใหม่")
                )
                return

            pairings["users"][client_id] = user_id
            pairings.setdefault("notification_enabled", {}).setdefault(
                client_id, True
            )
            save_training_pairings(pairings)
            line_bot_api.reply_message(
                event.reply_token,
                TextSendMessage(
                    text="เชื่อมต่อ Training Assistant สำเร็จแล้วครับ\nคุณจะได้รับการแจ้งเตือนการอบรมผ่าน LINE ส่วนตัวนี้"
                )
            )
            app.logger.info("Training account paired: client_id=%s", client_id)
        except Exception:
            app.logger.exception("Training LINE pairing failed")
            line_bot_api.reply_message(
                event.reply_token,
                TextSendMessage(text="ระบบผูกบัญชีขัดข้องชั่วคราว กรุณาลองใหม่อีกครั้ง")
            )
        return

    commands = (
        "รายงานkiosk", "ยอด", "รายงาน",
        "บัตรครึ่งใบ", "บัตร",
        "wifi", "ci",
        "เบอร์", "เบอ", "เบอร์โทร", "เบอร์โทรศัพท์",
        "ภาษี", "vat",
        "help", "บอท"
    )

    if text not in commands:
        return

    messages = []

    if text in ("help", "บอท"):
        messages.append(TextSendMessage(
            text=(
                "คำสั่งที่ใช้ได้:\n"
                "รายงานkiosk\n"
                "ยอด\n"
                "รายงาน\n"
                "บัตรครึ่งใบ / บัตร\n"
                "wifi / ci\n"
                "เบอร์\n"
                "ภาษี / vat\\n"
                "ผูกบัญชี 123456 (เชื่อม Training Assistant)"
            )
        ))

    elif text in ("รายงานkiosk", "ยอด", "รายงาน"):
        messages.append(TextSendMessage(
            text=(
                "📊 รายงานตู้ KIOSK\n"
                "https://smartcargo.airportthai.co.th/aotwebmanagement/reports/KisokreportComponent\n\n"
                "User: wanakorn.poa@proinside.co.th\n"
                "Password: 10101010\n\n"
                "ไปที่หัวข้อ A7 รายงาน\n"
                "เลือก รายงานประจำตู้ KIOSK\n"
                "เช็คหัวข้อย่อยที่ 1 รายงานยอดขายตู้ Kiosk เลือกเช็คทีละตู้ อย่าลืมเลือกวันให้ถูกกับวันที่เช็ค\n"
                "หัวข้อย่อยที่ 7 คือ รายงานสรุปยอดขายรายวัน เลือกตู้ทั้งหมด แล้วก็เลือกวันที่ที่จะเช็ค\n"
                "ถ้ารายงานตรงกับกระดาษ A 4 ส่งในกลุ่มทุกเที่ยงคืน ก็แจ้งว่ารายงานครบทุกตู้"
            )
        ))

    elif text in ("บัตรครึ่งใบ", "บัตร"):
        messages.append(TextSendMessage(
            text=(
                "🎫 วิธีแก้ปริ้นครึ่งใบ\n"
                "- เช็คฝาปิด\n"
                "- ปิด/เปิดเครื่องปริ้น\n"
                "- ลบ driver\n"
                "- Restart\n"
                "- เปิดสวิตซ์เครื่องปริ้น\n"
                "- ปรับค่าเป็น : ใช้ผ่านความร้อนโดยตร\n"
                "- Set ค่ากระดาษใหม่เป็น 80 mm 50 mm 0 mm 0mm รวม 4 ช่อง\n"
                "- แล้วเทสผ่าน admin ถ้าได้ก็เปิดใช้ได้ปกติครับ แต่ถ้าไม่ได้ให้เริ่มทำใหม่ที่ข้อ 1 "
            )
        ))

    elif text in ("wifi", "ci"):
        messages.append(TextSendMessage(
            text="📶 Wifi CI\nPi@FDMS464690"
        ))

    elif text in ("เบอร์", "เบอ", "เบอร์โทร", "เบอร์โทรศัพท์"):
        messages.append(TextSendMessage(
            text=(
                "📞 เบอร์ทีมงาน\n"
                "ฮอน 091-568-8414\n"
                "เบ๊บ 061-818-5046\n"
                "เวย์ 062-462-5538\n"
                "ต้นตาว 099-790-7639\n"
                "บาส 082-315-0099\n"
                "ก๊ก 098-920-0310\n"
                "ดิฟ 091-037-5913"
            )
        ))

    elif text in ("ภาษี", "vat"):
        image_url = "https://github.com/vankokeiei/line-group-bot/blob/main/LINE_NOTE_260101_1.jpg?raw=true"
        messages.append(TextSendMessage(text="📄 ตัวอย่างเอกสารภาษี"))
        messages.append(ImageSendMessage(
            original_content_url=image_url,
            preview_image_url=image_url
        ))

    line_bot_api.reply_message(event.reply_token, messages)

if __name__ == "__main__":
    app.run(port=5000)
