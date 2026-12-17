# -*- coding: utf-8 -*-
"""
====================================================================
   CYBER NUMBER LOOKUP SERVER — Ultra-Fast Telegram OSINT Bot
   UI Style: Bot API 9.3 Live Typing + Bot API 9.4 Colored Buttons
   Module: Number Info Lookup (Ordered Output Format)
   Admin: Full Interactive Admin Panel (Owner + Added Admins) + Commands
   Hosting: Render, Vercel (Webhook), VPS & Bot Hosting Ready
====================================================================
"""

import hashlib
import html
import json
import os
import random
import re
import secrets
import sqlite3
import string
import threading
import time
import traceback
import urllib.parse
from datetime import datetime
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
import telebot
from flask import Flask, jsonify, request
from telebot.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReactionTypeEmoji,
    ReplyKeyboardRemove,
    Update,
)

# ==================== PATHS & LIVE CONFIG ENGINE ====================
BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"

IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
RUNTIME_DIR = Path("/tmp") if IS_VERCEL else BASE_DIR
DB_PATH = str(RUNTIME_DIR / "cyber_number_lookup.db")
RUNTIME_CONFIG_OVERRIDE = RUNTIME_DIR / "config_runtime.json"

CONFIG_LOCK = threading.RLock()
DB_LOCK = threading.RLock()

DEFAULT_CONFIG = {
    "bot_token": "9153831819:AAGZYKylmKAMFIP3tTqxKgAeSlyB6af_jj4",
    "bot_name": "𝐌ᴜᴢᴀᴍᴍɪʟʟ 𝐍ᴜᴍʙᴇʀ 𝐋ᴏᴏᴋᴜᴩ",
    "powered_by": "Muzammil",
    "owner_id": 7275943377,
    "admin_ids": [7275943377],
    "owner_username": "@immuzammil",
    "owner_link": "https://t.me/immuzammil",
    "official_channel_link": "https://t.me/muzammillbhai",
    "banner_video": "",
    "banner_preview_url": "https://youtu.be/Mwo4TKwxRXU?si=M2extwjxWDCnRx0k",
    "welcome_bonus_coins": 5,
    "refer_bonus_coins": 10,
    "lookup_cost_coins": 1,
    "button_themes": {
        "lookup": "success",
        "utility": "danger",
        "links": "primary",
        "admin": "danger",
    },
    "apis": {
        "num_lookup_api": "https://shadan-chi.vercel.app/api/index?number={number}",
        "num_lookup_api_key": "Muzammil",
    },
}

_CONFIG_CACHE = None
_CONFIG_HASH = ""


def _deep_merge(base: dict, override: dict) -> dict:
    merged = json.loads(json.dumps(base))
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def _compute_config_hash() -> str:
    h = hashlib.md5()
    for p in (CONFIG_FILE, RUNTIME_CONFIG_OVERRIDE if IS_VERCEL else None):
        if p and p.exists():
            try:
                h.update(p.read_bytes())
            except Exception:
                pass
    return h.hexdigest()


def load_config(force: bool = False) -> dict:
    global _CONFIG_CACHE, _CONFIG_HASH
    with CONFIG_LOCK:
        cur_hash = _compute_config_hash()
        if not force and _CONFIG_CACHE is not None and cur_hash == _CONFIG_HASH:
            return _CONFIG_CACHE

        loaded = {}
        if CONFIG_FILE.exists():
            try:
                loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            except Exception as e:
                print(f"[CONFIG WARNING] Failed to parse config.json: {e}")

        if IS_VERCEL and RUNTIME_CONFIG_OVERRIDE.exists():
            try:
                runtime_data = json.loads(RUNTIME_CONFIG_OVERRIDE.read_text(encoding="utf-8"))
                loaded = _deep_merge(loaded, runtime_data)
            except Exception:
                pass

        cfg = _deep_merge(DEFAULT_CONFIG, loaded)

        if os.environ.get("BOT_TOKEN"):
            cfg["bot_token"] = os.environ["BOT_TOKEN"].strip()
        if os.environ.get("BOT_NAME"):
            cfg["bot_name"] = os.environ["BOT_NAME"].strip()
        if os.environ.get("POWERED_BY"):
            cfg["powered_by"] = os.environ["POWERED_BY"].strip()
        if os.environ.get("BANNER_VIDEO"):
            cfg["banner_video"] = os.environ["BANNER_VIDEO"].strip()
        if os.environ.get("BANNER_PREVIEW_URL"):
            cfg["banner_preview_url"] = os.environ["BANNER_PREVIEW_URL"].strip()

        owner_id = int(cfg.get("owner_id", 0) or 0)
        admins = []
        for a in cfg.get("admin_ids", []):
            if str(a).lstrip("-").isdigit():
                ai = int(a)
                if ai not in admins:
                    admins.append(ai)
        if owner_id and owner_id not in admins:
            admins.insert(0, owner_id)
        cfg["admin_ids"] = admins

        _CONFIG_CACHE = cfg
        _CONFIG_HASH = cur_hash
        return _CONFIG_CACHE


def save_config(cfg: dict):
    global _CONFIG_CACHE, _CONFIG_HASH
    with CONFIG_LOCK:
        target = RUNTIME_CONFIG_OVERRIDE if IS_VERCEL else CONFIG_FILE
        raw_json = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
        try:
            tmp = target.with_suffix(".tmp")
            tmp.write_text(raw_json, encoding="utf-8")
            os.replace(tmp, target)
        except Exception as e:
            print(f"[CONFIG SAVE WARNING] {e}")
        _CONFIG_CACHE = cfg
        _CONFIG_HASH = _compute_config_hash()


CFG = load_config(force=True)
BOT_TOKEN = CFG["bot_token"]
TG_API_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"


# ==================== ULTRA-FAST HTTP CONNECTION POOLING ====================
def _build_pooled_session(pool_size: int = 32) -> requests.Session:
    sess = requests.Session()
    adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size, max_retries=1)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    return sess


TG_HTTP = _build_pooled_session(32)
API_HTTP = _build_pooled_session(32)

bot = telebot.TeleBot(BOT_TOKEN, threaded=True, num_threads=16)

PENDING_JOIN_REQUESTS = {}
JOIN_CACHE = {}
JOIN_CACHE_TTL = 120
BOT_USERNAME_CACHE = None

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}


# ==================== DYNAMIC CONFIG ACCESSORS ====================
def cfg_bot_name() -> str:
    return str(load_config().get("bot_name", "𝐌ᴜᴢᴀᴍᴍɪʟʟ 𝐍ᴜᴍʙᴇʀ 𝐋ᴏᴏᴋᴜᴩ"))


def cfg_powered_by() -> str:
    return str(load_config().get("powered_by", "Muzammil"))


def cfg_owner_id() -> int:
    return int(load_config().get("owner_id", 0))


def cfg_admin_ids() -> list:
    return [int(x) for x in load_config().get("admin_ids", [])]


def cfg_owner_username() -> str:
    return str(load_config().get("owner_username", "@immuzammil"))


def cfg_owner_link() -> str:
    return str(load_config().get("owner_link", "https://t.me/immuzammil"))


def cfg_channel_link() -> str:
    return str(load_config().get("official_channel_link", "https://t.me/muzammillbhai"))


def cfg_welcome_bonus() -> int:
    return int(load_config().get("welcome_bonus_coins", 5))


def cfg_refer_bonus() -> int:
    return int(load_config().get("refer_bonus_coins", 10))


def cfg_lookup_cost() -> int:
    return max(0, int(load_config().get("lookup_cost_coins", 1)))


def cfg_banner_video() -> str:
    return str(load_config().get("banner_video", "")).strip()


def cfg_banner_preview_url() -> str:
    return str(load_config().get("banner_preview_url", "")).strip()


def cfg_btn_theme(group: str):
    themes = load_config().get("button_themes", {})
    val = str(themes.get(group, "default")).lower().strip()
    return val if val in ("primary", "success", "danger") else None


def is_owner(user_id: int) -> bool:
    return int(user_id) == cfg_owner_id()


def is_admin(user_id: int) -> bool:
    return int(user_id) in cfg_admin_ids() or is_owner(user_id)


# ==================== HIGH-SPEED SQLITE DATABASE (WAL + PERSISTENT STATE) ====================
def get_db_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_db():
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute(
            """CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT DEFAULT '',
                first_name TEXT DEFAULT '',
                coins INTEGER DEFAULT 0,
                lookups_used INTEGER DEFAULT 0,
                referrals INTEGER DEFAULT 0,
                referred_by INTEGER DEFAULT NULL,
                pending_referrer INTEGER DEFAULT NULL,
                joined_channels INTEGER DEFAULT 0,
                welcome_claimed INTEGER DEFAULT 0,
                premium_expiry REAL DEFAULT 0,
                joined_at TEXT DEFAULT ''
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS redeem_codes (
                code TEXT PRIMARY KEY,
                credits INTEGER NOT NULL,
                uses_left INTEGER NOT NULL,
                max_uses INTEGER NOT NULL DEFAULT 1,
                created_at TEXT DEFAULT ''
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS redeem_claims (
                code TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                claimed_at TEXT DEFAULT '',
                PRIMARY KEY (code, user_id)
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS force_joins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id TEXT UNIQUE NOT NULL,
                link TEXT NOT NULL,
                title TEXT NOT NULL
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS user_states (
                chat_id INTEGER PRIMARY KEY,
                state TEXT NOT NULL,
                updated_at REAL NOT NULL
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )"""
        )

        # Safe auto-migrations for older DB files
        user_cols = [
            ("username", "TEXT DEFAULT ''"),
            ("first_name", "TEXT DEFAULT ''"),
            ("coins", "INTEGER DEFAULT 0"),
            ("lookups_used", "INTEGER DEFAULT 0"),
            ("referrals", "INTEGER DEFAULT 0"),
            ("referred_by", "INTEGER DEFAULT NULL"),
            ("pending_referrer", "INTEGER DEFAULT NULL"),
            ("joined_channels", "INTEGER DEFAULT 0"),
            ("welcome_claimed", "INTEGER DEFAULT 0"),
            ("premium_expiry", "REAL DEFAULT 0"),
            ("joined_at", "TEXT DEFAULT ''"),
        ]
        for col, ddl in user_cols:
            try:
                c.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
            except sqlite3.OperationalError:
                pass

        try:
            c.execute("ALTER TABLE redeem_codes ADD COLUMN max_uses INTEGER NOT NULL DEFAULT 1")
        except sqlite3.OperationalError:
            pass

        conn.commit()
        conn.close()


init_db()


# ==================== PERSISTENT STATE & SETTINGS HELPERS ====================
def set_state(chat_id: int, state: str):
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO user_states (chat_id, state, updated_at) VALUES (?, ?, ?)",
            (int(chat_id), str(state), time.time()),
        )
        conn.commit()
        conn.close()


def get_state(chat_id: int):
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("SELECT state FROM user_states WHERE chat_id = ?", (int(chat_id),))
        row = c.fetchone()
        conn.close()
        return row[0] if row else None


def pop_state(chat_id: int):
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("SELECT state FROM user_states WHERE chat_id = ?", (int(chat_id),))
        row = c.fetchone()
        if row:
            c.execute("DELETE FROM user_states WHERE chat_id = ?", (int(chat_id),))
            conn.commit()
        conn.close()
        return row[0] if row else None


def set_db_setting(key: str, value: str):
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("INSERT OR REPLACE INTO bot_settings (key, value) VALUES (?, ?)", (key, str(value)))
        conn.commit()
        conn.close()


def get_db_setting(key: str, default=None):
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("SELECT value FROM bot_settings WHERE key = ?", (key,))
        row = c.fetchone()
        conn.close()
        return row[0] if row else default


def del_db_setting(key: str):
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("DELETE FROM bot_settings WHERE key = ?", (key,))
        conn.commit()
        conn.close()


# ==================== USER DB HELPERS ====================
def get_user(user_id: int):
    with DB_LOCK:
        conn = get_db_conn()
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE user_id = ?", (int(user_id),))
        row = c.fetchone()
        conn.close()
        return dict(row) if row else None


def resolve_user_id(raw_identifier: str):
    """Resolves either a numeric User ID or @username from the database."""
    cleaned = (raw_identifier or "").strip()
    if cleaned.isdigit():
        return int(cleaned)
    uname = cleaned.lstrip("@").lower()
    if not uname:
        return None
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("SELECT user_id FROM users WHERE LOWER(username) = ?", (uname,))
        row = c.fetchone()
        conn.close()
        return int(row[0]) if row else None


def register_or_update_user(user_id: int, username: str = "", first_name: str = "") -> bool:
    """Registers a brand-new user with Welcome Bonus coins. Returns True ONLY if brand-new."""
    uname = (username or "").lstrip("@").strip()
    fname = (first_name or "").strip()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    welcome_coins = cfg_welcome_bonus()

    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("SELECT user_id FROM users WHERE user_id = ?", (int(user_id),))
        exists = c.fetchone() is not None
        if not exists:
            c.execute(
                """INSERT INTO users
                   (user_id, username, first_name, coins, welcome_claimed, joined_at)
                   VALUES (?, ?, ?, ?, 1, ?)""",
                (int(user_id), uname, fname, welcome_coins, now_str),
            )
            conn.commit()
            conn.close()
            return True

        if uname or fname:
            c.execute(
                """UPDATE users
                   SET username = CASE WHEN ? != '' THEN ? ELSE username END,
                       first_name = CASE WHEN ? != '' THEN ? ELSE first_name END
                   WHERE user_id = ?""",
                (uname, uname, fname, fname, int(user_id)),
            )
            conn.commit()
        conn.close()
        return False


def get_coins(user_id: int) -> int:
    u = get_user(user_id)
    return int(u.get("coins", 0)) if u else 0


def adjust_coins(user_id: int, delta: int) -> int:
    register_or_update_user(user_id)
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("SELECT COALESCE(coins, 0) FROM users WHERE user_id = ?", (int(user_id),))
        row = c.fetchone()
        cur = int(row[0]) if row else 0
        new_bal = max(0, cur + int(delta))
        c.execute("UPDATE users SET coins = ? WHERE user_id = ?", (new_bal, int(user_id)))
        conn.commit()
        conn.close()
        return new_bal


def increment_lookup_count(user_id: int):
    register_or_update_user(user_id)
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("UPDATE users SET lookups_used = COALESCE(lookups_used, 0) + 1 WHERE user_id = ?", (int(user_id),))
        conn.commit()
        conn.close()


# ==================== PREMIUM SYSTEM (FIXED & BULLETPROOF) ====================
def is_premium(user_id: int) -> bool:
    u = get_user(user_id)
    if not u:
        return False
    try:
        exp = float(u.get("premium_expiry") or 0)
    except (TypeError, ValueError):
        return False
    if exp == -1.0:
        return True
    return exp > time.time()


def get_premium_label(user_id: int) -> str:
    if is_owner(user_id):
        return "OWNER (UNLIMITED)"
    if is_admin(user_id):
        return "ADMIN (UNLIMITED)"
    u = get_user(user_id)
    if not u:
        return "FREE USER"
    try:
        exp = float(u.get("premium_expiry") or 0)
    except (TypeError, ValueError):
        return "FREE USER"
    if exp == -1.0:
        return "VIP PREMIUM (LIFETIME)"
    if exp > time.time():
        rem = int(exp - time.time())
        days = rem // 86400
        hrs = (rem % 86400) // 3600
        mins = (rem % 3600) // 60
        return f"VIP PREMIUM ({days}D {hrs}H {mins}M)"
    return "FREE USER"


def set_premium(user_id: int, days: int) -> float:
    register_or_update_user(user_id)
    expiry = -1.0 if int(days) <= 0 else (time.time() + (int(days) * 86400))
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("UPDATE users SET premium_expiry = ? WHERE user_id = ?", (expiry, int(user_id)))
        conn.commit()
        conn.close()
    return expiry


