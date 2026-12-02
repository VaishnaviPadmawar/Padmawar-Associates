import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from collections.abc import Iterator
from contextlib import contextmanager
from csv import writer
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from urllib.parse import unquote, urlsplit
import mimetypes


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DATABASE = DATA_DIR / "enquiries.sqlite3"
SESSION_LIFETIME = timedelta(hours=8)
MAX_BODY_BYTES = 32_768
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RATE_LIMIT_LOCK = threading.Lock()
RATE_LIMIT_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
ALLOWED_STATUSES = {"new", "contacted", "closed"}
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "").lower() in {"1", "true", "yes"}
TRUST_PROXY = os.environ.get("TRUST_PROXY", "").lower() in {"1", "true", "yes"}


def connect_database() -> sqlite3.Connection:
    connection = sqlite3.connect(DATABASE, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


@contextmanager
def database_connection() -> Iterator[sqlite3.Connection]:
    connection = connect_database()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    with database_connection() as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS enquiries (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                message TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'new'
                    CHECK (status IN ('new', 'contacted', 'closed')),
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS enquiries_created_at
                ON enquiries (created_at DESC);
            CREATE TABLE IF NOT EXISTS admin_sessions (
                token_hash TEXT PRIMARY KEY,
                expires_at TEXT NOT NULL
            );
            """
        )


def rate_limit_allowed(key: str, limit: int, window_seconds: int) -> bool:
    now = time.monotonic()
    with RATE_LIMIT_LOCK:
        attempts = RATE_LIMIT_BUCKETS[key]
        while attempts and now - attempts[0] >= window_seconds:
            attempts.popleft()
        if len(attempts) >= limit:
            return False
        attempts.append(now)
        return True


def safe_compare(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


class WebsiteHandler(BaseHTTPRequestHandler):
    server_version = "PadmawarSite"
    sys_version = ""

    def log_message(self, format_string: str, *args: object) -> None:
        print(f"{self.address_string()} - {format_string % args}")

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' https://fonts.googleapis.com https://cdnjs.cloudflare.com; "
            "font-src 'self' https://fonts.gstatic.com https://cdnjs.cloudflare.com data:; "
            "img-src 'self' data:; media-src 'self'; connect-src 'self'; "
            "frame-src https://www.google.com/maps/; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
        )
        super().end_headers()

    def send_json(self, status: HTTPStatus, payload: dict[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def client_ip(self) -> str:
        if TRUST_PROXY and self.headers.get("X-Forwarded-For"):
            return self.headers["X-Forwarded-For"].split(",", 1)[0].strip()
        return self.client_address[0]

    def read_json(self) -> dict[str, object] | None:
        content_length = self.headers.get("Content-Length")
        if content_length is None:
            self.send_json(HTTPStatus.LENGTH_REQUIRED, {"error": "A request body is required."})
            return None
        try:
            length = int(content_length)
        except ValueError:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid content length."})
            return None
        if length < 1 or length > MAX_BODY_BYTES:
            self.send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Request body is too large."})
            return None
        if self.headers.get_content_type() != "application/json":
            self.send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Send data as JSON."})
            return None
        try:
            payload = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Request body must be valid JSON."})
            return None
        if not isinstance(payload, dict):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Request body must be a JSON object."})
            return None
        return payload

    def require_same_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            self.send_json(HTTPStatus.FORBIDDEN, {"error": "Request origin could not be verified."})
            return False
        parsed_origin = urlsplit(origin)
        if parsed_origin.netloc.lower() != self.headers.get("Host", "").lower():
            self.send_json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin request rejected."})
            return False
        return True

    def get_session_token(self) -> str | None:
        cookie_header = self.headers.get("Cookie")
        if not cookie_header:
            return None
        cookies = SimpleCookie()
        try:
            cookies.load(cookie_header)
        except CookieError:
            return None
        session_cookie = cookies.get("padmawar_admin")
        return session_cookie.value if session_cookie else None

    def session_is_valid(self) -> bool:
        token = self.get_session_token()
        if not token:
            return False
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = datetime.now(timezone.utc).isoformat()
        with database_connection() as connection:
            session = connection.execute(
                "SELECT 1 FROM admin_sessions WHERE token_hash = ? AND expires_at > ?",
                (token_hash, now),
            ).fetchone()
            connection.execute("DELETE FROM admin_sessions WHERE expires_at <= ?", (now,))
        return session is not None

    def authorized(self) -> bool:
        if not self.session_is_valid():
            if self.get_session_token():
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "Your session expired. Please sign in again."})
            else:
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "Please sign in to continue."})
            return False
        return True

    def do_GET(self) -> None:
        path = unquote(urlsplit(self.path).path)
        if path == "/api/health":
            self.send_json(HTTPStatus.OK, {"status": "ok"})
            return
        if path == "/api/admin/session":
            self.send_json(HTTPStatus.OK, {"authenticated": self.session_is_valid()})
            return
        if path == "/api/admin/leads":
            if not self.authorized():
                return
            self.get_leads()
            return
        if path == "/api/admin/export.csv":
            if not self.authorized():
                return
            self.export_leads()
            return
        if path == "/admin":
            self.serve_static("/admin.html")
            return
        self.serve_static(path)

    def set_session_cookie(self, token: str, max_age: int) -> None:
        cookie = f"padmawar_admin={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}"
        if COOKIE_SECURE:
            cookie += "; Secure"
        self.send_header("Set-Cookie", cookie)

    def do_HEAD(self) -> None:
        self.serve_static(unquote(urlsplit(self.path).path), send_body=False)

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/leads":
            self.create_lead()
            return
        if path == "/api/admin/login":
            self.login()
            return
        if path == "/api/admin/logout":
            if not self.require_same_origin() or not self.authorized():
                return
            token = self.get_session_token()
            if token:
                token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
                with database_connection() as connection:
                    connection.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (token_hash,))
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.set_session_cookie("", 0)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return
        self.send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})

    def do_PATCH(self) -> None:
        match = re.fullmatch(r"/api/admin/leads/([0-9a-f]{32})", urlsplit(self.path).path)
        if not match:
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found."})
            return
        if not self.require_same_origin() or not self.authorized():
            return
        payload = self.read_json()
        if payload is None:
            return
        status = payload.get("status")
        if not isinstance(status, str) or status not in ALLOWED_STATUSES:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Choose a valid enquiry status."})
            return
        with database_connection() as connection:
            cursor = connection.execute(
                "UPDATE enquiries SET status = ? WHERE id = ?",
                (status, match.group(1)),
            )
        if cursor.rowcount == 0:
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Enquiry not found."})
            return
        self.send_json(HTTPStatus.OK, {"status": status})

    def create_lead(self) -> None:
        client_ip = self.client_ip()
        if not rate_limit_allowed(f"lead:{client_ip}", 5, 600):
            self.send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Please wait before sending another enquiry."})
            return
        payload = self.read_json()
        if payload is None:
            return
        if payload.get("website"):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Unable to accept this enquiry."})
            return

        name = payload.get("name")
        email = payload.get("email")
        message = payload.get("message")
        if not all(isinstance(value, str) for value in (name, email, message)):
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Name, email and project details are required."})
            return
        name, email, message = name.strip(), email.strip(), message.strip()
        if not name or len(name) > 100:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Name must be between 1 and 100 characters."})
            return
        if not EMAIL_PATTERN.fullmatch(email) or len(email) > 254:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Enter a valid email address."})
            return
        if not message or len(message) > 5000:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": "Project details must be between 1 and 5,000 characters."})
            return

        lead_id = secrets.token_hex(16)
        created_at = datetime.now(timezone.utc).isoformat()
        with database_connection() as connection:
            connection.execute(
                "INSERT INTO enquiries (id, name, email, message, created_at) VALUES (?, ?, ?, ?, ?)",
                (lead_id, name, email, message, created_at),
            )
        self.send_json(
            HTTPStatus.CREATED,
            {"message": "Thank you. Your enquiry has been received.", "id": lead_id},
        )

    def login(self) -> None:
        if not self.require_same_origin():
            return
        client_ip = self.client_ip()
        if not rate_limit_allowed(f"login:{client_ip}", 5, 300):
            self.send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "Too many sign-in attempts. Try again later."})
            return
        payload = self.read_json()
        if payload is None:
            return
        password = payload.get("password")
        if not ADMIN_PASSWORD or not isinstance(password, str) or not safe_compare(password, ADMIN_PASSWORD):
            self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "Incorrect password."})
            return

        token = secrets.token_urlsafe(32)
        expires_at = (datetime.now(timezone.utc) + SESSION_LIFETIME).isoformat()
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with database_connection() as connection:
            connection.execute(
                "INSERT INTO admin_sessions (token_hash, expires_at) VALUES (?, ?)",
                (token_hash, expires_at),
            )
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.set_session_cookie(token, int(SESSION_LIFETIME.total_seconds()))
        body = b'{"message":"Signed in."}'
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def get_leads(self) -> None:
        with database_connection() as connection:
            rows = connection.execute(
                """
                SELECT id, name, email, message, status, created_at
                FROM enquiries
                ORDER BY created_at DESC
                LIMIT 500
                """
            ).fetchall()
        self.send_json(HTTPStatus.OK, {"leads": [dict(row) for row in rows]})

    def export_leads(self) -> None:
        with database_connection() as connection:
            rows = connection.execute(
                """
                SELECT id, name, email, message, status, created_at
                FROM enquiries
                ORDER BY created_at DESC
                """
            ).fetchall()
        output = StringIO(newline="")
        csv_writer = writer(output)
        csv_writer.writerow(("ID", "Name", "Email", "Project details", "Status", "Received at (UTC)"))
        csv_writer.writerows(tuple(self.csv_safe(value) for value in row) for row in rows)
        body = output.getvalue().encode("utf-8-sig")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", 'attachment; filename="padmawar-enquiries.csv"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def csv_safe(value: object) -> object:
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    def serve_static(self, request_path: str, send_body: bool = True) -> None:
        if request_path == "/":
            request_path = "/index.html"
        relative = Path(request_path.lstrip("/"))
        if relative.is_absolute() or any(part.startswith(".") for part in relative.parts):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if any(part in {"data", "server.py"} for part in relative.parts):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        resolved = (ROOT / relative).resolve()
        if not resolved.is_relative_to(ROOT) or not resolved.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        mime_type, _ = mimetypes.guess_type(resolved.name)
        if mime_type is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            body = resolved.read_bytes()
        except OSError:
            self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime_type}; charset=utf-8" if mime_type.startswith("text/") else mime_type)
        self.send_header("Cache-Control", "no-cache" if resolved.suffix in {".html", ".js"} else "public, max-age=3600")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if send_body:
            self.wfile.write(body)


def main() -> None:
    initialize_database()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), WebsiteHandler)
    print(f"Padmawar Associates is available at http://{host}:{port}")
    if not ADMIN_PASSWORD:
        print("Admin sign-in is disabled until ADMIN_PASSWORD is set.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
