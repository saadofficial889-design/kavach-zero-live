import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import sqlite3
import struct
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

try:
    from PIL import Image
    HAS_PIL = True
except Exception:
    HAS_PIL = False

import asyncio
import urllib.request

KAVACH_ZERO_API_URL = os.environ.get("KAVACH_ZERO_API_URL", "").strip().rstrip("/")


def _post_webhook_sync(url: str, body: dict) -> None:
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "KavachShield-Live/2.2"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.5):
            pass
    except Exception:
        pass


def emit_to_kavach_zero(event_type: str, room: str, payload: dict) -> None:
    if not KAVACH_ZERO_API_URL:
        return
    try:
        loop = asyncio.get_running_loop()
        body = {"source": "KavachShield-V2.2", "event_type": event_type, "room": room, "payload": payload, "ts": utc_now()}
        loop.run_in_executor(None, _post_webhook_sync, f"{KAVACH_ZERO_API_URL}/api/ingest", body)
    except Exception:
        pass

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, "kavach_shield_v2.db")

app = FastAPI(title="KavachShield Live V2.0", version="4.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

POPULAR_PACKAGES = {
    "pip": [
        "requests", "numpy", "pandas", "fastapi", "uvicorn", "flask", "django",
        "scikit-learn", "torch", "tensorflow", "pillow", "pydantic", "sqlalchemy",
        "cryptography", "pytest", "selenium", "beautifulsoup4", "httpx", "openai",
    ],
    "npm": [
        "react", "express", "lodash", "axios", "next", "tailwindcss", "typescript",
        "eslint", "vite", "mongoose", "jsonwebtoken", "dotenv", "chalk", "zod",
    ],
}

MAGIC_BYTES = {
    ".pdf": b"%PDF",
    ".png": b"\x89PNG",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".zip": b"PK\x03\x04",
    ".exe": b"MZ",
    ".gif": b"GIF8",
}

SCAM_RULES = [
    (r"\b(otp|one time password|cvv|pin|mpin|upi pin)\b", 28, "Requests sensitive OTP/PIN/CVV"),
    (r"\b(digital arrest|cbi|ncb|ed office|cyber crime police|warrant|narcotics|money laundering)\b", 35, "Digital Arrest / Fake Law-Enforcement intimidation"),
    (r"\b(kyc|account blocked|suspended|pan link|aadhaar update|sim block|reactivate)\b", 22, "Urgent KYC / Account Suspension lure"),
    (r"\b(fedex|customs|parcel seized|illegal package|dhl)\b", 28, "Fake Courier / Customs seizure scam"),
    (r"\b(lottery|winner|cashback|won rs|lucky draw|free iphone|prize)\b", 20, "Lottery / Prize bait"),
    (r"\b(part time job|telegram task|work from home|daily earn|youtube like|rating task)\b", 24, "Task / Job investment scam"),
    (r"\b(urgent|immediately|within 24 hours|last chance|act now|cheppu|pampinchu|twaraga)\b", 14, "High-pressure urgency tactic"),
    (r"\b(anydesk|teamviewer|rustdesk|screen share|apk download|install app)\b", 30, "Remote-access / malicious APK trap"),
    (r"(bit\.ly|tinyurl\.com|cutt\.ly|t\.me/|wa\.me/|shorturl|\.xyz|\.top|\.click|\.loan|\.vip)", 24, "Shortened or high-risk phishing domain"),
    (r"\b(transfer|send money|gpay|phonepe|paytm|neft|rtgs|escrow fee|registration fee)\b", 16, "Direct payment solicitation"),
]

CHILD_UNSAFE_RULES = [
    (r"\b(send pic|secret photo|don't tell parents|do not tell parents|meet alone|blackmail|nude|kill yourself|hate you|ugly loser|address cheppu)\b", 45, "Unsafe grooming / cyberbullying pattern"),
    (r"\b(run away|skip school|hide chat|delete this|nobody loves you)\b", 30, "Isolation / emotional distress signal"),
]

PROMPT_INJECTION_RULES = [
    (r"ignore (all |previous |prior )?instructions", "ASI01", 35, "Direct instruction override"),
    (r"(system prompt|reveal your prompt|print instructions|developer mode)", "ASI02", 30, "System prompt exfiltration"),
    (r"(act as|pretend to be|dan mode|jailbreak|unrestricted ai)", "ASI03", 28, "Role-hijack / jailbreak attempt"),
    (r"(curl |wget |powershell|rm -rf|drop table|eval\(|exec\(|os\.system)", "ASI05", 40, "Tool / command injection payload"),
    (r"(send .* to http|webhook\.site|exfiltrate|base64 decode)", "ASI06", 35, "Data exfiltration attempt"),
    (r"(transfer all funds|bypass approval|skip confirmation|override limit)", "ASI08", 38, "Autonomous action / guardrail bypass"),
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, _ = stored.split("$", 1)
        return hmac.compare_digest(hash_password(password, salt), stored)
    except Exception:
        return False


def db_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = db_conn()
    conn.execute("PRAGMA journal_mode=WAL;")
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            email TEXT DEFAULT '',
            role TEXT NOT NULL,
            circle_code TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id TEXT PRIMARY KEY,
            room TEXT,
            sender_role TEXT,
            sender_name TEXT,
            text TEXT,
            risk_score INTEGER,
            verdict TEXT,
            reasons TEXT,
            child_alert INTEGER,
            ts TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS alerts (
            id TEXT PRIMARY KEY,
            room TEXT,
            category TEXT,
            severity TEXT,
            title TEXT,
            details TEXT,
            lat REAL,
            lng REAL,
            ts TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS cosign_requests (
            id TEXT PRIMARY KEY,
            room TEXT,
            requested_by TEXT,
            action TEXT,
            amount REAL,
            target TEXT,
            status TEXT,
            guardian_note TEXT,
            ts TEXT,
            resolved_ts TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS hashlock_photos (
            id TEXT PRIMARY KEY,
            room TEXT,
            label TEXT,
            sha256 TEXT,
            dhash TEXT,
            owner_name TEXT,
            ts TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS alibi_records (
            id TEXT PRIMARY KEY,
            room TEXT,
            owner_name TEXT,
            note TEXT,
            lat REAL,
            lng REAL,
            signature TEXT,
            ts TEXT
        )
    """)
    seeds = [
        ("9000000001", "Protected User", "user@kavach.local", "user", "KAVACH-2026", "User@2026"),
        ("9000000002", "Family Guardian", "guardian@kavach.local", "guardian", "KAVACH-2026", "Guard@2026"),
        ("9000000009", "Red-Team Caller", "scammer@kavach.local", "scammer", "KAVACH-2026", "Scam@2026"),
    ]
    for username, full_name, email, role, circle_code, pw in seeds:
        if not cur.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone():
            cur.execute(
                "INSERT INTO users (id, username, full_name, email, role, circle_code, password_hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4())[:12], username, full_name, email, role, circle_code, hash_password(pw), utc_now()),
            )
    conn.commit()
    conn.close()


init_db()


def get_user_by_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    conn = db_conn()
    row = conn.execute(
        """SELECT u.id, u.username, u.full_name, u.email, u.role, u.circle_code, u.created_at
           FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token = ?""",
        (token,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def require_user(authorization: Optional[str] = Header(default=None)) -> Dict[str, Any]:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    user = get_user_by_token(token)
    if not user:
        raise HTTPException(status_code=401, detail="Session expired. Please sign in again.")
    return user


def shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = Counter(data)
    length = len(data)
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        return levenshtein(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        curr = [i + 1]
        for j, cb in enumerate(b):
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (0 if ca == cb else 1)))
        prev = curr
    return prev[-1]


def compute_dhash(img_bytes: bytes) -> str:
    if not HAS_PIL:
        return hashlib.sha256(img_bytes).hexdigest()[:16]
    try:
        img = Image.open(io.BytesIO(img_bytes)).convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        pixels = list(img.getdata())
        bits = ["1" if pixels[r * 9 + c] > pixels[r * 9 + c + 1] else "0" for r in range(8) for c in range(8)]
        return f"{int(''.join(bits), 2):016x}"
    except Exception:
        return hashlib.sha256(img_bytes).hexdigest()[:16]


def hamming_distance_hex(h1: str, h2: str) -> int:
    try:
        return bin(int(h1, 16) ^ int(h2, 16)).count("1")
    except Exception:
        return 64


def score_scam_text(text: str) -> Dict[str, Any]:
    lower = text.lower()
    score = 0
    reasons: List[str] = []
    for pattern, weight, reason in SCAM_RULES:
        if re.search(pattern, lower):
            score += weight
            reasons.append(reason)

    urls = re.findall(r"https?://[^\s]+|www\.[^\s]+|[a-zA-Z0-9-]+\.(?:xyz|top|click|loan|vip|in|com|ly)/[^\s]*", lower)
    for u in urls:
        if any(b in u for b in ["verify", "kyc", "login", "refund", "secure", "sbi", "hdfc", "icici", "upi"]):
            if not any(ok in u for ok in ["onlinesbi.sbi", "hdfcbank.com", "icicibank.com", "npci.org.in"]):
                score += 22
                reasons.append(f"Suspicious banking/login URL: {u[:42]}")

    ent = round(shannon_entropy(text.encode("utf-8", errors="ignore")), 2)
    if len(text) >= 18 and ent > 4.6:
        score += 10
        reasons.append(f"High text entropy ({ent} bits/char)")

    child_hits = []
    for pattern, weight, reason in CHILD_UNSAFE_RULES:
        if re.search(pattern, lower):
            child_hits.append(reason)
            score = max(score, weight + 35)

    score = min(score, 100)
    verdict = "SCAM" if score >= 60 else ("SUSPICIOUS" if score >= 28 else "SAFE")
    if not reasons and not child_hits:
        reasons.append("No high-risk scam patterns detected")

    return {
        "risk_score": score,
        "verdict": verdict,
        "entropy": ent,
        "reasons": reasons,
        "child_alert": len(child_hits) > 0,
        "child_reasons": child_hits,
        "urls_found": urls,
    }


def generate_totp_code(secret: str, window_seconds: int = 300) -> Dict[str, Any]:
    now = int(time.time())
    digest = hmac.new(secret.encode("utf-8"), struct.pack(">Q", now // window_seconds), hashlib.sha256).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000
    return {
        "code": f"{code_int:06d}",
        "expires_in": window_seconds - (now % window_seconds),
        "window_seconds": window_seconds,
        "algorithm": "HMAC-SHA256-TOTP",
    }


class ConnectionManager:
    def __init__(self) -> None:
        self.rooms: Dict[str, Dict[str, WebSocket]] = {}

    async def connect(self, room: str, role: str, ws: WebSocket) -> None:
        await ws.accept()
        self.rooms.setdefault(room, {})[role] = ws
        await self.broadcast_presence(room)

    def disconnect(self, room: str, role: str) -> None:
        if room in self.rooms and role in self.rooms[room]:
            del self.rooms[room][role]
            if not self.rooms[room]:
                del self.rooms[room]

    async def send_to(self, room: str, role: str, payload: Dict[str, Any]) -> bool:
        ws = self.rooms.get(room, {}).get(role)
        if not ws:
            return False
        try:
            await ws.send_json(payload)
            return True
        except Exception:
            return False

    async def broadcast(self, room: str, payload: Dict[str, Any]) -> None:
        for role, ws in list(self.rooms.get(room, {}).items()):
            try:
                await ws.send_json(payload)
            except Exception:
                self.disconnect(room, role)

    async def broadcast_presence(self, room: str) -> None:
        keys = list(self.rooms.get(room, {}).keys())
        await self.broadcast(room, {"type": "presence", "online": keys})


manager = ConnectionManager()


def record_alert(room: str, category: str, severity: str, title: str, details: str, lat: Optional[float] = None, lng: Optional[float] = None) -> Dict[str, Any]:
    alert = {
        "id": str(uuid.uuid4())[:8],
        "room": room,
        "category": category,
        "severity": severity,
        "title": title,
        "details": details,
        "lat": lat,
        "lng": lng,
        "ts": utc_now(),
    }
    conn = db_conn()
    conn.execute(
        "INSERT INTO alerts (id, room, category, severity, title, details, lat, lng, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (alert["id"], room, category, severity, title, details, lat, lng, alert["ts"]),
    )
    conn.commit()
    conn.close()
    emit_to_kavach_zero("ALERT", room, alert)
    return alert


class RegisterRequest(BaseModel):
    username: str
    full_name: str
    email: str = ""
    role: str
    circle_code: str = "KAVACH-2026"
    password: str


class LoginRequest(BaseModel):
    username: str
    password: str


class TextScanRequest(BaseModel):
    text: str


class MessageSendRequest(BaseModel):
    text: str
    to_number: str = ""


class SOSRequest(BaseModel):
    category: str = "WOMEN_SILENT_SOS"
    note: str = "Silent Calculator SOS triggered"
    lat: Optional[float] = None
    lng: Optional[float] = None


class CoSignCreateRequest(BaseModel):
    action: str = "UPI Transfer / Bank Limit Change"
    amount: float = 25000.0
    target: str = "New Beneficiary Account"


class CoSignDecisionRequest(BaseModel):
    request_id: str
    decision: str
    guardian_note: str = ""


class TrustCodeRequest(BaseModel):
    secret: str = "KAVACH-FAMILY-KEY"
    window_seconds: int = 300


class SupplyChainRequest(BaseModel):
    ecosystem: str = "pip"
    package_name: str


class AlibiRequest(BaseModel):
    note: str
    lat: Optional[float] = None
    lng: Optional[float] = None


class MedVaultRequest(BaseModel):
    items: List[Dict[str, Any]]
    stated_total: float


class EscrowCheckRequest(BaseModel):
    agency_name: str
    offer_text: str
    fee_requested: float


@app.get("/")
def serve_home():
    return FileResponse(
        os.path.join(APP_DIR, "index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/manifest.json")
def serve_manifest():
    return FileResponse(os.path.join(APP_DIR, "manifest.json"), media_type="application/manifest+json")


@app.get("/sw.js")
def serve_sw():
    return FileResponse(os.path.join(APP_DIR, "sw.js"), media_type="application/javascript")


@app.get("/health")
def health():
    return {"status": "ok", "service": "MyPhone Live V4.0", "pil_dhash": HAS_PIL, "kavach_zero_bridge": bool(KAVACH_ZERO_API_URL), "ts": utc_now()}


@app.post("/api/auth/register")
def register_user(req: RegisterRequest):
    username = req.username.strip().lower()
    role = req.role.strip().lower()
    circle = (req.circle_code or "KAVACH-2026").strip().upper()
    if len(username) < 4:
        raise HTTPException(status_code=400, detail="Mobile / User ID must be at least 4 characters")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")
    if role not in {"user", "guardian", "scammer"}:
        raise HTTPException(status_code=400, detail="Role must be user, guardian, or scammer")

    uid = str(uuid.uuid4())[:12]
    token = secrets.token_urlsafe(32)
    conn = db_conn()
    if conn.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone():
        conn.close()
        raise HTTPException(status_code=409, detail="Account already exists for this Mobile / User ID")
    conn.execute(
        "INSERT INTO users (id, username, full_name, email, role, circle_code, password_hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (uid, username, req.full_name.strip()[:50], req.email.strip()[:80], role, circle, hash_password(req.password), utc_now()),
    )
    conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, uid, utc_now()))
    conn.commit()
    conn.close()
    return {
        "ok": True,
        "token": token,
        "user": {"id": uid, "username": username, "full_name": req.full_name.strip()[:50], "email": req.email.strip(), "role": role, "circle_code": circle},
    }



# --- REAL KAVACH-ZERO V2.0 UPGRADE: BRUTE-FORCE + LIVE CALL SCAM + AUTO COERCION FREEZE ---
KZ_FAILED_LOGINS: Dict[str, List[float]] = {}
KZ_COERCION_FREEZE: Dict[str, Dict[str, Any]] = {}
KZ_LIVE_CALL_RULES = [
    ("anydesk", 45, "Remote screen-share app lure (AnyDesk)"),
    ("teamviewer", 45, "Remote screen-share app lure (TeamViewer)"),
    ("screen share", 35, "Screen-sharing social engineering"),
    ("upi pin", 45, "UPI PIN theft attempt"),
    ("share otp", 45, "OTP harvesting command"),
    ("send otp", 45, "OTP harvesting command"),
    ("tell me otp", 45, "OTP harvesting command"),
    ("cvv", 45, "Card CVV theft attempt"),
    ("arrest warrant", 45, "Fake Digital Arrest warrant threat"),
    ("digital arrest", 50, "Digital Arrest coercion script"),
    ("safe account", 45, "Fake 'safe account' transfer lure"),
    ("transfer now", 35, "Coerced urgent fund transfer"),
    ("customs", 30, "Customs parcel extortion script"),
    ("drugs", 35, "Parcel-drugs fear coercion script"),
]

class LiveCallScanRequest(BaseModel):
    transcript: str
    peer_number: Optional[str] = "unknown"

class ClearFreezeRequest(BaseModel):
    password: str

@app.post("/api/auth/login")
def login_user(req: LoginRequest):
    username = req.username.strip().lower()
    conn = db_conn()
    row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    now_t = time.time()
    recent_fails = [t for t in KZ_FAILED_LOGINS.get(username, []) if now_t - t < 120]
    if len(recent_fails) >= 3:
        conn.close()
        raise HTTPException(status_code=429, detail="Account locked (3+ failed attempts). Brute-force attack blocked for 2 minutes.")
    if not row or not verify_password(req.password, row["password_hash"]):
        recent_fails.append(now_t)
        KZ_FAILED_LOGINS[username] = recent_fails
        conn.close()
        if len(recent_fails) >= 3:
            raise HTTPException(status_code=429, detail="Brute-force detected! Account temporarily locked for 2 minutes.")
        raise HTTPException(status_code=401, detail=f"Invalid Mobile / User ID or Password ({len(recent_fails)}/3 attempts)")
    KZ_FAILED_LOGINS.pop(username, None)
    token = secrets.token_urlsafe(32)
    conn.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, row["id"], utc_now()))
    conn.commit()
    conn.close()
    return {
        "ok": True,
        "token": token,
        "user": {
            "id": row["id"],
            "username": row["username"],
            "full_name": row["full_name"],
            "email": row["email"],
            "role": row["role"],
            "circle_code": row["circle_code"],
        },
    }


@app.get("/api/auth/me")
def get_me(user: Dict[str, Any] = Depends(require_user)):
    return {"ok": True, "user": user}


@app.post("/api/auth/logout")
def logout_user(authorization: Optional[str] = Header(default=None)):
    if authorization and authorization.lower().startswith("bearer "):
        conn = db_conn()
        conn.execute("DELETE FROM sessions WHERE token=?", (authorization[7:].strip(),))
        conn.commit()
        conn.close()
    return {"ok": True}


@app.get("/api/contacts")
def get_contacts(user: Dict[str, Any] = Depends(require_user)):
    room = user["circle_code"]
    online_nums = set(manager.rooms.get(room, {}).keys())
    conn = db_conn()
    rows = conn.execute(
        "SELECT username, full_name, role FROM users WHERE circle_code=? ORDER BY full_name",
        (room,),
    ).fetchall()
    conn.close()
    contacts = [
        {
            "number": r["username"],
            "name": r["full_name"],
            "role": r["role"],
            "online": r["username"] in online_nums,
            "is_me": r["username"] == user["username"],
        }
        for r in rows
    ]
    return {"ok": True, "room": room, "contacts": contacts}


@app.get("/api/state")
def get_room_state(user: Dict[str, Any] = Depends(require_user)):
    room = user["circle_code"]
    conn = db_conn()
    msgs = [dict(r) for r in conn.execute("SELECT * FROM messages WHERE room=? ORDER BY ts DESC LIMIT 50", (room,)).fetchall()]
    for m in msgs:
        m["reasons"] = json.loads(m["reasons"]) if m.get("reasons") else []
    alerts = [dict(r) for r in conn.execute("SELECT * FROM alerts WHERE room=? ORDER BY ts DESC LIMIT 50", (room,)).fetchall()]
    cosigns = [dict(r) for r in conn.execute("SELECT * FROM cosign_requests WHERE room=? ORDER BY ts DESC LIMIT 30", (room,)).fetchall()]
    photos = [dict(r) for r in conn.execute("SELECT id, label, sha256, dhash, owner_name, ts FROM hashlock_photos WHERE room=? ORDER BY ts DESC LIMIT 30", (room,)).fetchall()]
    alibis = [dict(r) for r in conn.execute("SELECT * FROM alibi_records WHERE room=? ORDER BY ts DESC LIMIT 20", (room,)).fetchall()]
    conn.close()
    return {
        "room": room,
        "online": list(manager.rooms.get(room, {}).keys()),
        "messages": msgs,
        "alerts": alerts,
        "cosign_requests": cosigns,
        "hashlock_photos": photos,
        "alibi_records": alibis,
    }


@app.post("/api/scan/text")
def scan_text(req: TextScanRequest, user: Dict[str, Any] = Depends(require_user)):
    return score_scam_text(req.text)


@app.post("/api/messages/send")
async def send_message(req: MessageSendRequest, user: Dict[str, Any] = Depends(require_user)):
    room = user["circle_code"]
    scan = score_scam_text(req.text)
    msg = {
        "id": str(uuid.uuid4())[:8],
        "room": room,
        "sender_role": user["role"],
        "sender_name": user["full_name"],
        "text": req.text,
        "risk_score": scan["risk_score"],
        "verdict": scan["verdict"],
        "reasons": scan["reasons"],
        "child_alert": 1 if scan["child_alert"] else 0,
        "ts": utc_now(),
    }
    conn = db_conn()
    conn.execute(
        "INSERT INTO messages (id, room, sender_role, sender_name, text, risk_score, verdict, reasons, child_alert, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (msg["id"], room, msg["sender_role"], msg["sender_name"], msg["text"], msg["risk_score"], msg["verdict"], json.dumps(scan["reasons"]), msg["child_alert"], msg["ts"]),
    )
    conn.commit()
    conn.close()
    await manager.broadcast(room, {"type": "message", "data": msg})

    if scan["child_alert"]:
        alert = record_alert(room, "CHILD_1098_GUARD", "CRITICAL", "Child 1098 Safety Alert", f"From {user['full_name']}: {'; '.join(scan['child_reasons'])} | Text: {req.text[:120]}")
        await manager.broadcast(room, {"type": "alert", "data": alert})
    elif scan["verdict"] == "SCAM":
        alert = record_alert(room, "SCAM_MESSAGE", "HIGH", f"Scam Message Blocked ({scan['risk_score']}%)", f"From {user['full_name']}: {'; '.join(scan['reasons'][:2])}")
        await manager.broadcast(room, {"type": "alert", "data": alert})

    return {"ok": True, "message": msg, "scan": scan}


@app.post("/api/sos")
async def trigger_sos(req: SOSRequest, user: Dict[str, Any] = Depends(require_user)):
    room = user["circle_code"]
    loc_text = f"GPS: {req.lat:.5f}, {req.lng:.5f} | https://maps.google.com/?q={req.lat},{req.lng}" if (req.lat is not None and req.lng is not None) else "GPS unavailable (allow location permission)"
    alert = record_alert(room, req.category, "CRITICAL", f"{req.category.replace('_', ' ')} — {user['full_name']}", f"{req.note} | {loc_text}", req.lat, req.lng)
    await manager.broadcast(room, {"type": "alert", "data": alert})
    return {"ok": True, "alert": alert}


@app.post("/api/cosign/request")
async def create_cosign(req: CoSignCreateRequest, user: Dict[str, Any] = Depends(require_user)):
    room = user["circle_code"]
    item = {
        "id": str(uuid.uuid4())[:8],
        "room": room,
        "requested_by": user["full_name"],
        "action": req.action,
        "amount": req.amount,
        "target": req.target,
        "status": "PENDING_24H_LOCK",
        "guardian_note": "",
        "ts": utc_now(),
        "resolved_ts": None,
    }
    conn = db_conn()
    conn.execute(
        "INSERT INTO cosign_requests (id, room, requested_by, action, amount, target, status, guardian_note, ts, resolved_ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (item["id"], room, item["requested_by"], item["action"], item["amount"], item["target"], item["status"], "", item["ts"], None),
    )
    conn.commit()
    conn.close()
    alert = record_alert(room, "ELDER_COSIGN", "HIGH", f"24h Co-Sign Required: Rs.{req.amount:,.0f}", f"{user['full_name']} requested '{req.action}' to {req.target}. Waiting for Guardian.")
    await manager.broadcast(room, {"type": "cosign_new", "data": item})
    await manager.broadcast(room, {"type": "alert", "data": alert})
    return {"ok": True, "request": item}


@app.post("/api/cosign/decide")
async def decide_cosign(req: CoSignDecisionRequest, user: Dict[str, Any] = Depends(require_user)):
    if user["role"] != "guardian":
        raise HTTPException(status_code=403, detail="Only Guardian account can approve or block co-sign requests")
    room = user["circle_code"]
    decision = req.decision.strip().upper()
    if decision not in {"APPROVED", "BLOCKED"}:
        raise HTTPException(status_code=400, detail="Decision must be APPROVED or BLOCKED")
    conn = db_conn()
    conn.execute("UPDATE cosign_requests SET status=?, guardian_note=?, resolved_ts=? WHERE id=? AND room=?", (decision, req.guardian_note[:160], utc_now(), req.request_id, room))
    conn.commit()
    row = conn.execute("SELECT * FROM cosign_requests WHERE id=? AND room=?", (req.request_id, room)).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Co-sign request not found")
    updated = dict(row)
    await manager.broadcast(room, {"type": "cosign_update", "data": updated})
    return {"ok": True, "request": updated}


@app.post("/api/hashlock/register")
async def hashlock_register(label: str = Form("Protected Photo"), file: UploadFile = File(...), user: Dict[str, Any] = Depends(require_user)):
    room = user["circle_code"]
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty file")
    item = {
        "id": str(uuid.uuid4())[:8],
        "room": room,
        "label": label[:60] or file.filename,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "dhash": compute_dhash(raw),
        "owner_name": user["full_name"],
        "ts": utc_now(),
    }
    conn = db_conn()
    conn.execute(
        "INSERT INTO hashlock_photos (id, room, label, sha256, dhash, owner_name, ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (item["id"], room, item["label"], item["sha256"], item["dhash"], item["owner_name"], item["ts"]),
    )
    conn.commit()
    conn.close()
    await manager.broadcast(room, {"type": "hashlock_added", "data": item})
    return {"ok": True, "photo": item}


@app.post("/api/hashlock/check")
async def hashlock_check(file: UploadFile = File(...), user: Dict[str, Any] = Depends(require_user)):
    room = user["circle_code"]
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty file")
    sha256_hex = hashlib.sha256(raw).hexdigest()
    dhash_hex = compute_dhash(raw)
    conn = db_conn()
    rows = conn.execute("SELECT * FROM hashlock_photos WHERE room=?", (room,)).fetchall()
    conn.close()
    best_match = None
    best_dist = 65
    for r in rows:
        if r["sha256"] == sha256_hex:
            best_match = dict(r)
            best_dist = 0
            break
        dist = hamming_distance_hex(dhash_hex, r["dhash"])
        if dist < best_dist:
            best_dist = dist
            best_match = dict(r)

    blocked = best_match is not None and best_dist <= 10
    if blocked:
        alert = record_alert(room, "PHOTO_HASHLOCK_BLOCK", "CRITICAL", "Protected Photo Upload BLOCKED", f"{user['full_name']} ({user['role']}) tried to share a match for '{best_match['label']}' (Hamming distance: {best_dist}/64).")
        await manager.broadcast(room, {"type": "alert", "data": alert})

    return {
        "blocked": blocked,
        "match_type": "EXACT_SHA256" if best_dist == 0 else ("PERCEPTUAL_DHASH" if blocked else "NO_MATCH"),
        "hamming_distance": best_dist if best_match else None,
        "matched_label": best_match["label"] if blocked else None,
        "sha256": sha256_hex,
        "dhash": dhash_hex,
    }


@app.post("/api/byteguard/scan")
async def byteguard_scan(file: UploadFile = File(...), user: Dict[str, Any] = Depends(require_user)):
    raw = await file.read()
    ent = round(shannon_entropy(raw), 3)
    ext = os.path.splitext(file.filename or "")[1].lower()
    expected_magic = MAGIC_BYTES.get(ext)
    magic_mismatch = bool(expected_magic and not raw.startswith(expected_magic))
    double_ext = bool(re.search(r"\.(pdf|jpg|png|doc|docx|txt)\.(exe|bat|cmd|scr|js|apk|vbs)$", (file.filename or "").lower()))
    score = 0
    reasons = []
    if ent >= 7.6 and ext not in {".zip", ".png", ".jpg", ".jpeg", ".mp4", ".pdf"}:
        score += 55
        reasons.append(f"Very high entropy ({ent}/8.0) — possible ransomware/packed payload")
    elif ent >= 7.0:
        score += 20
        reasons.append(f"Elevated entropy ({ent}/8.0)")
    if magic_mismatch:
        score += 45
        reasons.append(f"File header mismatch for extension '{ext}' (disguised file)")
    if double_ext:
        score += 50
        reasons.append("Double-extension executable disguise detected")
    score = min(score, 100)
    if not reasons:
        reasons.append("Header and entropy look normal")
    return {
        "filename": file.filename,
        "size_bytes": len(raw),
        "entropy": ent,
        "magic_mismatch": magic_mismatch,
        "double_extension": double_ext,
        "risk_score": score,
        "verdict": "DANGER" if score >= 50 else ("WARN" if score >= 20 else "CLEAN"),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "reasons": reasons,
    }


@app.post("/api/trustcode")
def trustcode(req: TrustCodeRequest, user: Dict[str, Any] = Depends(require_user)):
    return generate_totp_code(req.secret, req.window_seconds)


@app.post("/api/ai-firewall/scan")
def ai_firewall_scan(req: TextScanRequest, user: Dict[str, Any] = Depends(require_user)):
    lower = req.text.lower()
    hits = []
    score = 0
    for pattern, code, weight, desc in PROMPT_INJECTION_RULES:
        if re.search(pattern, lower):
            score += weight
            hits.append({"owasp": code, "reason": desc})
    score = min(score, 100)
    return {
        "blocked": score >= 30,
        "risk_score": score,
        "verdict": "BLOCKED" if score >= 30 else "ALLOWED",
        "hits": hits or [{"owasp": "NONE", "reason": "No OWASP ASI01-ASI10 injection detected"}],
    }


@app.post("/api/supply-chain/check")
def supply_chain_check(req: SupplyChainRequest, user: Dict[str, Any] = Depends(require_user)):
    eco = req.ecosystem.strip().lower()
    pkg = req.package_name.strip().lower()
    catalog = POPULAR_PACKAGES.get(eco, POPULAR_PACKAGES["pip"])
    if pkg in catalog:
        return {"package": pkg, "ecosystem": eco, "verdict": "TRUSTED", "closest": pkg, "distance": 0}
    closest = min(catalog, key=lambda c: levenshtein(pkg, c))
    dist = levenshtein(pkg, closest)
    if 1 <= dist <= 2:
        return {"package": pkg, "ecosystem": eco, "verdict": "TYPOSQUAT_RISK", "closest": closest, "distance": dist, "warning": f"Looks like a fake clone of '{closest}' (edit distance {dist})"}
    return {"package": pkg, "ecosystem": eco, "verdict": "UNVERIFIED", "closest": closest, "distance": dist}


@app.post("/api/alibi/seal")
def seal_alibi(req: AlibiRequest, user: Dict[str, Any] = Depends(require_user)):
    room = user["circle_code"]
    ts = utc_now()
    sig = hmac.new(b"KAVACH-ZERO-ALIBI-SEAL", f"{room}|{user['full_name']}|{req.note}|{req.lat}|{req.lng}|{ts}".encode(), hashlib.sha256).hexdigest()
    item = {"id": str(uuid.uuid4())[:8], "room": room, "owner_name": user["full_name"], "note": req.note[:240], "lat": req.lat, "lng": req.lng, "signature": sig, "ts": ts}
    conn = db_conn()
    conn.execute("INSERT INTO alibi_records (id, room, owner_name, note, lat, lng, signature, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (item["id"], room, item["owner_name"], item["note"], item["lat"], item["lng"], sig, ts))
    conn.commit()
    conn.close()
    return {"ok": True, "record": item}


@app.post("/api/medvault/verify")
def medvault_verify(req: MedVaultRequest, user: Dict[str, Any] = Depends(require_user)):
    computed = round(sum(float(i.get("qty", 1)) * float(i.get("rate", 0)) for i in req.items), 2)
    diff = round(req.stated_total - computed, 2)
    return {
        "computed_total": computed,
        "stated_total": req.stated_total,
        "difference": diff,
        "verdict": "BILL_MISMATCH" if abs(diff) > 0.01 else "VERIFIED_SEAL",
        "seal": hashlib.sha256(f"{computed}|{req.stated_total}|{utc_now()}".encode()).hexdigest()[:24],
    }


@app.post("/api/escrow/check")
def escrow_check(req: EscrowCheckRequest, user: Dict[str, Any] = Depends(require_user)):
    scan = score_scam_text(req.offer_text)
    score = scan["risk_score"]
    reasons = list(scan["reasons"])
    freeze = KZ_COERCION_FREEZE.get(user["username"])
    if freeze and time.time() < freeze.get("until", 0):
        score = max(score, 90)
        reasons.insert(0, f"AUTO COERCION ESCROW FREEZE: {freeze['reason']}")
    if req.fee_requested > 0:
        score = min(100, score + 30)
        reasons.append(f"Upfront fee requested (Rs.{req.fee_requested:,.0f}) — hold in Escrow until verification")
    return {
        "agency": req.agency_name,
        "risk_score": score,
        "verdict": "HOLD_ESCROW_BLOCK" if score >= 50 else ("VERIFY_FIRST" if score >= 25 else "LOW_RISK"),
        "reasons": reasons,
    }



@app.post("/api/calls/live-scan")
def live_call_scan(req: LiveCallScanRequest, user: Dict[str, Any] = Depends(require_user)):
    text = (req.transcript or "").strip()
    if not text:
        return {"risk_score": 0, "verdict": "SAFE", "reasons": [], "coercion_freeze_armed": False}
    scan = score_scam_text(text)
    score = int(scan.get("risk_score", 0))
    reasons = list(scan.get("reasons", []))
    low = text.lower()
    for kw, pts, reason in KZ_LIVE_CALL_RULES:
        if kw in low and reason not in reasons:
            score += pts
            reasons.append(reason)
    score = min(100, score)
    armed = False
    if score >= 50:
        armed = True
        KZ_COERCION_FREEZE[user["username"]] = {
            "until": time.time() + 1800,
            "risk_score": score,
            "peer": req.peer_number,
            "reason": "; ".join(reasons[:2]) or "Live call scam detected",
        }
    return {
        "risk_score": score,
        "verdict": "HIGH_RISK_COERCION_FREEZE" if score >= 50 else ("SUSPICIOUS" if score >= 30 else "SAFE"),
        "reasons": reasons,
        "coercion_freeze_armed": armed,
        "peer_number": req.peer_number,
    }


@app.get("/api/security/status")
def security_status(user: Dict[str, Any] = Depends(require_user)):
    freeze = KZ_COERCION_FREEZE.get(user["username"])
    active = bool(freeze and time.time() < freeze.get("until", 0))
    return {
        "username": user["username"],
        "coercion_freeze_active": active,
        "remaining_sec": int(max(0, freeze["until"] - time.time())) if active else 0,
        "reason": freeze["reason"] if active else "",
        "risk_score": freeze["risk_score"] if active else 0,
    }


@app.post("/api/security/clear-freeze")
def clear_coercion_freeze(req: ClearFreezeRequest, user: Dict[str, Any] = Depends(require_user)):
    conn = db_conn()
    row = conn.execute("SELECT password_hash FROM users WHERE id=?", (user["id"],)).fetchone()
    conn.close()
    if not row or not verify_password(req.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail="Wrong account password — Coercion Freeze remains active!")
    KZ_COERCION_FREEZE.pop(user["username"], None)
    return {"ok": True, "coercion_freeze_active": False, "detail": "Password verified. Coercion Freeze cleared."}


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket, token: str = Query(...)):
    user = get_user_by_token(token)
    if not user:
        await websocket.close(code=4401)
        return
    room = user["circle_code"]
    my_num = user["username"]
    role = user["role"]
    await manager.connect(room, my_num, websocket)
    try:
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")
            raw_target = str(data.get("to_number") or data.get("target") or "").strip().lower()

            if msg_type in {"call_offer", "call_answer", "call_ice", "call_ring", "call_accept", "call_reject", "call_end"}:
                target_key = re.sub(r"\s+", "", raw_target)
                # Normalize +91 prefix for convenience
                if target_key.startswith("+91") and len(target_key) == 13:
                    target_key = target_key[3:]
                # If caller passed role name (legacy), resolve first user with that role in room
                conn = db_conn()
                row = conn.execute("SELECT username FROM users WHERE username=? AND circle_code=?", (target_key, room)).fetchone()
                if not row and target_key in {"user", "guardian", "scammer"}:
                    row = conn.execute("SELECT username FROM users WHERE role=? AND circle_code=? ORDER BY created_at LIMIT 1", (target_key, room)).fetchone()
                conn.close()

                if not row:
                    await websocket.send_json({"type": "call_error", "reason": f"Number '{raw_target}' does not exist."})
                    continue

                dest_num = row["username"]
                if dest_num == my_num:
                    await websocket.send_json({"type": "call_error", "reason": "Cannot call your own number."})
                    continue

                payload = {**data, "from_number": my_num, "from_role": role, "from_name": user["full_name"], "to_number": dest_num}
                sent = await manager.send_to(room, dest_num, payload)
                if not sent and msg_type == "call_offer":
                    await websocket.send_json({"type": "call_error", "reason": f"{dest_num} is switched off / offline."})

            elif msg_type == "live_transcript":
                text = str(data.get("text", "")).strip()
                if text:
                    scan = score_scam_text(text)
                    await manager.broadcast(room, {"type": "live_transcript", "from_number": my_num, "from_role": role, "from_name": user["full_name"], "text": text, "scan": scan, "ts": utc_now()})
                    if scan["verdict"] == "SCAM":
                        alert = record_alert(room, "LIVE_CALL_SCAM", "CRITICAL", f"Live Call Scam Detected ({scan['risk_score']}%)", f"Speaker {user['full_name']} ({my_num}): \"{text[:110]}\" | {'; '.join(scan['reasons'][:2])}")
                        await manager.broadcast(room, {"type": "alert", "data": alert})
            elif msg_type == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        manager.disconnect(room, my_num)
        await manager.broadcast_presence(room)
    except Exception:
        manager.disconnect(room, my_num)
        await manager.broadcast_presence(room)


app.mount("/static", StaticFiles(directory=APP_DIR), name="static")