def remove_premium(user_id: int) -> bool:
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("SELECT premium_expiry FROM users WHERE user_id = ?", (int(user_id),))
        row = c.fetchone()
        if not row:
            conn.close()
            return False
        had_prem = float(row[0] or 0) == -1.0 or float(row[0] or 0) > time.time()
        c.execute("UPDATE users SET premium_expiry = 0 WHERE user_id = ?", (int(user_id),))
        conn.commit()
        conn.close()
        return had_prem


def list_premium_users() -> list:
    now = time.time()
    with DB_LOCK:
        conn = get_db_conn()
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute(
            "SELECT * FROM users WHERE COALESCE(premium_expiry, 0) = -1 OR COALESCE(premium_expiry, 0) > ? ORDER BY premium_expiry DESC",
            (now,),
        )
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


def parse_days_arg(raw_days: str):
    val = (raw_days or "").strip().lower()
    if val in ("0", "lifetime", "life", "permanent", "perm", "forever", "unlimited"):
        return 0
    val = re.sub(r"(days?|d)$", "", val).strip()
    if val.isdigit():
        return int(val)
    return None


# ==================== REFERRAL SYSTEM (STRICT NEW-USER CHECK) ====================
def get_bot_username() -> str:
    global BOT_USERNAME_CACHE
    if not BOT_USERNAME_CACHE:
        try:
            BOT_USERNAME_CACHE = bot.get_me().username or ""
        except Exception:
            BOT_USERNAME_CACHE = ""
    return BOT_USERNAME_CACHE


def get_referral_link(user_id: int) -> str:
    uname = get_bot_username()
    return f"https://t.me/{uname}?start=ref_{user_id}" if uname else f"https://t.me/?start=ref_{user_id}"


def save_pending_referrer_if_brand_new(user_id: int, ref_id: int, is_brand_new: bool):
    """Strictly verifies user was NOT already registered before granting referral."""
    if not is_brand_new or not ref_id or int(ref_id) == int(user_id):
        return
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("SELECT user_id FROM users WHERE user_id = ?", (int(ref_id),))
        if c.fetchone():
            c.execute(
                "UPDATE users SET pending_referrer = ? WHERE user_id = ? AND referred_by IS NULL",
                (int(ref_id), int(user_id)),
            )
            conn.commit()
        conn.close()


def process_referral_reward(user_id: int):
    u = get_user(user_id)
    if not u or u.get("joined_channels"):
        return

    pending_ref = u.get("pending_referrer")
    credited_ref = None
    reward_coins = cfg_refer_bonus()

    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute(
            "UPDATE users SET joined_channels = 1, pending_referrer = NULL WHERE user_id = ?",
            (int(user_id),),
        )
        if pending_ref and int(pending_ref) != int(user_id) and not u.get("referred_by"):
            ref_id = int(pending_ref)
            c.execute("SELECT user_id FROM users WHERE user_id = ?", (ref_id,))
            if c.fetchone():
                c.execute("UPDATE users SET referred_by = ? WHERE user_id = ?", (ref_id, int(user_id)))
                c.execute(
                    """UPDATE users
                       SET referrals = COALESCE(referrals, 0) + 1,
                           coins = COALESCE(coins, 0) + ?
                       WHERE user_id = ?""",
                    (reward_coins, ref_id),
                )
                credited_ref = ref_id
        conn.commit()
        conn.close()

    if credited_ref:
        ref_user = get_user(credited_ref) or {}
        new_bal = int(ref_user.get("coins", 0))
        total_refs = int(ref_user.get("referrals", 0))
        notif = format_modern_msg(
            "NEW REFERRAL VERIFIED!",
            "<i>A brand-new user joined via your invite link!</i>",
            [
                f"👤 <b>{sc('Invited User ID')}:</b> <code>{user_id}</code>",
                f"🪙 <b>{sc('Reward Credited')}:</b> +{reward_coins} Coins",
                f"💰 <b>{sc('New Balance')}:</b> <b>{new_bal} Coins</b>",
                f"👥 <b>{sc('Total Referrals')}:</b> <b>{total_refs}</b>",
                f"\n{owner_footer_line()}",
            ],
            use_quote=True,
        )
        sent = safe_send_message(credited_ref, notif)
        if sent:
            trigger_reaction_4s(credited_ref, sent.message_id, "🎉")


# ==================== FORCE JOIN DB & ENGINE ====================
def get_force_joins() -> list:
    with DB_LOCK:
        conn = get_db_conn()
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("SELECT * FROM force_joins ORDER BY id ASC")
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


def add_force_join(channel_id: str, link: str, title: str):
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute(
            "INSERT OR REPLACE INTO force_joins (channel_id, link, title) VALUES (?, ?, ?)",
            (channel_id.strip(), link.strip(), title.strip()),
        )
        conn.commit()
        conn.close()
    JOIN_CACHE.clear()


def delete_force_join(identifier: str):
    rows = get_force_joins()
    if not rows:
        return None
    if identifier.lower() == "all":
        with DB_LOCK:
            conn = get_db_conn()
            c = conn.cursor()
            c.execute("DELETE FROM force_joins")
            conn.commit()
            conn.close()
        JOIN_CACHE.clear()
        return "ALL"

    target_ch = None
    if identifier.isdigit() and 1 <= int(identifier) <= len(rows):
        target_ch = rows[int(identifier) - 1]
    else:
        clean_id = identifier.strip().lower().lstrip("@")
        for r in rows:
            if r["channel_id"].lower().lstrip("@") == clean_id or r["channel_id"] == identifier.strip():
                target_ch = r
                break

    if not target_ch:
        return None

    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("DELETE FROM force_joins WHERE id = ?", (target_ch["id"],))
        conn.commit()
        conn.close()
    JOIN_CACHE.clear()
    return target_ch


def _check_single_channel(ch_identifier: str, user_id: int) -> bool:
    ch_str = str(ch_identifier).strip()
    if user_id in PENDING_JOIN_REQUESTS.get(ch_str, set()) or user_id in PENDING_JOIN_REQUESTS.get(ch_str.lower(), set()):
        return True
    try:
        chat_id = int(ch_str) if ch_str.lstrip("-").isdigit() else (ch_str if ch_str.startswith("@") else f"@{ch_str}")
        member = bot.get_chat_member(chat_id, user_id)
        if member.status in ("creator", "administrator", "member") or (
            member.status == "restricted" and getattr(member, "is_member", False)
        ):
            return True
    except Exception:
        pass
    return False


def check_all_force_joins(user_id: int) -> bool:
    if is_admin(user_id):
        return True
    channels = get_force_joins()
    if not channels:
        return True

    now = time.time()
    if user_id in JOIN_CACHE and (now - JOIN_CACHE[user_id]) < JOIN_CACHE_TTL:
        return True

    for ch in channels:
        if not _check_single_channel(ch["channel_id"], user_id):
            JOIN_CACHE.pop(user_id, None)
            return False

    JOIN_CACHE[user_id] = now
    return True


@bot.chat_join_request_handler()
def handle_join_request(req):
    if req and req.chat and req.from_user:
        ch_id_str = str(req.chat.id)
        ch_uname = f"@{req.chat.username.lower()}" if req.chat.username else ch_id_str
        uid = req.from_user.id
        PENDING_JOIN_REQUESTS.setdefault(ch_id_str, set()).add(uid)
        PENDING_JOIN_REQUESTS.setdefault(ch_uname, set()).add(uid)


# ==================== REDEEM CODE ENGINE (VOLGA+SECRET, 1 CLAIM PER USER) ====================
def generate_volga_secret_code(secret_len: int = 8) -> str:
    alphabet = string.ascii_uppercase + string.digits
    secret_part = "".join(secrets.choice(alphabet) for _ in range(secret_len))
    return f"VOLGA+{secret_part}"


