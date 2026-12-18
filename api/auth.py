"""Individual authentication, scrypt password hashing, sessions, CSRF, and rate limiting."""

from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
import threading
import time
from fastapi import Depends, Header, HTTPException, Request
from . import store

SESSION_COOKIE = "drishti_session"
SESSION_TTL_HOURS = 12


def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        alg, n, r, p, salt_hex, dk_hex = stored.split("$")
        if alg != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode("utf8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=32,
        )
        return hmac.compare_digest(dk.hex(), dk_hex)
    except Exception:
        return False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf8")).hexdigest()


def create_user(q, *, username: str, display_name: str, role: str, password: str, actor_id=None):
    if role not in ("admin", "command", "rescue", "resources"):
        raise ValueError("Invalid role.")
    now = store.utcnow_iso()
    uid = store.new_id("usr")
    pw_hash = hash_password(password)
    q(
        """INSERT INTO users (id, username, display_name, role, password_hash, is_active, created_at, updated_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (uid, username.strip().lower(), display_name.strip(), role, pw_hash, True, now, now),
    )
    store.record_audit(
        q,
        actor_user_id=actor_id,
        actor_role="cli" if actor_id is None else "admin",
        incident_id=None,
        action="user.created",
        entity_type="user",
        entity_id=uid,
        details={"username": username.strip().lower(), "role": role},
    )
    return uid


def create_session(q, user_id: str, ttl_hours: int = SESSION_TTL_HOURS):
    raw_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(24)
    now = store.utcnow()
    expires = now + timedelta(hours=ttl_hours)
    sid = store.new_id("ses")
    q(
        """INSERT INTO sessions (id, user_id, token_hash, csrf_token, expires_at, revoked_at, created_at, last_seen_at)
           VALUES (%s, %s, %s, %s, %s, NULL, %s, %s)""",
        (
            sid,
            user_id,
            hash_token(raw_token),
            csrf_token,
            expires.isoformat(timespec="milliseconds"),
            now.isoformat(timespec="milliseconds"),
            now.isoformat(timespec="milliseconds"),
        ),
    )
    return raw_token, csrf_token, sid, expires.isoformat(timespec="milliseconds")


def lookup_session(q, raw_token: str):
    if not raw_token:
        return None
    row = q(
        """SELECT s.id AS session_id, s.user_id, s.csrf_token, s.expires_at, s.revoked_at,
                  u.username, u.display_name, u.role, u.is_active
           FROM sessions s
           JOIN users u ON u.id = s.user_id
           WHERE s.token_hash = %s""",
        (hash_token(raw_token),),
    ).fetchone()
    if not row:
        return None
    if row["revoked_at"] is not None or not row["is_active"]:
        return None
    exp = datetime.fromisoformat(str(row["expires_at"]).replace("Z", "+00:00"))
    if exp <= store.utcnow():
        return None
    return row


def current_user(
    request: Request,
    authorization: str = Header(default=""),
    x_csrf_token: str = Header(default=""),
):
    bearer = ""
    if authorization.startswith("Bearer "):
        bearer = authorization.removeprefix("Bearer ").strip()
    cookie_token = request.cookies.get(SESSION_COOKIE, "")
    raw_token = bearer or cookie_token
    if not raw_token:
        raise HTTPException(401, "Authentication required")
    using_cookie = bool(cookie_token and not bearer)
    with store.connect(False) as q:
        sess = lookup_session(q, raw_token)
    if not sess:
        raise HTTPException(401, "Invalid, expired, or revoked session")
    if using_cookie and request.method not in ("GET", "HEAD", "OPTIONS"):
        if not x_csrf_token or not hmac.compare_digest(x_csrf_token, sess["csrf_token"]):
            raise HTTPException(403, "CSRF token validation failed")
    return {
        "id": sess["user_id"],
        "username": sess["username"],
        "display_name": sess["display_name"],
        "role": sess["role"],
        "session_id": sess["session_id"],
        "csrf_token": sess["csrf_token"],
    }


def require_roles(*roles):
    def _dep(user=Depends(current_user)):
        if user["role"] not in roles and user["role"] != "admin":
            raise HTTPException(403, "Insufficient role permissions")
        return user

    return _dep


def check_incident_access(q, user, incident_id: str, required_roles=None):
    if user["role"] == "admin":
        return True
    row = q(
        "SELECT role FROM incident_memberships WHERE incident_id=%s AND user_id=%s",
        (incident_id, user["id"]),
    ).fetchone()
    if not row:
        raise HTTPException(403, "Access denied for this incident")
    if required_roles and row["role"] not in required_roles and user["role"] not in required_roles:
        raise HTTPException(403, "Insufficient incident role")
    return True


def accessible_incident_ids(q, user) -> list[str] | None:
    if user["role"] == "admin":
        return None
    rows = q(
        "SELECT incident_id FROM incident_memberships WHERE user_id=%s",
        (user["id"],),
    ).fetchall()
    return [r["incident_id"] for r in rows]


def allowed_origins():
    raw = store.settings().get(
        "ALLOWED_ORIGINS",
        "http://127.0.0.1:8000,http://localhost:8000,http://127.0.0.1:5173,http://localhost:5173",
    )
    return {o.strip().rstrip("/") for o in raw.split(",") if o.strip()}


def validate_ws_origin(origin: str | None) -> bool:
    if not origin:
        # Allow non-browser test clients without an Origin header; browsers always send Origin.
        return True
    return origin.strip().rstrip("/") in allowed_origins()


def redact_audit_details(details: dict) -> dict:
    sensitive = {"contact_pref", "latitude", "longitude", "tracking_hash", "password_hash", "token_hash"}
    out = {}
    for k, v in (details or {}).items():
        if k in sensitive:
            out[k] = "[REDACTED]"
        elif isinstance(v, dict):
            out[k] = redact_audit_details(v)
        else:
            out[k] = v
    return out


class RateLimiter:
    """Sliding-window rate limiter returning 429 instead of silently dropping submissions."""

    def __init__(self, limit: int = 30, window_seconds: int = 60):
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str):
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                retry = max(1, int(self.window - (now - q[0])))
                raise HTTPException(
                    429,
                    f"Rate limit exceeded. Retry after {retry} seconds.",
                    headers={"Retry-After": str(retry)},
                )
            q.append(now)

    def reset(self):
        with self._lock:
            self._hits.clear()