def create_redeem_code(credits: int, uses: int, custom_code: str = None) -> str:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if custom_code:
        clean_code = custom_code.upper().strip()
        if not clean_code.startswith("VOLGA+"):
            clean_code = f"VOLGA+{clean_code}"
    else:
        clean_code = generate_volga_secret_code(8)

    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        if not custom_code:
            while True:
                c.execute("SELECT 1 FROM redeem_codes WHERE code = ?", (clean_code,))
                if not c.fetchone():
                    break
                clean_code = generate_volga_secret_code(8)
        c.execute(
            """INSERT OR REPLACE INTO redeem_codes (code, credits, uses_left, max_uses, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (clean_code, int(credits), int(uses), int(uses), now_str),
        )
        conn.commit()
        conn.close()
    return clean_code


def list_active_redeem_codes() -> list:
    with DB_LOCK:
        conn = get_db_conn()
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("SELECT * FROM redeem_codes WHERE uses_left > 0 ORDER BY created_at DESC")
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows


def redeem_code_for_user(user_id: int, raw_code: str):
    code_up = (raw_code or "").upper().strip()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("SELECT credits, uses_left FROM redeem_codes WHERE code = ?", (code_up,))
        row = c.fetchone()
        if not row:
            conn.close()
            return False, "Invalid or expired redeem code!"
        credits, uses_left = int(row[0]), int(row[1])
        if uses_left <= 0:
            c.execute("DELETE FROM redeem_codes WHERE code = ?", (code_up,))
            conn.commit()
            conn.close()
            return False, "This redeem code has already been fully claimed!"

        c.execute("SELECT 1 FROM redeem_claims WHERE code = ? AND user_id = ?", (code_up, int(user_id)))
        if c.fetchone():
            conn.close()
            return False, "You have already claimed this redeem code once!"

        c.execute(
            "INSERT INTO redeem_claims (code, user_id, claimed_at) VALUES (?, ?, ?)",
            (code_up, int(user_id), now_str),
        )
        new_uses = uses_left - 1
        if new_uses <= 0:
            c.execute("DELETE FROM redeem_codes WHERE code = ?", (code_up,))
        else:
            c.execute("UPDATE redeem_codes SET uses_left = ? WHERE code = ?", (new_uses, code_up))
        conn.commit()
        conn.close()

    new_bal = adjust_coins(user_id, credits)
    return True, (credits, new_bal, new_uses)


# ==================== BOT API 9.3 / 9.4 MODERN UI ENGINE ====================
DIVIDER = "━━━━━━━━━━━━━━━━━━━━"

_SMALL_CAPS_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
)


def sc(text: str) -> str:
    return str(text).translate(_SMALL_CAPS_MAP)


def owner_footer_line() -> str:
    return f"👑 Owner: {html.escape(cfg_owner_username())}"


def powered_by_line() -> str:
    return f"⚡ <i>{sc('Powered by')}</i> {html.escape(cfg_powered_by())}"


def progress_bar(current: float, total: float = 10, width: int = 10) -> str:
    if total <= 0:
        pct, filled = 0, 0
    else:
        ratio = max(0.0, min(1.0, float(current) / float(total)))
        pct = int(round(ratio * 100))
        filled = int(round(ratio * width))
    return f"[{'▮' * filled}{'▯' * (width - filled)}] {pct}%"


def format_modern_msg(
    header: str,
    subtitle: str = "",
    body_lines: list = None,
    footer: str = "",
    use_quote: bool = False,
) -> str:
    clean_header = header.strip()
    if clean_header and clean_header[0].isalnum():
        clean_header = f"💎 {clean_header}"
    parts = [f"<b>{sc(clean_header)}</b>", DIVIDER]
    if subtitle:
        parts.append(subtitle)
    if body_lines:
        joined = "\n".join(str(line) for line in body_lines)
        if use_quote:
            parts.append(f"<blockquote>{joined}</blockquote>")
        else:
            parts.append(joined)
    if footer:
        parts.append(DIVIDER)
        parts.append(f"⚡ <b>{sc(footer)}</b>")
    parts.append(f"\n{powered_by_line()}")
    return "\n".join(parts)


class _SimpleMsg:
    def __init__(self, msg_dict: dict):
        self.message_id = msg_dict.get("message_id")
        self.raw = msg_dict


class ColoredInlineButton(InlineKeyboardButton):
    """Telegram Bot API 9.4 Colored Inline Button + CopyTextButton."""

    def __init__(self, text, style=None, copy_text=None, **kwargs):
        super().__init__(text, **kwargs)
        self.style = style
        self.copy_text_val = copy_text

    def to_dict(self):
        d = super().to_dict()
        if self.style in ("primary", "success", "danger"):
            d["style"] = self.style
        if self.copy_text_val:
            d["copy_text"] = {"text": str(self.copy_text_val)}
        return d


def make_btn(text: str, style=None, callback_data: str = None, url: str = None, copy_text: str = None):
    kwargs = {}
    if callback_data:
        kwargs["callback_data"] = callback_data
    if url:
        kwargs["url"] = url
    return ColoredInlineButton(sc(text), style=style, copy_text=copy_text, **kwargs)


def serialize_markup(reply_markup):
    if reply_markup is None:
        return None
    if isinstance(reply_markup, dict):
        return reply_markup
    if isinstance(reply_markup, InlineKeyboardMarkup):
        return {"inline_keyboard": [[btn.to_dict() for btn in row] for row in reply_markup.keyboard]}
    return None


def _strip_button_styles(reply_markup: dict) -> dict:
    return {
        "inline_keyboard": [
            [{k: v for k, v in b.items() if k != "style"} for b in row]
            for row in reply_markup.get("inline_keyboard", [])
        ]
    }


def _strip_markup_styles(reply_markup):
    if not isinstance(reply_markup, InlineKeyboardMarkup):
        return reply_markup
    clean_kb = InlineKeyboardMarkup()
    for row in reply_markup.keyboard:
        clean_kb.row(
            *[
                InlineKeyboardButton(
                    text=btn.text,
                    url=getattr(btn, "url", None),
                    callback_data=getattr(btn, "callback_data", None),
                )
                for btn in row
            ]
        )
    return clean_kb


def tg_api(method: str, payload: dict):
    """Pooled keep-alive Telegram Bot API caller with auto style-strip & error logging."""
    try:
        resp = TG_HTTP.post(f"{TG_API_BASE}/{method}", json=payload, timeout=15)
        data = resp.json()
        if data.get("ok"):
            return data.get("result")

        desc = str(data.get("description", ""))
        if "message is not modified" in desc.lower():
            return {"message_id": payload.get("message_id")}

        if "reply_markup" in payload and "style" in desc.lower():
            retry_payload = dict(payload)
            retry_payload["reply_markup"] = _strip_button_styles(payload["reply_markup"])
            resp2 = TG_HTTP.post(f"{TG_API_BASE}/{method}", json=retry_payload, timeout=15)
            data2 = resp2.json()
            if data2.get("ok"):
                return data2.get("result")
        if method != "sendMessageDraft":
            print(f"[TG_API {method}] {desc}")
        return None
    except Exception as e:
        if method != "sendMessageDraft":
            print(f"[TG_API {method} ERR] {e}")
        return None


def fast_answer_cb(call_id: str, text: str = "", show_alert: bool = False):
    try:
        TG_HTTP.post(
            f"{TG_API_BASE}/answerCallbackQuery",
            json={"callback_query_id": call_id, "text": text, "show_alert": show_alert},
            timeout=5,
        )
    except Exception:
        pass


def send_draft(chat_id: int, draft_id: int, text: str) -> bool:
    res = tg_api(
        "sendMessageDraft",
        {"chat_id": chat_id, "draft_id": draft_id, "text": text, "parse_mode": "HTML"},
    )
    return res is not None


def send_ui(chat_id: int, text: str, reply_markup=None, preview_url: str = "", reply_to_message_id=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    serialized = serialize_markup(reply_markup)
    if serialized:
        payload["reply_markup"] = serialized
    if reply_to_message_id:
        payload["reply_to_message_id"] = reply_to_message_id
    if preview_url:
        payload["link_preview_options"] = {
            "is_disabled": False,
            "url": preview_url,
            "prefer_large_media": True,
            "show_above_text": True,
        }
    else:
        payload["link_preview_options"] = {"is_disabled": True}
    res = tg_api("sendMessage", payload)
    return _SimpleMsg(res) if res else None


def edit_ui(chat_id: int, message_id: int, text: str, reply_markup=None, is_media: bool = False):
    serialized = serialize_markup(reply_markup)
    if is_media:
        payload = {"chat_id": chat_id, "message_id": message_id, "caption": text, "parse_mode": "HTML"}
        if serialized:
            payload["reply_markup"] = serialized
        return tg_api("editMessageCaption", payload)

    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
    }
    if serialized:
        payload["reply_markup"] = serialized
    return tg_api("editMessageText", payload)


def safe_send_message(chat_id: int, text: str, reply_markup=None, reply_to_message_id=None, preview_url: str = ""):
    sent = send_ui(chat_id, text, reply_markup=reply_markup, preview_url=preview_url, reply_to_message_id=reply_to_message_id)
    if sent:
        return sent
    try:
        return bot.send_message(
            chat_id,
            text,
            parse_mode="HTML",
            reply_markup=_strip_markup_styles(reply_markup) if reply_markup else None,
            disable_web_page_preview=not bool(preview_url),
            reply_to_message_id=reply_to_message_id,
        )
    except Exception as e:
        print(f"[SAFE_SEND ERR] chat={chat_id}: {e}")
        return None


def safe_edit_or_send(chat_id: int, message_id: int, text: str, reply_markup=None, is_media: bool = False):
    if message_id:
        res = edit_ui(chat_id, message_id, text, reply_markup=reply_markup, is_media=is_media)
        if res is not None:
            return message_id
        try:
            if is_media:
                bot.edit_message_caption(
                    caption=text,
                    chat_id=chat_id,
                    message_id=message_id,
                    parse_mode="HTML",
                    reply_markup=_strip_markup_styles(reply_markup) if reply_markup else None,
                )
            else:
                bot.edit_message_text(
                    text,
                    chat_id=chat_id,
                    message_id=message_id,
                    parse_mode="HTML",
                    reply_markup=_strip_markup_styles(reply_markup) if reply_markup else None,
                    disable_web_page_preview=True,
                )
            return message_id
        except Exception as e:
            if "message is not modified" in str(e).lower():
                return message_id
    sent = safe_send_message(chat_id, text, reply_markup=reply_markup)
    return sent.message_id if sent else None


def stream_message(chat_id: int, chunks: list, reply_markup=None, delay: float = 0.20):
    if not chunks:
        return None
    try:
        bot.send_chat_action(chat_id, "typing")
    except Exception:
        pass

    full_text = "\n".join(chunks)
    draft_id = secrets.randbelow(2_000_000_000) + 1
    accumulated = ""
    draft_ok = False
    for idx, chunk in enumerate(chunks):
        accumulated = chunk if idx == 0 else (accumulated + "\n" + chunk)
        if send_draft(chat_id, draft_id, accumulated):
            draft_ok = True
            time.sleep(delay)
        else:
            break

    if draft_ok:
        return safe_send_message(chat_id, full_text, reply_markup=reply_markup)

    try:
        sent = safe_send_message(chat_id, chunks[0])
        if not sent:
            return None
        current_text = chunks[0]
        for idx in range(1, len(chunks)):
            time.sleep(delay)
            current_text = current_text + "\n" + chunks[idx]
            is_last = idx == len(chunks) - 1
            safe_edit_or_send(chat_id, sent.message_id, current_text, reply_markup=reply_markup if is_last else None)
        if len(chunks) == 1 and reply_markup:
            safe_edit_or_send(chat_id, sent.message_id, full_text, reply_markup=reply_markup)
        return sent
    except Exception:
        return safe_send_message(chat_id, full_text, reply_markup=reply_markup)


# ==================== 4-SECOND BIG EMOJI REACTION ENGINE ====================
FLOW_REACTIONS = ["⚡", "🔥", "🎉", "👑", "🤩", "💎", "🚀"]


def _reaction_hold_worker(chat_id: int, message_id: int, emoji: str, hold_seconds: float = 4.0):
    try:
        bot.set_message_reaction(chat_id, message_id, [ReactionTypeEmoji(emoji)], is_big=True)
        time.sleep(hold_seconds)
        bot.set_message_reaction(chat_id, message_id, [])
    except Exception:
        pass


def trigger_reaction_4s(chat_id: int, message_id: int, emoji: str = None):
    if not message_id:
        return
    chosen = emoji if emoji else random.choice(FLOW_REACTIONS)
    threading.Thread(target=_reaction_hold_worker, args=(chat_id, message_id, chosen, 4.0), daemon=True).start()


def trigger_ghost_reaction_first(chat_id: int, message_id: int):
    if not message_id:
        return
    threading.Thread(target=_reaction_hold_worker, args=(chat_id, message_id, "👻", 4.0), daemon=True).start()


# ==================== FORCE JOIN PROMPT (LIVE TYPING UI) ====================
def build_force_join_keyboard() -> InlineKeyboardMarkup:
    channels = get_force_joins()
    kb = InlineKeyboardMarkup()
    for i in range(0, len(channels), 2):
        chunk = channels[i : i + 2]
        row = []
        for offset, ch in enumerate(chunk):
            btn_label = f"📢 {ch['title']}" if ch.get("title") else f"📢 Join Channel {i + offset + 1}"
            row.append(make_btn(btn_label, style="primary", url=ch["link"]))
        kb.row(*row)
    kb.row(make_btn("✅ I Have Joined — Verify Now", style="success", callback_data="check_subscription"))
    return kb


def send_force_join_prompt(chat_id: int, animate: bool = True):
    channels = get_force_joins()
    ch_lines = []
    for idx, ch in enumerate(channels, 1):
        tag = "[PRIVATE]" if ("+" in ch["link"] or "joinchat" in ch["link"]) else "[PUBLIC]"
        ch_lines.append(f"{idx}. <b>{html.escape(ch['title'])}</b> <code>{tag}</code>")

    bot_title_up = cfg_bot_name().upper()
    chunks = [
        f"🔒 <b>{sc('FORCE JOIN REQUIRED')}</b>\n{DIVIDER}",
        f"<b>{sc('REQUIRED CHANNELS')}</b>\n" + "\n".join(ch_lines),
        f"<i>{sc('Join all channels below to unlock full bot access.')}</i>",
        f"<blockquote>⚡ <b>{sc('JOIN → VERIFY → UNLOCK ' + bot_title_up)}</b></blockquote>",
        powered_by_line(),
    ]
    kb = build_force_join_keyboard()
    if animate:
        sent = stream_message(chat_id, chunks, reply_markup=kb, delay=0.20)
    else:
        sent = safe_send_message(chat_id, "\n".join(chunks), reply_markup=kb)
    if sent:
        trigger_reaction_4s(chat_id, sent.message_id, "🔒")


# ==================== USER & ADMIN KEYBOARDS (NUMBER INFO ONLY) ====================
def get_main_menu_keyboard(user_id: int = None) -> InlineKeyboardMarkup:
    """
    3 Distinct Colored Button Themes (ZERO black buttons):
      - Lookup Button  (Number Info)                          -> Green ('success')
      - Utility Buttons (Refer & Earn, Redeem Code, My Wallet)-> Vibrant Rose/Crimson ('danger')
      - Links Buttons  (Owner, Official Channel)              -> Blue ('primary')
      - Admin Panel button visible & working for Owner AND every added Admin!
    """
    t_lookup = cfg_btn_theme("lookup") or "success"
    t_util = cfg_btn_theme("utility") or "danger"
    t_links = cfg_btn_theme("links") or "primary"
    t_admin = cfg_btn_theme("admin") or "danger"

    kb = InlineKeyboardMarkup()
    # Number Info Lookup button
    kb.row(make_btn("📱 Number Info", style=t_lookup, callback_data="menu_num"))
    # Utility buttons
    kb.row(
        make_btn("💜 Refer & Earn", style=t_util, callback_data="menu_refer"),
        make_btn("🎟 Redeem Code", style=t_util, callback_data="menu_redeem"),
    )
    kb.row(make_btn("💎 My Wallet", style=t_util, callback_data="menu_wallet"))
    # Owner & Official Channel
    kb.row(
        make_btn("👑 Owner", style=t_links, url=cfg_owner_link()),
        make_btn("📢 Official Channel", style=t_links, url=cfg_channel_link()),
    )
    # Admin Panel button for Owner AND anyone made Admin by Owner
    if user_id and is_admin(user_id):
        kb.row(make_btn("⚙️ Admin Panel", style=t_admin, callback_data="adm_panel_1"))
    return kb


def get_admin_panel_keyboard(page: int = 1) -> InlineKeyboardMarkup:
    """Cleanly organized 2-Page Admin Panel (Number API only — Aadhar & Deep Search removed)."""
    kb = InlineKeyboardMarkup()
    if page == 2:
        kb.row(
            make_btn("➕ Add Admin", style="success", callback_data="adm_add_admin"),
            make_btn("➖ Remove Admin", style="danger", callback_data="adm_rem_admin"),
        )
        kb.row(
            make_btn("📢 Add Force Join", style="success", callback_data="adm_set_fj"),
            make_btn("🗑 Delete Force Join", style="danger", callback_data="adm_del_fj"),
        )
        kb.row(
            make_btn("📋 Force Join List", style="primary", callback_data="adm_all_fj"),
            make_btn("📡 View Number API", style="primary", callback_data="adm_list_api"),
        )
        kb.row(
            make_btn("📱 Set Number API", style="success", callback_data="adm_set_apinum"),
            make_btn("🗑 Del Number API", style="danger", callback_data="adm_del_apinum"),
        )
        kb.row(
            make_btn("« Page 1", style="primary", callback_data="adm_panel_1"),
            make_btn("🏠 Main Menu", style="primary", callback_data="act_main_menu"),
        )
        return kb

    # Page 1: Stats, Users, Premium, Credits, Redeems, Broadcast
    kb.row(
        make_btn("📊 Bot Stats", style="primary", callback_data="adm_stats"),
        make_btn("👥 Users List", style="primary", callback_data="adm_users"),
    )
    kb.row(
        make_btn("💎 Give Premium", style="success", callback_data="adm_set_prem"),
        make_btn("🚫 Remove Premium", style="danger", callback_data="adm_rem_prem"),
    )
    kb.row(
        make_btn("👑 Premium List", style="primary", callback_data="adm_prem_list"),
        make_btn("🎟 Active Redeems", style="primary", callback_data="adm_list_redeem"),
    )
    kb.row(
        make_btn("🪙 Add Credits", style="success", callback_data="adm_add_credit"),
        make_btn("💸 Deduct Credits", style="danger", callback_data="adm_deduct_credit"),
    )
    kb.row(
        make_btn("🎁 Generate Redeem", style="success", callback_data="adm_gen_redeem"),
        make_btn("📢 Broadcast", style="primary", callback_data="adm_broadcast"),
    )
    kb.row(
        make_btn("Page 2 (FJ & API) »", style="primary", callback_data="adm_panel_2"),
        make_btn("🏠 Main Menu", style="primary", callback_data="act_main_menu"),
    )
    return kb


def get_admin_back_kb(page: int = 1) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.row(
        make_btn("⚙️ Back to Admin Panel", style="primary", callback_data=f"adm_panel_{page}"),
        make_btn("🏠 Main Menu", style="primary", callback_data="act_main_menu"),
    )
    return kb


def get_admin_cancel_kb(page: int = 1) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.row(
        make_btn("❌ Cancel", style="danger", callback_data=f"adm_panel_{page}"),
        make_btn("🏠 Main Menu", style="primary", callback_data="act_main_menu"),
    )
    return kb


def get_cancel_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.row(
        make_btn("❌ Cancel", style="danger", callback_data="act_cancel"),
        make_btn("🏠 Main Menu", style=cfg_btn_theme("links") or "primary", callback_data="act_main_menu"),
    )
    return kb


def get_result_keyboard(module_cb: str = None) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    if module_cb:
        kb.row(
            make_btn("🔄 Search Again", style=cfg_btn_theme("lookup") or "success", callback_data=module_cb),
            make_btn("🏠 Main Menu", style=cfg_btn_theme("links") or "primary", callback_data="act_main_menu"),
        )
    else:
        kb.row(make_btn("🏠 Main Menu", style=cfg_btn_theme("links") or "primary", callback_data="act_main_menu"))
    return kb


# ==================== LIVE STREAMING DASHBOARD ====================
def build_dashboard_stages(user, is_new_welcome: bool = False) -> list:
    uid = user.id if user else 0
    raw_name = user.first_name if (user and user.first_name) else "User"
    name = html.escape(raw_name)
    u = get_user(uid) or {}
    coins = int(u.get("coins", 0))
    refs = int(u.get("referrals", 0))
    lookups = int(u.get("lookups_used", 0))
    plan_str = get_premium_label(uid)
    cost = cfg_lookup_cost()
    bar = progress_bar(refs, total=10, width=10)
    bot_title_up = cfg_bot_name().upper()

    header = f"<b>{html.escape(bot_title_up)} ✅</b>\n\n" if not cfg_banner_video() else ""
    welcome_tag = f"\n🎁 <b>{sc('Welcome Bonus Credited')}: +{cfg_welcome_bonus()} Coins!</b>" if is_new_welcome else ""

    s1 = f"{header}👋 <b>{sc('Hello')}, {name}!</b>{welcome_tag}"

    s2 = (
        f"{s1}\n\n"
        f"🪪 <b>{sc('User Dashboard')}</b>\n"
        f"{DIVIDER}\n"
        f"👤 {sc('Name')}: <b>{name}</b>\n"
        f"🆔 {sc('Id')}: <code>{uid}</code>\n"
        f"🔰 {sc('Plan')}: <b>{html.escape(plan_str)}</b>\n"
        f"{DIVIDER}"
    )

    s3 = (
        f"{s2}\n"
        f"🔗 {sc('Refs')}: <b>{refs}/10</b> (+{cfg_refer_bonus()} Coins/Refer)\n"
        f"📈 {sc('Activity')} {bar}\n"
        f"🔍 {sc('Lookups Done')}: <b>{lookups}</b>\n"
        f"👑 {sc('Admin')}: <b>{'YES' if is_admin(uid) else 'NO'}</b>\n"
        f"{DIVIDER}"
    )

    s4 = (
        f"{s3}\n"
        f"⚡ <b>{sc(cfg_bot_name())}</b>\n"
        f"• {sc('Instant Mobile Number Info Lookup')}\n"
        f"• {sc(f'Lookup Cost: {cost} Coin (Free for Premium)')}\n"
        f"• {sc(f'Refer Bonus: +{cfg_refer_bonus()} Coins & Redeem Codes')}\n"
        f"{DIVIDER}"
    )

    s5 = (
        f"{s4}\n"
        f"🧁 <b>{sc('Balance')}: {coins} COINS</b> 💳\n"
        f"{owner_footer_line()}\n\n"
        f"{powered_by_line()}"
    )
    return [s1, s2, s3, s4, s5]


def stream_dashboard(chat_id: int, user, edit_msg_id: int = None, is_media: bool = False, is_new_welcome: bool = False):
    stages = build_dashboard_stages(user, is_new_welcome=is_new_welcome)
    keyboard = get_main_menu_keyboard(user.id if user else None)

    if edit_msg_id:
        safe_edit_or_send(chat_id, edit_msg_id, stages[-1], reply_markup=keyboard, is_media=is_media)
        return

    try:
        bot.send_chat_action(chat_id, "typing")
    except Exception:
        pass

    bot_name = cfg_bot_name()
    draft_id = secrets.randbelow(2_000_000_000) + 1
    loading_frames = [
        (f"Opening {bot_name}...", 0.38),
        ("STARTING...", 0.30),
        (f"Opening {bot_name}...", 0.38),
        ("STARTING...", 0.28),
    ]

    draft_supported = False
    for frame_txt, delay in loading_frames:
        if send_draft(chat_id, draft_id, frame_txt):
            draft_supported = True
            time.sleep(delay)
        else:
            break

    banner_vid = cfg_banner_video()
    if banner_vid:
        sent_v = tg_api(
            "sendVideo",
            {"chat_id": chat_id, "video": banner_vid, "caption": stages[0], "parse_mode": "HTML"},
        )
        if sent_v:
            mid = sent_v["message_id"]
            for idx in range(1, len(stages)):
                time.sleep(0.18)
                markup = keyboard if idx == len(stages) - 1 else None
                edit_ui(chat_id, mid, stages[idx], reply_markup=markup, is_media=True)
            trigger_reaction_4s(chat_id, mid, "⚡")
            return

    preview_url = cfg_banner_preview_url()
    if draft_supported:
        dash_draft_id = secrets.randbelow(2_000_000_000) + 1
        for chunk in stages:
            send_draft(chat_id, dash_draft_id, chunk)
            time.sleep(0.18)
        sent = safe_send_message(chat_id, stages[-1], reply_markup=keyboard, preview_url=preview_url)
        if sent:
            trigger_reaction_4s(chat_id, sent.message_id, "⚡")
        return

    sent = safe_send_message(chat_id, f"<i>Opening {html.escape(bot_name)}...</i>")
    if sent:
        mid = sent.message_id
        time.sleep(0.24)
        safe_edit_or_send(chat_id, mid, "<b>STARTING...</b>")
        time.sleep(0.20)
        for idx, chunk in enumerate(stages):
            markup = keyboard if idx == len(stages) - 1 else None
            safe_edit_or_send(chat_id, mid, chunk, reply_markup=markup)
            if idx < len(stages) - 1:
                time.sleep(0.18)
        trigger_reaction_4s(chat_id, mid, "⚡")


# ==================== ORDERED OUTPUT RECORD FORMATTER ====================
# Exact Order Requested:
#   1. Name
#   2. Father Name
#   3. Mobile Number
#   4. Alt Number
#   5. Mail (ONLY if present & non-empty; omitted if absent/empty!)
#   6. Any other useful extra fields (e.g., Circle/Operator) if present
#   7. Address (ALWAYS LAST!)

IGNORED_KEYS = {
    "api_key", "key_owner", "key_usage", "key_expiry", "key_enabled",
    "daily_limit", "daily_used", "timestamp", "key_info", "credit",
    "credits", "developer", "owner", "api_owner", "note", "status",
    "result", "action", "searched", "service", "endpoint", "channel",
    "success", "telegram", "found", "count", "message", "msg",
    "id", "id_number", "aadhar", "aadhaar", "aadhar_number", "aadhaar_number",
    "uid", "uidai", "rrn", "mynumber",
}

NAME_KEYS = ("name", "full_name", "fullname", "customer_name", "subscriber_name", "owner_name", "cname", "user_name", "username")
FATHER_KEYS = ("fname", "f_name", "father_name", "fathername", "father", "f", "s_o", "so", "guardian", "guardian_name", "parent_name", "care_of")
MOBILE_KEYS = ("mobile", "mobile_number", "mob", "number", "num", "phone", "phone_number", "contact", "msisdn")
ALT_KEYS = ("alt", "alt_number", "alt_mobile", "alt_num", "alt_phone", "alternate", "alternate_number", "alternate_mobile", "secondary_mobile", "other_number", "alt_no")
MAIL_KEYS = ("email", "mail", "email_id", "e_mail", "gmail", "email_address")
ADDRESS_KEYS = ("address", "addr", "full_address", "permanent_address", "current_address", "location", "residence", "home_address")

EMPTY_SENTINELS = {"", "n/a", "na", "none", "null", "nil", "-", "--", "not available", "undefined", "false"}


def _clean_val(val) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if s.lower() in EMPTY_SENTINELS:
        return ""
    return s


def _clean_address(val) -> str:
    s = _clean_val(val)
    if not s:
        return ""
    s = s.replace("!", ", ")
    s = re.sub(r"\s*,\s*", ", ", s)
    s = re.sub(r"(,\s*){2,}", ", ", s)
    s = s.strip(" ,")
    return s


def _is_sensitive_key(k: str) -> bool:
    kl = k.lower().strip()
    return any(tok in kl for tok in ("aadhar", "aadhaar", "uidai", "rrn", "mynumber"))


def _flatten_record(d: dict) -> dict:
    flat = {}
    for k, v in d.items():
        kl = str(k).strip().lower()
        if isinstance(v, dict):
            sub = _flatten_record(v)
            for sk, sv in sub.items():
                if sk not in flat or not _clean_val(flat[sk]):
                    flat[sk] = sv
        elif isinstance(v, list):
            if v and all(not isinstance(x, (dict, list)) for x in v):
                joined = ", ".join(str(x).strip() for x in v if _clean_val(x))
                flat[kl] = joined
        else:
            flat[kl] = v
    return flat


def format_ordered_record_lines(d: dict, prefix: str = "◈ ") -> list:
    flat = _flatten_record(d)
    used_keys = set()

    def pick_first(key_tuple):
        for k in key_tuple:
            if k in flat:
                used_keys.add(k)
                val = _clean_val(flat[k])
                if val:
                    return val
        return ""

    name_val = pick_first(NAME_KEYS)
    father_val = pick_first(FATHER_KEYS)
    mobile_val = pick_first(MOBILE_KEYS)
    alt_val = pick_first(ALT_KEYS)
    mail_val = pick_first(MAIL_KEYS)

    addr_raw = ""
    for k in ADDRESS_KEYS:
        if k in flat:
            used_keys.add(k)
            cand = _clean_address(flat[k])
            if cand and not addr_raw:
                addr_raw = cand

    has_standard_fields = any(
        k in flat for k in (NAME_KEYS + FATHER_KEYS + MOBILE_KEYS + ALT_KEYS + MAIL_KEYS + ADDRESS_KEYS)
    )

    lines = []
    if has_standard_fields:
        # 1. Name
        lines.append(f"{prefix}<b>{sc('NAME')}</b> : <code>{html.escape(name_val or 'N/A')}</code>")
        # 2. Father Name
        lines.append(f"{prefix}<b>{sc('FATHER NAME')}</b> : <code>{html.escape(father_val or 'N/A')}</code>")
        # 3. Mobile Number
        lines.append(f"{prefix}<b>{sc('MOBILE NUMBER')}</b> : <code>{html.escape(mobile_val or 'N/A')}</code>")
        # 4. Alt Number
        lines.append(f"{prefix}<b>{sc('ALT NUMBER')}</b> : <code>{html.escape(alt_val or 'N/A')}</code>")
        # 5. Mail (ONLY if present and non-empty!)
        if mail_val:
            lines.append(f"{prefix}<b>{sc('MAIL')}</b> : <code>{html.escape(mail_val)}</code>")

        # 6. Any extra useful fields (e.g., Circle / Operator / State) before Address
        for k, v in flat.items():
            if k in used_keys or k in IGNORED_KEYS or _is_sensitive_key(k):
                continue
            cv = _clean_val(v)
            if not cv:
                continue
            safe_k = html.escape(sc(k.replace("_", " ").upper()))
            lines.append(f"{prefix}<b>{safe_k}</b> : <code>{html.escape(cv)}</code>")

        # 7. Address (ALWAYS LAST!)
        lines.append(f"{prefix}<b>{sc('ADDRESS')}</b> : <code>{html.escape(addr_raw or 'N/A')}</code>")
    else:
        # Fallback for any custom API that uses non-standard field names
        for k, v in flat.items():
            if k in IGNORED_KEYS or _is_sensitive_key(k):
                continue
            cv = _clean_val(v)
            if not cv:
                continue
            safe_k = html.escape(sc(k.replace("_", " ").upper()))
            lines.append(f"{prefix}<b>{safe_k}</b> : <code>{html.escape(cv)}</code>")

    return lines


def format_response_data(data, title: str, query_val: str) -> str:
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except Exception:
            pass

    bot_title_up = cfg_bot_name().upper()
    subtitle = (
        f"📂 <b>{sc('Module')}:</b> {html.escape(sc(str(title).upper()))}\n"
        f"🎯 <b>{sc('Target')}:</b> <code>{html.escape(str(query_val).upper())}</code>"
    )

    for _ in range(3):
        if isinstance(data, dict):
            if data.get("found") is False or data.get("count") == 0:
                return format_modern_msg(
                    f"{bot_title_up} • NO DATA",
                    subtitle,
                    [f"⚠️ <b>{sc('Status')}:</b> NO DATA FOUND ❌", f"\n{owner_footer_line()}"],
                    use_quote=True,
                )
            unwrapped = False
            for k in ("result", "results", "data", "response", "info", "records", "details", "user_info", "profile"):
                if k in data and isinstance(data[k], (list, dict)):
                    data = data[k]
                    unwrapped = True
                    break
            if not unwrapped:
                break

    body_lines = []
    if isinstance(data, list):
        if not data:
            return format_modern_msg(
                f"{bot_title_up} • NO DATA",
                subtitle,
                [f"⚠️ <b>{sc('Status')}:</b> NO DATA FOUND ❌", f"\n{owner_footer_line()}"],
                use_quote=True,
            )
        for idx, item in enumerate(data, 1):
            if isinstance(item, dict):
                body_lines.append(f"📌 <b>{sc(f'RECORD #{idx}')}</b>")
                extracted = format_ordered_record_lines(item, prefix="├── ")
                body_lines.extend(extracted)
                body_lines.append(DIVIDER)
            else:
                body_lines.append(f"├── <b>{sc('INFO')}</b> : <code>{html.escape(str(item))}</code>")
        if body_lines and body_lines[-1] == DIVIDER:
            body_lines.pop()
    elif isinstance(data, dict):
        extracted_lines = format_ordered_record_lines(data, prefix="◈ ")
        if not extracted_lines:
            return format_modern_msg(
                f"{bot_title_up} • NO DATA",
                subtitle,
                [f"⚠️ <b>{sc('Status')}:</b> NO DATA FOUND ❌", f"\n{owner_footer_line()}"],
                use_quote=True,
            )
        body_lines.extend(extracted_lines)
    else:
        body_lines.append(f"◈ <b>{sc('RESPONSE')}</b> : <code>{html.escape(str(data))}</code>")

    body_lines.append(f"\n{owner_footer_line()}")
    output = format_modern_msg(
        f"{bot_title_up} • OSINT REPORT",
        subtitle,
        body_lines,
        use_quote=True,
    )
    if len(output) > 4000:
        output = output[:3880] + f"...</blockquote>\n{owner_footer_line()}\n\n{powered_by_line()}"
    return output


# ==================== LIVE NUMBER API MANAGER (NEW API ALWAYS OVERRIDES OLD) ====================
def get_active_num_api():
    """
    Returns (api_url, api_key).
    Admin Panel / /addapinum updates write directly to BOTH SQLite override & config.json,
    and clear cache immediately so the OLD API is NEVER used once a new API is added.
    """
    cfg = load_config()
    cfg_url = str(cfg.get("apis", {}).get("num_lookup_api", "")).strip()
    cfg_key = str(cfg.get("apis", {}).get("num_lookup_api_key", "")).strip()

    db_override_set = get_db_setting("num_api_overridden")
    if db_override_set == "1":
        db_url = get_db_setting("num_lookup_api", "")
        db_key = get_db_setting("num_lookup_api_key", cfg_key)
        # If admin deleted it via Admin Panel, db_url is "" -> stay empty (don't fall back to old URL!)
        return str(db_url).strip(), str(db_key).strip()

    return cfg_url, cfg_key


def set_active_num_api(new_url: str, new_key: str = None):
    cfg = load_config(force=True)
    cfg.setdefault("apis", {})
    cfg["apis"]["num_lookup_api"] = new_url.strip()
    if new_key is not None:
        cfg["apis"]["num_lookup_api_key"] = new_key.strip()
    save_config(cfg)

    set_db_setting("num_api_overridden", "1")
    set_db_setting("num_lookup_api", cfg["apis"]["num_lookup_api"])
    set_db_setting("num_lookup_api_key", cfg["apis"].get("num_lookup_api_key", ""))
    return cfg["apis"]["num_lookup_api"], cfg["apis"].get("num_lookup_api_key", "")


def clear_active_num_api():
    cfg = load_config(force=True)
    cfg.setdefault("apis", {})
    cfg["apis"]["num_lookup_api"] = ""
    save_config(cfg)

    set_db_setting("num_api_overridden", "1")
    set_db_setting("num_lookup_api", "")


def build_api_request(api_template: str, api_key: str, number_val: str):
    """Smart URL builder supporting ANY custom Number API format pasted in Admin Panel."""
    url = str(api_template or "").strip()
    if not url:
        return None, {}

    encoded_q = urllib.parse.quote(str(number_val), safe="")
    encoded_k = urllib.parse.quote(str(api_key or ""), safe="")

    replaced = False
    for ph in ("{number}", "{num}", "{mobile}", "{phone}", "{query}", "{q}", "{input}"):
        if ph in url:
            url = url.replace(ph, encoded_q)
            replaced = True

    for kph in ("{api_key}", "{key}", "{apikey}"):
        if kph in url:
            url = url.replace(kph, encoded_k)

    if not replaced:
        param_pat = r"([?&](?:number|num|mobile|mob|phone|ph|msisdn|contact|query|q|search|target|input|value|no)=)[^&]*"
        if re.search(param_pat, url, flags=re.IGNORECASE):
            url = re.sub(param_pat, rf"\g<1>{encoded_q}", url, count=1, flags=re.IGNORECASE)
        elif re.search(r"/\d{10}(?=[/?#]|$)", url):
            url = re.sub(r"/\d{10}(?=[/?#]|$)", f"/{encoded_q}", url, count=1)
        elif url.endswith("="):
            url = url + encoded_q
        else:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}number={encoded_q}"

    req_headers = dict(HEADERS)
    if api_key:
        req_headers["X-API-Key"] = str(api_key)
    return url, req_headers


# ==================== LOOKUP FETCH WORKER ====================
def build_progress_text(percent: int) -> str:
    bar = progress_bar(percent, total=100, width=10)
    if percent < 35:
        step_txt = "Connecting to OSINT Nodes..."
    elif percent < 65:
        step_txt = "Scanning Database Records..."
    elif percent < 95:
        step_txt = "Decrypting & Formatting Results..."
    else:
        step_txt = "Lookup Complete! Preparing Report..."
    return (
        f"⚡ <b>{sc('SEARCHING IN PROGRESS')}</b>\n"
        f"{DIVIDER}\n"
        f"📊 {bar}\n"
        f"🔄 <i>{sc(step_txt)}</i>\n"
        f"{DIVIDER}\n"
        f"{powered_by_line()}"
    )


def send_insufficient_coins(chat_id: int, user_id: int):
    cost = cfg_lookup_cost()
    bal = get_coins(user_id)
    box = format_modern_msg(
        "INSUFFICIENT COINS",
        "<i>You do not have enough coins for this lookup.</i>",
        [
            f"🪙 <b>{sc('Required')}:</b> {cost} Coin",
            f"🧁 <b>{sc('Your Balance')}:</b> {bal} Coins",
            DIVIDER,
            f"💜 Refer friends to earn <b>+{cfg_refer_bonus()} Coins/Refer</b> or claim a Redeem Code!",
            f"\n{owner_footer_line()}",
        ],
        use_quote=True,
    )
    kb = InlineKeyboardMarkup()
    kb.row(
        make_btn("💜 Refer & Earn", style=cfg_btn_theme("utility") or "danger", callback_data="menu_refer"),
        make_btn("🎟 Redeem Code", style=cfg_btn_theme("utility") or "danger", callback_data="menu_redeem"),
    )
    kb.row(make_btn("🏠 Main Menu", style=cfg_btn_theme("links") or "primary", callback_data="act_main_menu"))
    sent = safe_send_message(chat_id, box, reply_markup=kb)
    if sent:
        trigger_reaction_4s(chat_id, sent.message_id, "🔒")


def fetch_and_send(message, query_val: str, module_cb: str = "menu_num"):
    chat_id = message.chat.id
    user = message.from_user
    user_id = user.id
    cost = cfg_lookup_cost()
    is_free_user = is_admin(user_id) or is_premium(user_id)

    if not is_free_user and get_coins(user_id) < cost:
        send_insufficient_coins(chat_id, user_id)
        return

    api_template, api_key = get_active_num_api()
    if not api_template:
        err = format_modern_msg(
            "API NOT CONFIGURED",
            "",
            [f"⚠️ <b>{sc('Notice')}:</b> Number Lookup API is currently not set by Admin."],
            use_quote=True,
        )
        safe_send_message(chat_id, err, reply_markup=get_result_keyboard(module_cb))
        return

    api_url, req_headers = build_api_request(api_template, api_key, query_val)
    trigger_reaction_4s(chat_id, message.message_id, "⚡")

    try:
        bot.send_chat_action(chat_id, "typing")
    except Exception:
        pass

    api_holder = {"response": None, "error": None, "done": False}

    def fetch_worker():
        try:
            api_holder["response"] = API_HTTP.get(api_url, headers=req_headers, timeout=30)
        except Exception as err:
            api_holder["error"] = err
        finally:
            api_holder["done"] = True

    threading.Thread(target=fetch_worker, daemon=True).start()

    draft_id = secrets.randbelow(2_000_000_000) + 1
    use_draft = send_draft(chat_id, draft_id, build_progress_text(25))
    wait_msg = None if use_draft else safe_send_message(chat_id, build_progress_text(25))

    progress = 25
    while not api_holder["done"]:
        time.sleep(0.24)
        if progress < 90:
            progress = min(90, progress + random.randint(15, 25))
            if use_draft:
                send_draft(chat_id, draft_id, build_progress_text(progress))
            elif wait_msg:
                safe_edit_or_send(chat_id, wait_msg.message_id, build_progress_text(progress))

    if api_holder["error"] is not None:
        err_box = format_modern_msg(
            "SYSTEM ERROR",
            "",
            [f"⚠️ <code>{html.escape(str(api_holder['error']))}</code>", "<i>Your coins were not deducted.</i>"],
            use_quote=True,
        )
        if wait_msg:
            safe_edit_or_send(chat_id, wait_msg.message_id, err_box, reply_markup=get_result_keyboard(module_cb))
        else:
            safe_send_message(chat_id, err_box, reply_markup=get_result_keyboard(module_cb))
        return

    response = api_holder["response"]
    if response.status_code == 200:
        if not is_free_user and cost > 0:
            adjust_coins(user_id, -cost)
        increment_lookup_count(user_id)

        if use_draft:
            send_draft(chat_id, draft_id, build_progress_text(100))
            time.sleep(0.14)
        elif wait_msg:
            safe_edit_or_send(chat_id, wait_msg.message_id, build_progress_text(100))
            time.sleep(0.14)

        try:
            data = response.json()
            final_output = format_response_data(data, "Number Info", query_val)
        except ValueError:
            final_output = format_response_data(response.text, "Number Info", query_val)

        if wait_msg:
            try:
                bot.delete_message(chat_id, wait_msg.message_id)
            except Exception:
                pass

        sent_res = safe_send_message(chat_id, final_output, reply_markup=get_result_keyboard(module_cb))
        if sent_res:
            trigger_reaction_4s(chat_id, sent_res.message_id, random.choice(["🎉", "🔥", "⚡", "💎", "🚀"]))
    else:
        err_box = format_modern_msg(
            "API ERROR",
            "",
            [
                f"❌ <b>{sc('Server Status Code')}:</b> <code>{response.status_code}</code>",
                "<i>Your coins were not deducted.</i>",
            ],
            use_quote=True,
        )
        if wait_msg:
            safe_edit_or_send(chat_id, wait_msg.message_id, err_box, reply_markup=get_result_keyboard(module_cb))
        else:
            safe_send_message(chat_id, err_box, reply_markup=get_result_keyboard(module_cb))


def clean_phone_number(raw_text: str) -> str:
    cleaned = re.sub(r"[\s\-()]+", "", raw_text or "")
    if cleaned.startswith("+91") and len(cleaned) == 13:
        return cleaned[3:]
    if cleaned.startswith("91") and len(cleaned) == 12:
        return cleaned[2:]
    return cleaned.lstrip("+")


def send_module_prompt(chat_id: int, user_id: int, edit_msg_id: int = None, is_media: bool = False):
    set_state(chat_id, "STATE_NUM")
    bal_disp = "UNLIMITED (VIP/ADMIN)" if (is_admin(user_id) or is_premium(user_id)) else f"{get_coins(user_id)} Coins"
    body = [
        f"🔍 <b>{sc('Send 10-digit mobile number')}</b>",
        f"💡 {sc('Example')}: <code>9876543210</code>",
        DIVIDER,
        f"🧁 <b>{sc('Your Balance')}:</b> {bal_disp}",
        f"🪙 <b>{sc('Cost Per Lookup')}:</b> {cfg_lookup_cost()} Coin (Free for Premium)",
        f"\n{owner_footer_line()}",
    ]
    box = format_modern_msg("NUMBER INFO LOOKUP", "", body, "SEND INPUT IN CHAT NOW", use_quote=True)
    safe_edit_or_send(chat_id, edit_msg_id, box, reply_markup=get_cancel_keyboard(), is_media=is_media)


# ==================== SHARED ADMIN VIEW BUILDERS (FIXED & SAFE) ====================
def build_stats_box() -> str:
    try:
        with DB_LOCK:
            conn = get_db_conn()
            c = conn.cursor()
            c.execute("SELECT COUNT(*) FROM users")
            total_u = int(c.fetchone()[0] or 0)
            c.execute("SELECT COALESCE(SUM(coins), 0) FROM users")
            total_coins = int(c.fetchone()[0] or 0)
            c.execute("SELECT COALESCE(SUM(lookups_used), 0) FROM users")
            total_lookups = int(c.fetchone()[0] or 0)
            c.execute("SELECT COALESCE(SUM(referrals), 0) FROM users")
            total_refs = int(c.fetchone()[0] or 0)
            c.execute("SELECT COUNT(*) FROM redeem_codes WHERE uses_left > 0")
            active_codes = int(c.fetchone()[0] or 0)
            conn.close()

        prem_cnt = len(list_premium_users())
        fj_cnt = len(get_force_joins())
        num_api_url, _ = get_active_num_api()
        api_state = "🟢 ACTIVE" if num_api_url else "🔴 NOT SET"

        return format_modern_msg(
            "BOT STATISTICS",
            f"<i>{html.escape(cfg_bot_name())}</i>",
            [
                f"👥 <b>{sc('Total Users')}:</b> <code>{total_u}</code>",
                f"💎 <b>{sc('Premium Users')}:</b> <code>{prem_cnt}</code>",
                f"🔍 <b>{sc('Total Lookups')}:</b> <code>{total_lookups}</code>",
                f"🪙 <b>{sc('Total Coins Held')}:</b> <code>{total_coins}</code>",
                f"🤝 <b>{sc('Total Referrals')}:</b> <code>{total_refs}</code>",
                f"🎟 <b>{sc('Active Redeem Codes')}:</b> <code>{active_codes}</code>",
                f"📢 <b>{sc('Force Join Channels')}:</b> <code>{fj_cnt}</code>",
                f"👑 <b>{sc('Total Admins')}:</b> <code>{len(cfg_admin_ids())}</code>",
                DIVIDER,
                f"📱 <b>{sc('Number Lookup API')}:</b> {api_state}",
            ],
            use_quote=True,
        )
    except Exception as e:
        print(f"[STATS ERROR] {traceback.format_exc()}")
        return format_modern_msg("BOT STATS ERROR", "", [f"❌ <code>{html.escape(str(e))}</code>"], use_quote=True)


def build_users_list_box() -> str:
    with DB_LOCK:
        conn = get_db_conn()
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM users")
        total = int(c.fetchone()[0] or 0)
        c.execute("SELECT * FROM users ORDER BY joined_at DESC LIMIT 40")
        rows = [dict(r) for r in c.fetchall()]
        conn.close()

    lines = [f"👥 <b>{sc('Total Registered Users')}:</b> <code>{total}</code>\n"]
    if not rows:
        lines.append("❌ No users registered yet.")
    else:
        now = time.time()
        for idx, u in enumerate(rows, 1):
            uname = f"@{html.escape(u['username'])}" if u.get("username") else "NoUsername"
            exp = float(u.get("premium_expiry") or 0)
            vip = " 💎" if (exp == -1.0 or exp > now) else ""
            lines.append(f"{idx}. <code>{u['user_id']}</code> ({uname}) — <b>{int(u.get('coins') or 0)}c</b>{vip}")
    return format_modern_msg("USERS LIST (LATEST 40)", "", lines, use_quote=True)


def build_premium_list_box() -> str:
    rows = list_premium_users()
    if not rows:
        return format_modern_msg("PREMIUM USERS", "", ["❌ No active premium users found."], use_quote=True)
    lines = []
    for idx, u in enumerate(rows, 1):
        uname = f"@{html.escape(u['username'])}" if u.get("username") else "NoUsername"
        exp = float(u.get("premium_expiry") or 0)
        exp_txt = "LIFETIME" if exp == -1.0 else datetime.fromtimestamp(exp).strftime("%Y-%m-%d %H:%M")
        lines.append(f"{idx}. <code>{u['user_id']}</code> ({uname}) — <code>{exp_txt}</code>")
    return format_modern_msg(f"PREMIUM LIST ({len(rows)})", "", lines, use_quote=True)


def build_active_redeems_box() -> str:
    rows = list_active_redeem_codes()
    if not rows:
        return format_modern_msg("ACTIVE REDEEM CODES", "", ["❌ No active redeem codes found."], use_quote=True)
    lines = [
        f"🎟 <code>{html.escape(r['code'])}</code> — <b>{r['credits']} Coins</b> ({r['uses_left']}/{r['max_uses']} left)"
        for r in rows[:30]
    ]
    return format_modern_msg(f"ACTIVE REDEEM CODES ({len(rows)})", "", lines, use_quote=True)


def build_fj_list_box() -> str:
    rows = get_force_joins()
    if not rows:
        return format_modern_msg("FORCE JOIN LIST", "", ["❌ No active Force Join channels."], use_quote=True)
    lines = [
        f"{i}. <b>{html.escape(r['title'])}</b>\n   🆔 <code>{html.escape(r['channel_id'])}</code>\n   🔗 {html.escape(r['link'])}"
        for i, r in enumerate(rows, 1)
    ]
    return format_modern_msg(f"ACTIVE FORCE JOINS ({len(rows)})", "", lines, use_quote=True)


def build_api_list_box() -> str:
    num_url, num_key = get_active_num_api()
    return format_modern_msg(
        "ACTIVE NUMBER LOOKUP API",
        "",
        [
            f"📱 <b>{sc('Number API URL')}:</b>\n<code>{html.escape(num_url or 'NOT SET')}</code>",
            f"🔑 <b>{sc('API Key')}:</b> <code>{html.escape(num_key or 'None')}</code>",
        ],
        use_quote=True,
    )


def admin_commands_text() -> str:
    return (
        f"👑 <b>{sc('ADMIN COMMANDS')}</b>\n"
        f"{DIVIDER}\n\n"
        f"<b>Settings:</b>\n"
        f"<code>/admin</code> - Open Admin Panel\n"
        f"<code>/stats</code> - Bot Stats\n"
        f"<code>/users</code> - Users List\n"
        f"<code>/setpremium [ID/@user] [Days]</code> - Give Premium\n"
        f"<code>/removepremium [ID/@user]</code> - Remove Premium\n"
        f"<code>/premiumusers</code> - Premium List\n"
        f"<code>/addcredit [ID/@user] [Amt]</code> - Add Credits\n"
        f"<code>/deductcredit [ID/@user] [Amt]</code> - Deduct Credits\n"
        f"<code>/gencode [Coins] [Uses]</code> - Auto VOLGA+Code\n"
        f"<code>/broadcast [Msg]</code> - Broadcast\n\n"
        f"<b>Admin:</b>\n"
        f"<code>/addadmin [ID]</code> - Make Admin\n"
        f"<code>/removeadmin [ID]</code> - Remove Admin\n\n"
        f"<b>Force Join:</b>\n"
        f"<code>/setfj [Channel_ID] [Link] [Title]</code> - Add Force Join\n"
        f"<code>/delfj [No/ID/all]</code> - Delete Force Join\n"
        f"<code>/allfj</code> - List Force Joins\n\n"
        f"<b>API Management:</b>\n"
        f"<code>/addapinum [URL] [Key]</code> - Set Number API\n"
        f"<code>/delapinum</code> - Delete Number API\n"
        f"<code>/listapi</code> - View Number API\n\n"
        f"{DIVIDER}\n"
        f"{powered_by_line()}"
    )


# ==================== ADMIN SLASH COMMANDS (OWNER + ADDED ADMINS) ====================
@bot.message_handler(commands=["admincommands"])
def cmd_admincommands(message):
    if not is_admin(message.from_user.id):
        return
    trigger_reaction_4s(message.chat.id, message.message_id, "👑")
    safe_send_message(message.chat.id, admin_commands_text(), reply_markup=get_admin_panel_keyboard(1))


@bot.message_handler(commands=["admin"])
def cmd_admin_panel(message):
    if not is_admin(message.from_user.id):
        return
    pop_state(message.chat.id)
    trigger_reaction_4s(message.chat.id, message.message_id, "👑")
    box = format_modern_msg(
        "ADMIN PANEL (1/2)",
        "<i>Users, Premium, Credits, Redeem Codes & Broadcast</i>",
        [owner_footer_line()],
    )
    safe_send_message(message.chat.id, box, reply_markup=get_admin_panel_keyboard(1))


@bot.message_handler(commands=["stats"])
def cmd_stats(message):
    if not is_admin(message.from_user.id):
        return
    trigger_reaction_4s(message.chat.id, message.message_id, "⚡")
    safe_send_message(message.chat.id, build_stats_box(), reply_markup=get_admin_back_kb(1))


@bot.message_handler(commands=["users"])
def cmd_users(message):
    if not is_admin(message.from_user.id):
        return
    trigger_reaction_4s(message.chat.id, message.message_id, "⚡")
    safe_send_message(message.chat.id, build_users_list_box(), reply_markup=get_admin_back_kb(1))


@bot.message_handler(commands=["setpremium"])
def cmd_setpremium(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 3:
        safe_send_message(
            message.chat.id,
            format_modern_msg("FAILED — INVALID FORMAT ❌", "", ["❌ Usage: <code>/setpremium [ID/@user] [Days]</code>", "💡 Use <code>0</code> for Lifetime."], use_quote=True),
        )
        return
    target_id = resolve_user_id(parts[1])
    days = parse_days_arg(parts[2])
    if not target_id or days is None:
        safe_send_message(
            message.chat.id,
            format_modern_msg("FAILED ❌", "", ["❌ Invalid User ID/@username or Days!", "💡 Example: <code>/setpremium 123456789 30</code>"], use_quote=True),
        )
        return
    set_premium(target_id, days)
    dur_str = "LIFETIME" if days <= 0 else f"{days} Day(s)"
    trigger_reaction_4s(message.chat.id, message.message_id, "🎉")
    safe_send_message(
        message.chat.id,
        format_modern_msg("PREMIUM GRANTED ✅", "", [f"🆔 <b>{sc('User ID')}:</b> <code>{target_id}</code>", f"⏳ <b>{sc('Duration')}:</b> <b>{dur_str}</b>"], use_quote=True),
        reply_markup=get_admin_back_kb(1),
    )
    try:
        safe_send_message(
            target_id,
            format_modern_msg("VIP PREMIUM ACTIVATED!", "<i>Admin upgraded your account!</i>", [f"💎 <b>{sc('Validity')}:</b> {dur_str}", "⚡ Enjoy unlimited free Number Info lookups!"], use_quote=True),
        )
    except Exception:
        pass


@bot.message_handler(commands=["removepremium"])
def cmd_removepremium(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ Usage: <code>/removepremium [ID/@user]</code>"], use_quote=True))
        return
    target_id = resolve_user_id(parts[1])
    if not target_id:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ User not found! Send numeric User ID or valid @username."], use_quote=True))
        return
    had_prem = remove_premium(target_id)
    trigger_reaction_4s(message.chat.id, message.message_id, "🔥")
    note = f"✅ Removed Premium from <code>{target_id}</code>." if had_prem else f"ℹ️ User <code>{target_id}</code> is now set to Free (was not active Premium)."
    safe_send_message(message.chat.id, format_modern_msg("PREMIUM UPDATED ✅", "", [note], use_quote=True), reply_markup=get_admin_back_kb(1))


@bot.message_handler(commands=["premiumusers"])
def cmd_premiumusers(message):
    if not is_admin(message.from_user.id):
        return
    trigger_reaction_4s(message.chat.id, message.message_id, "💎")
    safe_send_message(message.chat.id, build_premium_list_box(), reply_markup=get_admin_back_kb(1))


@bot.message_handler(commands=["addcredit"])
def cmd_addcredit(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 3 or not parts[2].isdigit():
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ Usage: <code>/addcredit [ID/@user] [Amt]</code>"], use_quote=True))
        return
    target_id = resolve_user_id(parts[1])
    if not target_id:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ User not found!"], use_quote=True))
        return
    amt = int(parts[2])
    new_bal = adjust_coins(target_id, amt)
    trigger_reaction_4s(message.chat.id, message.message_id, "🎉")
    safe_send_message(
        message.chat.id,
        format_modern_msg("CREDITS ADDED ✅", "", [f"🆔 <code>{target_id}</code>", f"🪙 <b>+{amt} Coins</b>", f"💰 Balance: <b>{new_bal} Coins</b>"], use_quote=True),
        reply_markup=get_admin_back_kb(1),
    )
    try:
        safe_send_message(
            target_id,
            format_modern_msg("COINS CREDITED!", "", [f"🪙 <b>+{amt} Coins</b> added by Admin!", f"💰 Balance: <b>{new_bal} Coins</b>"], use_quote=True),
        )
    except Exception:
        pass


@bot.message_handler(commands=["deductcredit"])
def cmd_deductcredit(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 3 or not parts[2].isdigit():
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ Usage: <code>/deductcredit [ID/@user] [Amt]</code>"], use_quote=True))
        return
    target_id = resolve_user_id(parts[1])
    if not target_id:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ User not found!"], use_quote=True))
        return
    amt = int(parts[2])
    new_bal = adjust_coins(target_id, -amt)
    trigger_reaction_4s(message.chat.id, message.message_id, "🔥")
    safe_send_message(
        message.chat.id,
        format_modern_msg("CREDITS DEDUCTED ✅", "", [f"🆔 <code>{target_id}</code>", f"💸 <b>-{amt} Coins</b>", f"💰 Balance: <b>{new_bal} Coins</b>"], use_quote=True),
        reply_markup=get_admin_back_kb(1),
    )


@bot.message_handler(commands=["gencode"])
def cmd_gencode(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
        credits, uses = int(parts[1]), int(parts[2])
        custom_code = None
    elif len(parts) >= 4 and parts[2].isdigit() and parts[3].isdigit():
        custom_code = parts[1].strip()
        credits, uses = int(parts[2]), int(parts[3])
    else:
        safe_send_message(
            message.chat.id,
            format_modern_msg(
                "FAILED — INVALID FORMAT ❌",
                "",
                [
                    "❌ Usage: <code>/gencode [Coins] [Users]</code>",
                    "💡 Example: <code>/gencode 20 10</code> (Auto <code>VOLGA+SECRET</code>)",
                ],
                use_quote=True,
            ),
        )
        return

    if credits <= 0 or uses <= 0:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ Coins and Users must be greater than 0!"], use_quote=True))
        return

    code = create_redeem_code(credits, uses, custom_code=custom_code)
    trigger_reaction_4s(message.chat.id, message.message_id, "🎉")
    kb = InlineKeyboardMarkup()
    kb.row(make_btn("📋 Copy Redeem Code", style="success", copy_text=code))
    kb.row(make_btn("⚙️ Admin Panel", style="primary", callback_data="adm_panel_1"))
    safe_send_message(
        message.chat.id,
        format_modern_msg(
            "REDEEM CODE GENERATED ✅",
            f"<code>{html.escape(code)}</code>",
            [
                f"🪙 <b>{sc('Reward')}:</b> {credits} Coins",
                f"👥 <b>{sc('Max Users')}:</b> {uses} (1 claim per user)",
            ],
            use_quote=True,
        ),
        reply_markup=kb,
    )


def _execute_broadcast(admin_chat_id: int, msg_text: str = "", reply_msg=None, show_back_kb: bool = True):
    with DB_LOCK:
        conn = get_db_conn()
        c = conn.cursor()
        c.execute("SELECT user_id FROM users")
        all_uids = [r[0] for r in c.fetchall()]
        conn.close()

    sent_cnt, failed_cnt = 0, 0
    ann_box = format_modern_msg("OFFICIAL ANNOUNCEMENT", "", [f"📣 {html.escape(msg_text)}", f"\n{owner_footer_line()}"], use_quote=True)

    for uid in all_uids:
        try:
            if reply_msg:
                bot.copy_message(uid, admin_chat_id, reply_msg.message_id)
            else:
                safe_send_message(uid, ann_box)
            sent_cnt += 1
        except Exception:
            failed_cnt += 1
        time.sleep(0.025)

    res = safe_send_message(
        admin_chat_id,
        format_modern_msg(
            "BROADCAST COMPLETE ✅",
            "",
            [f"✅ <b>{sc('Delivered')}:</b> <code>{sent_cnt}</code>", f"❌ <b>{sc('Failed')}:</b> <code>{failed_cnt}</code>"],
            use_quote=True,
        ),
        reply_markup=get_admin_back_kb(1) if show_back_kb else None,
    )
    if res:
        trigger_reaction_4s(admin_chat_id, res.message_id, "🎉")


@bot.message_handler(commands=["broadcast"])
def cmd_broadcast(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    msg_text = parts[1].strip() if len(parts) > 1 else ""
    reply_msg = message.reply_to_message
    if not reply_msg and not msg_text:
        safe_send_message(
            message.chat.id,
            format_modern_msg("FAILED ❌", "", ["❌ Usage: <code>/broadcast [Message]</code> or reply to media."], use_quote=True),
        )
        return
    trigger_reaction_4s(message.chat.id, message.message_id, "⚡")
    threading.Thread(
        target=_execute_broadcast,
        args=(message.chat.id, msg_text, reply_msg, True),
        daemon=True,
    ).start()


@bot.message_handler(commands=["addadmin"])
def cmd_addadmin(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ Usage: <code>/addadmin [ID/@user]</code>"], use_quote=True))
        return
    new_admin = resolve_user_id(parts[1])
    if not new_admin:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ Send a valid numeric User ID!"], use_quote=True))
        return
    cfg = load_config(force=True)
    if new_admin not in cfg["admin_ids"]:
        cfg["admin_ids"].append(new_admin)
        save_config(cfg)
    trigger_reaction_4s(message.chat.id, message.message_id, "👑")
    safe_send_message(
        message.chat.id,
        format_modern_msg("ADMIN ADDED ✅", "", [f"👑 User <code>{new_admin}</code> is now an Admin and can access the Admin Panel!"], use_quote=True),
        reply_markup=get_admin_back_kb(2),
    )
    try:
        safe_send_message(
            new_admin,
            format_modern_msg("ADMIN ACCESS GRANTED 👑", "", ["✅ You have been added as an Admin!", "💡 Tap /start or /admin to open the Admin Panel."], use_quote=True),
        )
    except Exception:
        pass


@bot.message_handler(commands=["removeadmin"])
def cmd_removeadmin(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ Usage: <code>/removeadmin [ID/@user]</code>"], use_quote=True))
        return
    target = resolve_user_id(parts[1])
    if not target:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ Invalid User ID!"], use_quote=True))
        return
    if target == cfg_owner_id():
        safe_send_message(message.chat.id, format_modern_msg("DENIED ❌", "", ["❌ Cannot remove the primary Owner!"], use_quote=True))
        return
    cfg = load_config(force=True)
    if target in cfg["admin_ids"]:
        cfg["admin_ids"].remove(target)
        save_config(cfg)
        msg = f"✅ Removed Admin <code>{target}</code>."
    else:
        msg = f"⚠️ User <code>{target}</code> was not in the Admin list."
    trigger_reaction_4s(message.chat.id, message.message_id, "🔥")
    safe_send_message(message.chat.id, format_modern_msg("ADMIN STATUS", "", [msg], use_quote=True), reply_markup=get_admin_back_kb(2))


@bot.message_handler(commands=["setfj"])
def cmd_setfj(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=3)
    if len(parts) < 4:
        safe_send_message(
            message.chat.id,
            format_modern_msg("FAILED ❌", "", ["❌ Usage: <code>/setfj [Channel_ID] [Link] [Title]</code>"], use_quote=True),
        )
        return
    ch_id, link, title = parts[1].strip(), parts[2].strip(), parts[3].strip()
    if not link.startswith("http"):
        link = f"https://t.me/{link.lstrip('@')}"
    add_force_join(ch_id, link, title)
    trigger_reaction_4s(message.chat.id, message.message_id, "🎉")
    safe_send_message(
        message.chat.id,
        format_modern_msg("FORCE JOIN ADDED ✅", "", [f"📌 <b>{html.escape(title)}</b>", f"🆔 <code>{html.escape(ch_id)}</code>", f"🔗 {html.escape(link)}"], use_quote=True),
        reply_markup=get_admin_back_kb(2),
    )


@bot.message_handler(commands=["delfj"])
def cmd_delfj(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        safe_send_message(message.chat.id, build_fj_list_box(), reply_markup=get_admin_back_kb(2))
        return
    res = delete_force_join(parts[1].strip())
    if not res:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", ["❌ Channel not found! Use <code>/allfj</code> to check."], use_quote=True))
        return
    trigger_reaction_4s(message.chat.id, message.message_id, "🔥")
    msg = "✅ Deleted ALL Force Join channels!" if res == "ALL" else f"🗑 Removed <b>{html.escape(res['title'])}</b> (<code>{html.escape(res['channel_id'])}</code>)."
    safe_send_message(message.chat.id, format_modern_msg("FORCE JOIN DELETED ✅", "", [msg], use_quote=True), reply_markup=get_admin_back_kb(2))


@bot.message_handler(commands=["allfj"])
def cmd_allfj(message):
    if not is_admin(message.from_user.id):
        return
    safe_send_message(message.chat.id, build_fj_list_box(), reply_markup=get_admin_back_kb(2))


def _parse_and_save_num_api(raw_text: str):
    parts = (raw_text or "").strip().split()
    if not parts or not parts[0].lower().startswith(("http://", "https://")):
        return False, "Please provide a valid URL starting with http:// or https://"
    new_url = parts[0].strip()
    new_key = parts[1].strip() if len(parts) >= 2 else None
    saved_url, saved_key = set_active_num_api(new_url, new_key)
    return True, (saved_url, saved_key)


@bot.message_handler(commands=["addapinum"])
def cmd_addapinum(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        safe_send_message(
            message.chat.id,
            format_modern_msg("SET NUMBER LOOKUP API", "", ["<code>/addapinum [API_URL] [Optional_Key]</code>"], use_quote=True),
        )
        return
    ok, res = _parse_and_save_num_api(parts[1])
    if not ok:
        safe_send_message(message.chat.id, format_modern_msg("FAILED ❌", "", [f"❌ {html.escape(str(res))}"], use_quote=True))
        return
    new_url, key_val = res
    trigger_reaction_4s(message.chat.id, message.message_id, "🎉")
    safe_send_message(
        message.chat.id,
        format_modern_msg(
            "NUMBER LOOKUP API UPDATED ✅",
            "",
            [
                f"🔗 <code>{html.escape(new_url)}</code>",
                f"🔑 Key: <code>{html.escape(key_val or 'None')}</code>",
                "✅ Live active immediately — old API replaced!",
            ],
            use_quote=True,
        ),
        reply_markup=get_admin_back_kb(2),
    )


@bot.message_handler(commands=["delapinum"])
def cmd_delapinum(message):
    if not is_admin(message.from_user.id):
        return
    clear_active_num_api()
    trigger_reaction_4s(message.chat.id, message.message_id, "🔥")
    safe_send_message(
        message.chat.id,
        format_modern_msg("NUMBER API DELETED ✅", "", ["🗑 Number Lookup API has been cleared."], use_quote=True),
        reply_markup=get_admin_back_kb(2),
    )


@bot.message_handler(commands=["listapi"])
def cmd_listapi(message):
    if not is_admin(message.from_user.id):
        return
    safe_send_message(message.chat.id, build_api_list_box(), reply_markup=get_admin_back_kb(2))


# ==================== USER /START & CALLBACK ROUTER ====================
@bot.message_handler(commands=["start"])
def start_command(message):
    if message.chat.type in ("channel", "supergroup", "group"):
        return
    chat_id = message.chat.id
    user = message.from_user
    user_id = user.id
    pop_state(chat_id)

    trigger_ghost_reaction_first(chat_id, message.message_id)
    is_brand_new = register_or_update_user(user_id, user.username, user.first_name)

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1 and parts[1].strip().startswith("ref_"):
        ref_raw = parts[1].strip().replace("ref_", "", 1)
        if ref_raw.isdigit():
            save_pending_referrer_if_brand_new(user_id, int(ref_raw), is_brand_new)

    try:
        rm = bot.send_message(chat_id, "⚡", reply_markup=ReplyKeyboardRemove())
        bot.delete_message(chat_id, rm.message_id)
    except Exception:
        pass

    if not check_all_force_joins(user_id):
        send_force_join_prompt(chat_id, animate=True)
        return

    process_referral_reward(user_id)
    stream_dashboard(chat_id, user, is_new_welcome=is_brand_new)


@bot.callback_query_handler(func=lambda call: True)
def handle_all_callbacks(call):
    try:
        _handle_callback_inner(call)
    except Exception as e:
        print(f"[CALLBACK ERROR] {traceback.format_exc()}")
        try:
            fast_answer_cb(call.id, "⚠️ Action error!", show_alert=True)
            safe_send_message(
                call.message.chat.id,
                format_modern_msg("ERROR ❌", "", [f"⚠️ <code>{html.escape(str(e))}</code>"], use_quote=True),
            )
        except Exception:
            pass


def _handle_callback_inner(call):
    user = call.from_user
    user_id = user.id
    chat_id = call.message.chat.id
    msg_id = call.message.message_id
    is_media = bool(getattr(call.message, "video", None) or getattr(call.message, "photo", None) or getattr(call.message, "animation", None))
    data = call.data or ""

    register_or_update_user(user_id, user.username, user.first_name)

    # ---- FORCE JOIN VERIFY ----
    if data == "check_subscription":
        JOIN_CACHE.pop(user_id, None)
        if check_all_force_joins(user_id):
            fast_answer_cb(call.id, "✅ Verified! Welcome.")
            try:
                bot.delete_message(chat_id, msg_id)
            except Exception:
                pass
            process_referral_reward(user_id)
            stream_dashboard(chat_id, user)
        else:
            fast_answer_cb(call.id, "❌ Please join all required channels first!", show_alert=True)
        return

    if not check_all_force_joins(user_id):
        fast_answer_cb(call.id, "🔒 Join required channels first!", show_alert=True)
        send_force_join_prompt(chat_id, animate=False)
        return

    process_referral_reward(user_id)

    # ---- MAIN MENU / CANCEL ----
    if data in ("act_main_menu", "act_cancel"):
        pop_state(chat_id)
        fast_answer_cb(call.id, "🏠 Main Menu")
        stream_dashboard(chat_id, user, edit_msg_id=msg_id, is_media=is_media)
        return

    # ---- USER BUTTONS ----
    if data == "menu_num":
        fast_answer_cb(call.id, "📱 Number Info")
        send_module_prompt(chat_id, user_id, edit_msg_id=msg_id, is_media=is_media)
        return

    if data == "menu_refer":
        pop_state(chat_id)
        fast_answer_cb(call.id, "💜 Refer & Earn")
        u = get_user(user_id) or {}
        refs = int(u.get("referrals", 0))
        ref_link = get_referral_link(user_id)
        reward = cfg_refer_bonus()
        share_txt = f"⚡ {cfg_bot_name()} — Fast Mobile Number Info Lookup Bot! Join here: {ref_link}"
        share_url = f"https://t.me/share/url?url={urllib.parse.quote(share_txt)}"
        box = format_modern_msg(
            "REFER & EARN COINS",
            f"<b>{sc('Your Invite Link')}:</b>\n<code>{html.escape(ref_link)}</code>",
            [
                f"🎁 <b>{sc('Reward')}:</b> +{reward} Coins per verified new user",
                f"👥 <b>{sc('Total Referrals')}:</b> {refs}/10",
                f"📈 {progress_bar(refs, total=10)}",
                f"💰 <b>{sc('Your Balance')}:</b> {get_coins(user_id)} Coins",
                f"\n{owner_footer_line()}",
            ],
            use_quote=True,
        )
        kb = InlineKeyboardMarkup()
        kb.row(
            make_btn("📤 Share Link", style=cfg_btn_theme("lookup") or "success", url=share_url),
            make_btn("📋 Copy Link", style=cfg_btn_theme("lookup") or "success", copy_text=ref_link),
        )
        kb.row(make_btn("🏠 Main Menu", style=cfg_btn_theme("links") or "primary", callback_data="act_main_menu"))
        safe_edit_or_send(chat_id, msg_id, box, reply_markup=kb, is_media=is_media)
        return

    if data == "menu_redeem":
        set_state(chat_id, "STATE_REDEEM")
        fast_answer_cb(call.id, "🎟 Enter Redeem Code")
        box = format_modern_msg(
            "REDEEM GIFT CODE",
            "<i>Send your redeem code in chat now.</i>",
            [f"💡 {sc('Example')}: <code>VOLGA+AB12CD34</code>", f"\n{owner_footer_line()}"],
            "WAITING FOR CODE",
            use_quote=True,
        )
        safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_cancel_keyboard(), is_media=is_media)
        return

    if data == "menu_wallet":
        pop_state(chat_id)
        fast_answer_cb(call.id, "💎 My Wallet")
        u = get_user(user_id) or {}
        box = format_modern_msg(
            "YOUR WALLET & PROFILE",
            "",
            [
                f"🧁 <b>{sc('Balance')}:</b> {get_coins(user_id)} Coins 💳",
                f"🔰 <b>{sc('Plan')}:</b> {html.escape(get_premium_label(user_id))}",
                f"🔍 <b>{sc('Lookups Done')}:</b> {int(u.get('lookups_used', 0))}",
                f"👥 <b>{sc('Referrals')}:</b> {int(u.get('referrals', 0))}",
                f"🪙 <b>{sc('Cost Per Lookup')}:</b> {cfg_lookup_cost()} Coin",
                f"\n{owner_footer_line()}",
            ],
            use_quote=True,
        )
        kb = InlineKeyboardMarkup()
        kb.row(
            make_btn("💜 Refer & Earn", style=cfg_btn_theme("utility") or "danger", callback_data="menu_refer"),
            make_btn("🎟 Redeem Code", style=cfg_btn_theme("utility") or "danger", callback_data="menu_redeem"),
        )
        kb.row(make_btn("🏠 Main Menu", style=cfg_btn_theme("links") or "primary", callback_data="act_main_menu"))
        safe_edit_or_send(chat_id, msg_id, box, reply_markup=kb, is_media=is_media)
        return

    # ==================== ADMIN PANEL CALLBACKS (OWNER + ALL ADDED ADMINS) ====================
    if data.startswith("adm_"):
        if not is_admin(user_id):
            fast_answer_cb(call.id, "❌ Admin Only! Access Denied.", show_alert=True)
            return

        if data == "adm_panel_1":
            pop_state(chat_id)
            fast_answer_cb(call.id, "⚙️ Admin Panel (1/2)")
            box = format_modern_msg(
                "ADMIN PANEL (1/2)",
                "<i>Users, Premium, Credits, Redeem Codes & Broadcast</i>",
                [owner_footer_line()],
            )
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_panel_keyboard(1), is_media=is_media)
            return

        if data == "adm_panel_2":
            pop_state(chat_id)
            fast_answer_cb(call.id, "⚙️ Admin Panel (2/2)")
            box = format_modern_msg(
                "ADMIN PANEL (2/2)",
                "<i>Admins, Force Join Channels & Live Number API</i>",
                [owner_footer_line()],
            )
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_panel_keyboard(2), is_media=is_media)
            return

        if data == "adm_stats":
            pop_state(chat_id)
            fast_answer_cb(call.id, "📊 Bot Stats")
            safe_edit_or_send(chat_id, msg_id, build_stats_box(), reply_markup=get_admin_back_kb(1), is_media=is_media)
            return

        if data == "adm_users":
            pop_state(chat_id)
            fast_answer_cb(call.id, "👥 Users List")
            safe_edit_or_send(chat_id, msg_id, build_users_list_box(), reply_markup=get_admin_back_kb(1), is_media=is_media)
            return

        if data == "adm_prem_list":
            pop_state(chat_id)
            fast_answer_cb(call.id, "👑 Premium List")
            safe_edit_or_send(chat_id, msg_id, build_premium_list_box(), reply_markup=get_admin_back_kb(1), is_media=is_media)
            return

        if data == "adm_list_redeem":
            pop_state(chat_id)
            fast_answer_cb(call.id, "🎟 Active Redeems")
            safe_edit_or_send(chat_id, msg_id, build_active_redeems_box(), reply_markup=get_admin_back_kb(1), is_media=is_media)
            return

        if data == "adm_all_fj":
            pop_state(chat_id)
            fast_answer_cb(call.id, "📋 Force Join List")
            safe_edit_or_send(chat_id, msg_id, build_fj_list_box(), reply_markup=get_admin_back_kb(2), is_media=is_media)
            return

        if data == "adm_list_api":
            pop_state(chat_id)
            fast_answer_cb(call.id, "📡 Number API")
            safe_edit_or_send(chat_id, msg_id, build_api_list_box(), reply_markup=get_admin_back_kb(2), is_media=is_media)
            return

        # Interactive Prompt States (Page 1)
        if data == "adm_set_prem":
            set_state(chat_id, "ADM_SET_PREM")
            fast_answer_cb(call.id, "💎 Give Premium")
            box = format_modern_msg(
                "GIVE PREMIUM",
                "<i>Send User ID (or @username) and Days separated by space:</i>",
                [
                    "✍️ Format: <code>USER_ID DAYS</code>",
                    "💡 Example: <code>123456789 30</code>",
                    "♾️ Lifetime: <code>123456789 0</code> (or <code>lifetime</code>)",
                ],
                use_quote=True,
            )
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_cancel_kb(1), is_media=is_media)
            return

        if data == "adm_rem_prem":
            set_state(chat_id, "ADM_REM_PREM")
            fast_answer_cb(call.id, "🚫 Remove Premium")
            box = format_modern_msg(
                "REMOVE PREMIUM",
                "",
                ["✍️ Send <code>USER_ID</code> (or <code>@username</code>) to remove Premium:"],
                use_quote=True,
            )
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_cancel_kb(1), is_media=is_media)
            return

        if data == "adm_add_credit":
            set_state(chat_id, "ADM_ADD_CREDIT")
            fast_answer_cb(call.id, "🪙 Add Credits")
            box = format_modern_msg("ADD CREDITS", "", ["✍️ Format: <code>USER_ID AMOUNT</code>", "💡 Example: <code>123456789 50</code>"], use_quote=True)
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_cancel_kb(1), is_media=is_media)
            return

        if data == "adm_deduct_credit":
            set_state(chat_id, "ADM_DEDUCT_CREDIT")
            fast_answer_cb(call.id, "💸 Deduct Credits")
            box = format_modern_msg("DEDUCT CREDITS", "", ["✍️ Format: <code>USER_ID AMOUNT</code>", "💡 Example: <code>123456789 10</code>"], use_quote=True)
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_cancel_kb(1), is_media=is_media)
            return

        if data == "adm_gen_redeem":
            set_state(chat_id, "ADM_GEN_REDEEM")
            fast_answer_cb(call.id, "🎁 Generate Redeem")
            box = format_modern_msg(
                "GENERATE VOLGA+ REDEEM CODE",
                "<i>Auto-generates VOLGA+SECRET code (1 claim per user).</i>",
                [
                    "✍️ Send: <code>COINS MAX_USERS</code>",
                    "💡 Example: <code>25 10</code> (25 Coins for 10 different users)",
                    "💡 Single user: <code>50 1</code> (50 Coins for 1 user only)",
                ],
                use_quote=True,
            )
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_cancel_kb(1), is_media=is_media)
            return

        if data == "adm_broadcast":
            set_state(chat_id, "ADM_BROADCAST")
            fast_answer_cb(call.id, "📢 Broadcast")
            box = format_modern_msg(
                "GLOBAL BROADCAST",
                "",
                ["✍️ Send the text, photo, or video you want to broadcast to all users:"],
                use_quote=True,
            )
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_cancel_kb(1), is_media=is_media)
            return

        # Interactive Prompt States (Page 2)
        if data == "adm_add_admin":
            set_state(chat_id, "ADM_ADD_ADMIN")
            fast_answer_cb(call.id, "➕ Add Admin")
            box = format_modern_msg("ADD ADMIN", "", ["✍️ Send numeric <code>USER_ID</code> (or <code>@username</code>) to make Admin:"], use_quote=True)
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_cancel_kb(2), is_media=is_media)
            return

        if data == "adm_rem_admin":
            set_state(chat_id, "ADM_REM_ADMIN")
            fast_answer_cb(call.id, "➖ Remove Admin")
            admins_txt = ", ".join(f"<code>{a}</code>" for a in cfg_admin_ids())
            box = format_modern_msg("REMOVE ADMIN", "", [f"👑 Current Admins: {admins_txt}", "✍️ Send numeric <code>USER_ID</code> to remove:"], use_quote=True)
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_cancel_kb(2), is_media=is_media)
            return

        if data == "adm_set_fj":
            set_state(chat_id, "ADM_SET_FJ")
            fast_answer_cb(call.id, "📢 Add Force Join")
            box = format_modern_msg(
                "ADD FORCE JOIN CHANNEL",
                "",
                [
                    "✍️ Format: <code>CHANNEL_ID LINK TITLE</code>",
                    "💡 Example: <code>-1001234567890 https://t.me/+InviteLink Official Channel</code>",
                ],
                use_quote=True,
            )
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_cancel_kb(2), is_media=is_media)
            return

        if data == "adm_del_fj":
            rows = get_force_joins()
            if not rows:
                fast_answer_cb(call.id, "❌ No Force Join channels found!", show_alert=True)
                safe_edit_or_send(chat_id, msg_id, format_modern_msg("DELETE FORCE JOIN", "", ["❌ No active Force Join channels to delete."], use_quote=True), reply_markup=get_admin_back_kb(2), is_media=is_media)
                return
            set_state(chat_id, "ADM_DEL_FJ")
            fast_answer_cb(call.id, "🗑 Delete Force Join")
            lines = [f"{i}. <b>{html.escape(r['title'])}</b> (<code>{html.escape(r['channel_id'])}</code>)" for i, r in enumerate(rows, 1)]
            lines.append("\n✍️ Send number (e.g. <code>1</code>), <code>CHANNEL_ID</code>, or <code>all</code>:")
            safe_edit_or_send(chat_id, msg_id, format_modern_msg("DELETE FORCE JOIN", "", lines, use_quote=True), reply_markup=get_admin_cancel_kb(2), is_media=is_media)
            return

        if data == "adm_set_apinum":
            set_state(chat_id, "ADM_SET_APINUM")
            fast_answer_cb(call.id, "📱 Set Number API")
            box = format_modern_msg(
                "SET NUMBER LOOKUP API",
                "<i>Any new API added here immediately replaces the old API!</i>",
                [
                    "✍️ Send: <code>API_URL [Optional_API_Key]</code>",
                    "💡 Example: <code>https://example.com/api?number={number} MyKey</code>",
                    "💡 Works with or without <code>{number}</code> placeholder!",
                ],
                use_quote=True,
            )
            safe_edit_or_send(chat_id, msg_id, box, reply_markup=get_admin_cancel_kb(2), is_media=is_media)
            return

        if data == "adm_del_apinum":
            pop_state(chat_id)
            clear_active_num_api()
            fast_answer_cb(call.id, "✅ Number API Deleted!")
            safe_edit_or_send(
                chat_id,
                msg_id,
                format_modern_msg("NUMBER API DELETED ✅", "", ["🗑 Number Lookup API has been cleared!"], use_quote=True),
                reply_markup=get_admin_back_kb(2),
                is_media=is_media,
            )
            return

    fast_answer_cb(call.id)


# ==================== MEDIA BROADCAST HANDLER (ADMINS) ====================
@bot.message_handler(content_types=["photo", "video", "document", "audio", "animation"])
def handle_media_broadcast(message):
    if message.chat.type in ("channel", "supergroup", "group"):
        return
    if is_admin(message.from_user.id) and get_state(message.chat.id) == "ADM_BROADCAST":
        pop_state(message.chat.id)
        trigger_reaction_4s(message.chat.id, message.message_id, "⚡")
        safe_send_message(message.chat.id, format_modern_msg("BROADCAST STARTED", "", ["📡 Sending media to all users..."], use_quote=True))
        threading.Thread(target=_execute_broadcast, args=(message.chat.id, "", message, True), daemon=True).start()


# ==================== TEXT MESSAGE ROUTER (ADMIN PANEL + USER LOOKUPS) ====================
@bot.message_handler(content_types=["text"])
def handle_text(message):
    try:
        _handle_text_inner(message)
    except Exception as e:
        print(f"[TEXT HANDLER ERROR] {traceback.format_exc()}")
        try:
            safe_send_message(
                message.chat.id,
                format_modern_msg("ERROR ❌", "", [f"⚠️ <code>{html.escape(str(e))}</code>"], use_quote=True),
            )
        except Exception:
            pass


def _handle_text_inner(message):
    if message.chat.type in ("channel", "supergroup", "group"):
        return

    chat_id = message.chat.id
    user = message.from_user
    user_id = user.id
    text = (message.text or "").strip()

    register_or_update_user(user_id, user.username, user.first_name)

    if not check_all_force_joins(user_id):
        send_force_join_prompt(chat_id, animate=True)
        return

    process_referral_reward(user_id)
    state = get_state(chat_id)

    # ==================== ADMIN PANEL FORM INPUTS (OWNER + ADDED ADMINS) ====================
    if state and state.startswith("ADM_"):
        if not is_admin(user_id):
            pop_state(chat_id)
            safe_send_message(chat_id, format_modern_msg("ACCESS DENIED ❌", "", ["❌ Admin permissions required."], use_quote=True))
            return

        if state == "ADM_SET_PREM":
            parts = text.split()
            if len(parts) < 2:
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ Invalid format! Send: <code>USER_ID DAYS</code>", "💡 Example: <code>123456789 30</code> (or <code>0</code> for Lifetime)"], use_quote=True), reply_markup=get_admin_cancel_kb(1))
                return
            tid = resolve_user_id(parts[0])
            days = parse_days_arg(parts[1])
            if not tid or days is None:
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ Invalid User ID/@username or Days!", "💡 Example: <code>123456789 30</code>"], use_quote=True), reply_markup=get_admin_cancel_kb(1))
                return
            pop_state(chat_id)
            set_premium(tid, days)
            dur = "LIFETIME" if days <= 0 else f"{days} Day(s)"
            trigger_reaction_4s(chat_id, message.message_id, "🎉")
            safe_send_message(
                chat_id,
                format_modern_msg("SUCCESS — PREMIUM GRANTED ✅", "", [f"🆔 User: <code>{tid}</code>", f"💎 Validity: <b>{dur}</b>"], use_quote=True),
                reply_markup=get_admin_back_kb(1),
            )
            try:
                safe_send_message(tid, format_modern_msg("VIP PREMIUM ACTIVATED!", "", [f"💎 Validity: <b>{dur}</b>", "⚡ Enjoy unlimited free Number Info lookups!"], use_quote=True))
            except Exception:
                pass
            return

        if state == "ADM_REM_PREM":
            tid = resolve_user_id(text)
            if not tid:
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ Send a valid numeric <code>USER_ID</code> or <code>@username</code>!"], use_quote=True), reply_markup=get_admin_cancel_kb(1))
                return
            pop_state(chat_id)
            had_prem = remove_premium(tid)
            trigger_reaction_4s(chat_id, message.message_id, "🔥")
            note = f"✅ Removed Premium from <code>{tid}</code>." if had_prem else f"ℹ️ User <code>{tid}</code> is now set to Free (was not active Premium)."
            safe_send_message(chat_id, format_modern_msg("SUCCESS — PREMIUM UPDATED ✅", "", [note], use_quote=True), reply_markup=get_admin_back_kb(1))
            return

        if state == "ADM_ADD_CREDIT":
            parts = text.split()
            if len(parts) < 2 or not parts[1].isdigit():
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ Invalid format! Send: <code>USER_ID AMOUNT</code>"], use_quote=True), reply_markup=get_admin_cancel_kb(1))
                return
            tid = resolve_user_id(parts[0])
            if not tid:
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ User not found! Send numeric User ID."], use_quote=True), reply_markup=get_admin_cancel_kb(1))
                return
            pop_state(chat_id)
            amt = int(parts[1])
            new_bal = adjust_coins(tid, amt)
            trigger_reaction_4s(chat_id, message.message_id, "🎉")
            safe_send_message(chat_id, format_modern_msg("SUCCESS — CREDITS ADDED ✅", "", [f"🆔 User: <code>{tid}</code>", f"🪙 Added: <b>+{amt} Coins</b>", f"💰 New Balance: <b>{new_bal} Coins</b>"], use_quote=True), reply_markup=get_admin_back_kb(1))
            try:
                safe_send_message(tid, format_modern_msg("COINS CREDITED!", "", [f"🪙 <b>+{amt} Coins</b> added by Admin!", f"💰 New Balance: <b>{new_bal} Coins</b>"], use_quote=True))
            except Exception:
                pass
            return

        if state == "ADM_DEDUCT_CREDIT":
            parts = text.split()
            if len(parts) < 2 or not parts[1].isdigit():
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ Invalid format! Send: <code>USER_ID AMOUNT</code>"], use_quote=True), reply_markup=get_admin_cancel_kb(1))
                return
            tid = resolve_user_id(parts[0])
            if not tid:
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ User not found! Send numeric User ID."], use_quote=True), reply_markup=get_admin_cancel_kb(1))
                return
            pop_state(chat_id)
            amt = int(parts[1])
            new_bal = adjust_coins(tid, -amt)
            trigger_reaction_4s(chat_id, message.message_id, "🔥")
            safe_send_message(chat_id, format_modern_msg("SUCCESS — CREDITS DEDUCTED ✅", "", [f"🆔 User: <code>{tid}</code>", f"💸 Deducted: <b>-{amt} Coins</b>", f"💰 New Balance: <b>{new_bal} Coins</b>"], use_quote=True), reply_markup=get_admin_back_kb(1))
            return

        if state == "ADM_GEN_REDEEM":
            parts = text.split()
            if len(parts) < 2 or not parts[0].isdigit() or not parts[1].isdigit() or int(parts[0]) <= 0 or int(parts[1]) <= 0:
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ Send two positive numbers: <code>COINS MAX_USERS</code>", "💡 Example: <code>25 10</code>"], use_quote=True), reply_markup=get_admin_cancel_kb(1))
                return
            pop_state(chat_id)
            credits, uses = int(parts[0]), int(parts[1])
            code = create_redeem_code(credits, uses)
            trigger_reaction_4s(chat_id, message.message_id, "🎉")
            kb = InlineKeyboardMarkup()
            kb.row(make_btn("📋 Copy Redeem Code", style="success", copy_text=code))
            kb.row(make_btn("⚙️ Back to Admin Panel", style="primary", callback_data="adm_panel_1"))
            safe_send_message(
                chat_id,
                format_modern_msg(
                    "SUCCESS — REDEEM CODE CREATED ✅",
                    f"<code>{html.escape(code)}</code>",
                    [
                        f"🪙 <b>{sc('Coins')}:</b> {credits} Coins",
                        f"👥 <b>{sc('Max Users')}:</b> {uses} (1 claim per user)",
                    ],
                    use_quote=True,
                ),
                reply_markup=kb,
            )
            return

        if state == "ADM_BROADCAST":
            pop_state(chat_id)
            trigger_reaction_4s(chat_id, message.message_id, "⚡")
            safe_send_message(chat_id, format_modern_msg("BROADCAST STARTED", "", ["📡 Sending announcement to all users..."], use_quote=True))
            threading.Thread(target=_execute_broadcast, args=(chat_id, text, None, True), daemon=True).start()
            return

        if state == "ADM_ADD_ADMIN":
            new_adm = resolve_user_id(text)
            if not new_adm:
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ Send a valid numeric <code>USER_ID</code>!"], use_quote=True), reply_markup=get_admin_cancel_kb(2))
                return
            pop_state(chat_id)
            cfg = load_config(force=True)
            if new_adm not in cfg["admin_ids"]:
                cfg["admin_ids"].append(new_adm)
                save_config(cfg)
                msg = f"👑 User <code>{new_adm}</code> added as Admin! They can now use the Admin Panel."
            else:
                msg = f"ℹ️ User <code>{new_adm}</code> is already an Admin."
            trigger_reaction_4s(chat_id, message.message_id, "👑")
            safe_send_message(chat_id, format_modern_msg("SUCCESS — ADMIN UPDATED ✅", "", [msg], use_quote=True), reply_markup=get_admin_back_kb(2))
            try:
                safe_send_message(new_adm, format_modern_msg("ADMIN ACCESS GRANTED 👑", "", ["✅ You have been added as an Admin!", "💡 Tap /start or /admin to open the Admin Panel."], use_quote=True))
            except Exception:
                pass
            return

        if state == "ADM_REM_ADMIN":
            tid = resolve_user_id(text)
            if not tid:
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ Send a valid numeric <code>USER_ID</code>!"], use_quote=True), reply_markup=get_admin_cancel_kb(2))
                return
            pop_state(chat_id)
            if tid == cfg_owner_id():
                safe_send_message(chat_id, format_modern_msg("FAILED — DENIED ❌", "", ["❌ Cannot remove the primary Owner!"], use_quote=True), reply_markup=get_admin_back_kb(2))
                return
            cfg = load_config(force=True)
            if tid in cfg["admin_ids"]:
                cfg["admin_ids"].remove(tid)
                save_config(cfg)
                safe_send_message(chat_id, format_modern_msg("SUCCESS — ADMIN REMOVED ✅", "", [f"✅ Removed Admin <code>{tid}</code>."], use_quote=True), reply_markup=get_admin_back_kb(2))
            else:
                safe_send_message(chat_id, format_modern_msg("FAILED — NOT FOUND ❌", "", [f"❌ User <code>{tid}</code> is not in the Admin list."], use_quote=True), reply_markup=get_admin_back_kb(2))
            return

        if state == "ADM_SET_FJ":
            parts = text.split(maxsplit=2)
            if len(parts) < 3:
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", ["❌ Invalid format! Send: <code>CHANNEL_ID LINK TITLE</code>"], use_quote=True), reply_markup=get_admin_cancel_kb(2))
                return
            pop_state(chat_id)
            ch_id, link, title = parts[0].strip(), parts[1].strip(), parts[2].strip()
            if not link.startswith("http"):
                link = f"https://t.me/{link.lstrip('@')}"
            add_force_join(ch_id, link, title)
            trigger_reaction_4s(chat_id, message.message_id, "🎉")
            safe_send_message(
                chat_id,
                format_modern_msg("SUCCESS — FORCE JOIN ADDED ✅", "", [f"📌 <b>{html.escape(title)}</b>", f"🆔 <code>{html.escape(ch_id)}</code>", f"🔗 {html.escape(link)}"], use_quote=True),
                reply_markup=get_admin_back_kb(2),
            )
            return

        if state == "ADM_DEL_FJ":
            pop_state(chat_id)
            res = delete_force_join(text.strip())
            if not res:
                safe_send_message(chat_id, format_modern_msg("FAILED — NOT FOUND ❌", "", ["❌ Force Join channel not found!"], use_quote=True), reply_markup=get_admin_back_kb(2))
                return
            trigger_reaction_4s(chat_id, message.message_id, "🔥")
            msg = "✅ Deleted ALL Force Join channels!" if res == "ALL" else f"🗑 Deleted <b>{html.escape(res['title'])}</b> (<code>{html.escape(res['channel_id'])}</code>)."
            safe_send_message(chat_id, format_modern_msg("SUCCESS — FORCE JOIN DELETED ✅", "", [msg], use_quote=True), reply_markup=get_admin_back_kb(2))
            return

        if state == "ADM_SET_APINUM":
            ok, res = _parse_and_save_num_api(text)
            if not ok:
                safe_send_message(chat_id, format_modern_msg("FAILED ❌", "", [f"❌ {html.escape(str(res))}"], use_quote=True), reply_markup=get_admin_cancel_kb(2))
                return
            pop_state(chat_id)
            new_url, key_val = res
            trigger_reaction_4s(chat_id, message.message_id, "🎉")
            safe_send_message(
                chat_id,
                format_modern_msg(
                    "SUCCESS — NUMBER API UPDATED ✅",
                    "",
                    [
                        f"🔗 <code>{html.escape(new_url)}</code>",
                        f"🔑 Key: <code>{html.escape(key_val or 'None')}</code>",
                        "✅ Active immediately — old API will no longer be used!",
                    ],
                    use_quote=True,
                ),
                reply_markup=get_admin_back_kb(2),
            )
            return

    # ==================== USER FORM & NUMBER LOOKUP INPUTS ====================
    if state == "STATE_REDEEM":
        pop_state(chat_id)
        ok, res = redeem_code_for_user(user_id, text)
        if not ok:
            safe_send_message(
                chat_id,
                format_modern_msg("REDEEM FAILED ❌", "", [f"❌ {html.escape(str(res))}"], use_quote=True),
                reply_markup=get_main_menu_keyboard(user_id),
            )
            return
        added_c, new_bal, _ = res
        sent = safe_send_message(
            chat_id,
            format_modern_msg(
                "REDEEM SUCCESSFUL! 🎉",
                "",
                [
                    f"🪙 <b>{sc('Added')}:</b> +{added_c} Coins",
                    f"🧁 <b>{sc('New Balance')}:</b> {new_bal} Coins 💳",
                    f"\n{owner_footer_line()}",
                ],
                use_quote=True,
            ),
            reply_markup=get_main_menu_keyboard(user_id),
        )
        if sent:
            trigger_reaction_4s(chat_id, sent.message_id, "🎉")
        return

    if state == "STATE_NUM":
        num = clean_phone_number(text)
        if not (num.isdigit() and len(num) == 10):
            safe_send_message(
                chat_id,
                format_modern_msg("INVALID NUMBER ❌", "", ["❌ Please enter a valid <b>10-digit</b> mobile number."], use_quote=True),
                reply_markup=get_cancel_keyboard(),
            )
            return
        pop_state(chat_id)
        fetch_and_send(message, num, module_cb="menu_num")
        return

    # Direct 10-digit number shortcut in chat
    direct_num = clean_phone_number(text)
    if direct_num.isdigit() and len(direct_num) == 10:
        fetch_and_send(message, direct_num, module_cb="menu_num")
        return

    # Default menu prompt
    trigger_reaction_4s(chat_id, message.message_id, "⚡")
    safe_send_message(
        chat_id,
        format_modern_msg(
            "SELECT A MODULE",
            f"<i>Choose an option below from {html.escape(cfg_bot_name())}.</i>",
            [owner_footer_line()],
        ),
        reply_markup=get_main_menu_keyboard(user_id),
    )


# ==================== FLASK APP (RENDER / VERCEL / VPS / BOT HOSTING) ====================
app = Flask(__name__)


@app.route("/", methods=["GET"])
def home():
    return f"⚡ {cfg_bot_name()} IS ONLINE!", 200


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "online", "bot": cfg_bot_name(), "mode": "vercel_webhook" if IS_VERCEL else "polling"}), 200


@app.route("/webhook", methods=["POST"])
def telegram_webhook():
    if request.headers.get("content-type") == "application/json":
        json_string = request.get_data().decode("utf-8")
        update = Update.de_json(json_string)
        bot.process_new_updates([update])
        return "OK", 200
    return "Unsupported Media Type", 415


@app.route("/setwebhook", methods=["GET"])
def setup_webhook():
    host = request.args.get("url") or f"https://{request.host}/webhook"
    ok = bot.set_webhook(url=host)
    return jsonify({"webhook_set": ok, "url": host}), 200


def run_flask_server():
    port = int(os.environ.get("PORT", "8080"))
    try:
        app.run(host="0.0.0.0", port=port, use_reloader=False)
    except OSError:
        pass


if __name__ == "__main__":
    print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")
    print(f"⚡ {cfg_bot_name().upper()} RUNNING • Powered by {cfg_powered_by()}")
    print(f"👑 Owner: {cfg_owner_username()} ({cfg_owner_id()})")
    print("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

    threading.Thread(target=run_flask_server, daemon=True).start()

    try:
        bot.remove_webhook()
        time.sleep(0.5)
    except Exception as e:
        print(f"⚠️ Webhook remove warning (ignored): {e}")

    while True:
        try:
            bot.infinity_polling(
                timeout=20,
                long_polling_timeout=10,
                skip_pending=True,
                allowed_updates=["message", "callback_query", "chat_join_request"],
            )
        except Exception as e:
            print(f"⚠️ Polling error: {e}")
            time.sleep(3)
