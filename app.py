#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SantaDraw - Secret Santa Organizer (Flask + SQLite, no build step)

Luồng nghiệp vụ (mirror từ mô hình party/participants/exclusions/draw/email):
  1. Tạo party  ->  organizer tự tham gia, nhập danh sách người chơi
  2. Cấu hình   ->  tên party, ngân sách, ngày, bật/tắt vào bằng link, loại trừ cặp
  3. Chia tên   ->  derangement có ràng buộc (không tự bốc mình, không bốc người bị loại trừ)
  4. Gửi mail   ->  SMTP Gmail, tiêu đề + nội dung template sửa được trong UI
  5. Người chơi ->  link riêng xem người mình tặng, sửa wishlist, tick quà đã mua
"""
from __future__ import annotations

import csv
import io
import os
import random
import re
import secrets
import smtplib
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template,
                   request, send_from_directory, session, url_for)
from jinja2 import Template
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("SANTA_DB", os.path.join(BASE_DIR, "santa.db"))
UPLOAD_DIR = os.environ.get("SANTA_UPLOADS", os.path.join(BASE_DIR, "uploads"))
APP_TITLE = "SantaDraw"
ALLOWED_IMG_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}

sys.setrecursionlimit(20000)

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = os.environ.get("SANTA_SECRET", "sanTadraw-local-dev-secret")
app.config["JSON_AS_ASCII"] = False
app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024  # 6 MB


# ---------------------------------------------------------------- database ---

SCHEMA = """
CREATE TABLE IF NOT EXISTS parties (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    token           TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    budget          TEXT NOT NULL DEFAULT 'Dưới 200k',
    currency        TEXT NOT NULL DEFAULT 'VNĐ',
    event_date      TEXT NOT NULL DEFAULT '',
    note            TEXT NOT NULL DEFAULT '',
    join_open       INTEGER NOT NULL DEFAULT 0,
    drawn           INTEGER NOT NULL DEFAULT 0,
    drawn_at        TEXT,
    game_started    INTEGER NOT NULL DEFAULT 0,
    started_at      TEXT,
    sheet_url       TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS participants (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id        INTEGER NOT NULL REFERENCES parties(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    email           TEXT NOT NULL DEFAULT '',
    gender          TEXT NOT NULL DEFAULT '',
    surprise_mode   INTEGER NOT NULL DEFAULT 0,
    fav_color       TEXT NOT NULL DEFAULT '',
    token           TEXT NOT NULL UNIQUE,
    wishlist_slug   TEXT NOT NULL UNIQUE,
    is_organizer    INTEGER NOT NULL DEFAULT 0,
    receiver_id     INTEGER REFERENCES participants(id) ON DELETE SET NULL,
    gift_code       TEXT NOT NULL DEFAULT '',
    gift_ready      INTEGER NOT NULL DEFAULT 0,
    wishlist_note   TEXT NOT NULL DEFAULT '',
    last_mail_type  TEXT NOT NULL DEFAULT '',
    last_mail_status TEXT NOT NULL DEFAULT '',
    last_mail_at    TEXT NOT NULL DEFAULT '',
    last_mail_error TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mail_jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id        INTEGER NOT NULL REFERENCES parties(id) ON DELETE CASCADE,
    job_type        TEXT NOT NULL,
    total           INTEGER NOT NULL DEFAULT 0,
    sent            INTEGER NOT NULL DEFAULT 0,
    failed          INTEGER NOT NULL DEFAULT 0,
    current_name    TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'running',
    error_summary   TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exclusions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id        INTEGER NOT NULL REFERENCES parties(id) ON DELETE CASCADE,
    a_id            INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    b_id            INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS wishlist_items (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id  INTEGER NOT NULL REFERENCES participants(id) ON DELETE CASCADE,
    title           TEXT NOT NULL,
    url             TEXT NOT NULL DEFAULT '',
    note            TEXT NOT NULL DEFAULT '',
    image_path      TEXT NOT NULL DEFAULT '',
    claimed_by      INTEGER REFERENCES participants(id) ON DELETE SET NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key             TEXT PRIMARY KEY,
    value           TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_participants_party ON participants(party_id);
CREATE INDEX IF NOT EXISTS idx_wishlist_owner ON wishlist_items(participant_id);
CREATE INDEX IF NOT EXISTS idx_exclusions_party ON exclusions(party_id);
"""

DEFAULT_SETTINGS = {
    "smtp_host": "smtp.gmail.com",
    "smtp_port": "587",
    "smtp_encryption": "starttls",       # starttls | ssl | none
    "smtp_user": "",
    "smtp_password": "",
    "smtp_from_name": "SantaDraw",
    "smtp_from_email": "",
    "email_subject": "🎁 {{ party_name }} — Bạn chuẩn bị quà cho {{ receiver_name }}!",
    "email_body": """<!doctype html>
<html lang="vi"><body style="margin:0;padding:0;background:#FBF3E4;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#143326;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#FBF3E4;padding:24px 12px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:540px;background:#FFFBF2;border:2px solid #E5D6BC;border-radius:22px;overflow:hidden;">
        <tr><td style="background:#0D4A34;border-bottom:3px solid #E8AD42;padding:24px 26px;text-align:center;">
          <img src="{{ avatar_url }}" width="68" height="68" alt="SantaDraw" style="width:68px;height:68px;border-radius:50%;border:2.5px solid #E8AD42;display:block;margin:0 auto 10px auto;">
          <div style="font-size:12px;letter-spacing:2px;text-transform:uppercase;color:#F7CE68;font-weight:700;">🎄 {{ party_name }}</div>
          <h1 style="margin:8px 0 0 0;font-size:24px;line-height:1.3;color:#FFFBF2;font-family:Georgia,'Times New Roman',serif;">Chào {{ giver_name }} 🎅</h1>
        </td></tr>
        <tr><td style="padding:24px 26px 8px 26px;color:#143326;font-size:15px;line-height:1.65;">
          <p style="margin:0 0 14px 0;color:#4D6B5D;">Tên đã được bốc thăm kín! Năm nay bạn sẽ chuẩn bị quà cho:</p>
          <div style="background:#0D4A34;border:2px solid #E8AD42;border-radius:16px;padding:20px;margin:0 0 20px 0;text-align:center;">
            <div style="font-size:11px;letter-spacing:2px;text-transform:uppercase;color:#F7CE68;font-weight:700;">🎭 MÃ SỐ BÍ ẨN CỦA QUÀ BẠN CHUẨN BỊ</div>
            <div style="font-size:28px;font-weight:800;color:#FFFBF2;margin:8px 0 10px 0;font-family:Georgia,'Times New Roman',serif;">{{ receiver_name }}</div>
            <div style="color:#FBF3E4;font-size:13px;opacity:0.9;">🎁 {{ budget_line }}</div>
            <div style="margin-top:3px;color:#FBF3E4;font-size:13px;opacity:0.9;">📅 {{ event_date_line }}</div>
          </div>
          <p style="margin:0 0 14px 0;text-align:center;color:#4D6B5D;">Mở trang cá nhân để xem <b>wishlist (tối đa 3 món)</b> của <strong style="color:#0D4A34;">{{ receiver_name }}</strong>, chọn 1 món để chuẩn bị, gói quà và <b>ghi đúng số {{ gift_code }} lên hộp quà</b> nhé!</p>
          <p style="margin:0 0 18px 0;text-align:center;">
            <a href="{{ personal_url }}" style="display:inline-block;background:#C81E2B;color:#FFFBF2;text-decoration:none;font-weight:700;font-size:15px;padding:13px 26px;border-radius:12px;">🎁 Xem wishlist & xác nhận gói quà</a>
          </p>
        </td></tr>
        <tr><td style="padding:16px 26px 22px 26px;background:#F4E6CE;color:#527062;font-size:12.5px;line-height:1.6;text-align:center;border-top:1px solid #E5D6BC;">
          <p style="margin:0;">🔒 Giữ bí mật số <strong>{{ gift_code }}</strong> — chỉ ghi số lên hộp quà, KHÔNG ghi tên! Host: {{ organizer_name }}.</p>
          <p style="margin:6px 0 0 0;opacity:0.8;">Gửi từ {{ app_title }} · {{ year }}</p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>""",
    "passcode_hash": "",
}


def db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(parties)").fetchall()}
    if "sheet_url" not in cols:
        conn.execute("ALTER TABLE parties ADD COLUMN sheet_url TEXT NOT NULL DEFAULT ''")
    if "game_started" not in cols:
        conn.execute("ALTER TABLE parties ADD COLUMN game_started INTEGER NOT NULL DEFAULT 0")
    if "started_at" not in cols:
        conn.execute("ALTER TABLE parties ADD COLUMN started_at TEXT")
    pcols = {r[1] for r in conn.execute("PRAGMA table_info(participants)").fetchall()}
    if "gender" not in pcols:
        conn.execute("ALTER TABLE participants ADD COLUMN gender TEXT NOT NULL DEFAULT ''")
    if "gift_code" not in pcols:
        conn.execute("ALTER TABLE participants ADD COLUMN gift_code TEXT NOT NULL DEFAULT ''")
    if "gift_ready" not in pcols:
        conn.execute("ALTER TABLE participants ADD COLUMN gift_ready INTEGER NOT NULL DEFAULT 0")
    if "surprise_mode" not in pcols:
        conn.execute("ALTER TABLE participants ADD COLUMN surprise_mode INTEGER NOT NULL DEFAULT 0")
    if "fav_color" not in pcols:
        conn.execute("ALTER TABLE participants ADD COLUMN fav_color TEXT NOT NULL DEFAULT ''")
    for col in ("last_mail_type", "last_mail_status", "last_mail_at", "last_mail_error"):
        if col not in pcols:
            conn.execute(f"ALTER TABLE participants ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    wcols = {r[1] for r in conn.execute("PRAGMA table_info(wishlist_items)").fetchall()}
    if "image_path" not in wcols:
        conn.execute("ALTER TABLE wishlist_items ADD COLUMN image_path TEXT NOT NULL DEFAULT ''")
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    for key, value in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value))
    row = conn.execute("SELECT value FROM settings WHERE key='passcode_hash'").fetchone()
    if not row or not row[0]:
        seed = os.environ.get("SANTA_PASSCODE", "santa2025")
        conn.execute("UPDATE settings SET value=? WHERE key='passcode_hash'",
                     (generate_password_hash(seed),))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------- helpers ---

def get_setting(key: str, default: str = "") -> str:
    row = db().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    db().execute("INSERT INTO settings(key, value) VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def new_token() -> str:
    return secrets.token_urlsafe(18)


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def clean_email(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    # chấp nhận cả "Tên <mail@x>" nhưng lưu mail gọn
    m = re.search(r"[^@\s<>]+@[^@\s<>]+\.[A-Za-z]{2,}", value)
    return m.group(0) if m else value


def is_email(value: str) -> bool:
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", value or ""))


def party_by_token(token: str):
    return db().execute("SELECT * FROM parties WHERE token=?", (token,)).fetchone()


def party_or_404(token: str):
    party = party_by_token(token)
    if party is None:
        abort(404)
    return party


def participants_of(party_id: int):
    return db().execute(
        "SELECT p.*, (SELECT COUNT(*) FROM wishlist_items w WHERE w.participant_id = p.id) AS wish_count "
        "FROM participants p WHERE p.party_id=? ORDER BY p.is_organizer DESC, p.id ASC",
        (party_id,)).fetchall()


def participant_by_token(token: str):
    return db().execute("SELECT * FROM participants WHERE token=?", (token,)).fetchone()


def participant_or_404(token: str):
    p = participant_by_token(token)
    if p is None:
        abort(404)
    return p


def exclusions_of(party_id: int):
    return db().execute(
        "SELECT e.*, a.name AS a_name, b.name AS b_name "
        "FROM exclusions e "
        "JOIN participants a ON a.id = e.a_id "
        "JOIN participants b ON b.id = e.b_id "
        "WHERE e.party_id=? ORDER BY e.id", (party_id,)).fetchall()


def assignments_of(party_id: int):
    rows = db().execute(
        "SELECT g.id AS giver_id, g.name AS giver, g.email AS giver_email, "
        "       r.id AS receiver_id, r.name AS receiver "
        "FROM participants g JOIN participants r ON r.id = g.receiver_id "
        "WHERE g.party_id=? ORDER BY g.name COLLATE NOCASE", (party_id,)).fetchall()
    return rows


def first_participant(party_id: int):
    return db().execute(
        "SELECT * FROM participants WHERE party_id=? ORDER BY is_organizer DESC, id ASC LIMIT 1",
        (party_id,)).fetchone()


def mystery_codes_of(party_id: int):
    """Chỉ trả về Số bí ẩn -> Người nhận + trạng thái gói quà (KHÔNG trả tên người tặng)."""
    return db().execute(
        "SELECT g.gift_code AS gift_code, g.gift_ready AS gift_ready, r.name AS receiver_name, r.email AS receiver_email "
        "FROM participants g JOIN participants r ON r.id = g.receiver_id "
        "WHERE g.party_id=? AND g.gift_code != '' "
        "ORDER BY CAST(g.gift_code AS INTEGER), g.gift_code",
        (party_id,)).fetchall()


def has_wishlist(p) -> bool:
    return bool(p["wish_count"] > 0 or p["surprise_mode"] or (p["wishlist_note"] or "").strip())


def party_stats(party) -> dict:
    pid = party["id"]
    people = participants_of(pid)
    missing = [p["name"] for p in people if not is_email(p["email"])]
    no_wish = [p["name"] for p in people if not has_wishlist(p)]
    with_email = len(people) - len(missing)
    done = sum(1 for p in people if p["receiver_id"])
    coded = sum(1 for p in people if (p["gift_code"] or "").strip())
    ready = sum(1 for p in people if p["gift_ready"])
    excl = db().execute("SELECT COUNT(*) c FROM exclusions WHERE party_id=?", (pid,)).fetchone()["c"]
    return {"total": len(people), "with_email": with_email, "assigned": done,
            "coded": coded, "uncoded": len(people) - coded, "ready": ready,
            "exclusions": excl, "no_email": len(missing), "missing_names": missing,
            "with_wishlist": len(people) - len(no_wish), "no_wishlist": len(no_wish),
            "no_wishlist_names": no_wish}


# ------------------------------------------------------------ draw engine ---

class DrawError(Exception):
    pass


def _search(givers, options, used, out, rng):
    if not givers:
        return True
    pick_giver = None
    pick_cands = None
    for g in givers:
        cands = [r for r in options[g] if r not in used]
        if not cands:
            return False
        if pick_cands is None or len(cands) < len(pick_cands):
            pick_giver, pick_cands = g, cands
            if len(cands) == 1:
                break
    rest = [x for x in givers if x != pick_giver]
    rng.shuffle(pick_cands)
    for receiver in pick_cands:
        used.add(receiver)
        out[pick_giver] = receiver
        if _search(rest, options, used, out, rng):
            return True
        used.discard(receiver)
        out.pop(pick_giver, None)
    return False


def build_assignment(ids, forbidden_pairs, rng=None):
    """Derangement có ràng buộc: mỗi người tặng đúng 1 người, không tự bốc mình,
    không bốc người nằm trong cặp loại trừ (đối xứng hai chiều)."""
    rng = rng or random.SystemRandom()
    ids = list(ids)
    n = len(ids)
    if n < 3:
        raise DrawError("Cần ít nhất 3 người mới chia tên được.")
    forbidden = set()
    for a, b in forbidden_pairs:
        forbidden.add((a, b))
        forbidden.add((b, a))
    options = {}
    for giver in ids:
        allowed = [r for r in ids if r != giver and (giver, r) not in forbidden]
        if not allowed:
            raise DrawError("Có người bị loại trừ với tất cả những người còn lại — nới bớt loại trừ đi.")
        options[giver] = allowed
    result = {}
    if _search(list(ids), options, set(), result, rng) and len(result) == n:
        return result
    raise DrawError("Không tìm được cách chia tên thỏa mọi ràng buộc. Bớt vài cặp loại trừ rồi thử lại.")


def run_draw(party) -> dict:
    rows = participants_of(party["id"])
    missing = [r["name"] for r in rows if not is_email(r["email"])]
    if missing:
        preview = ", ".join(missing[:5]) + ("…" if len(missing) > 5 else "")
        raise DrawError(f"Chưa đủ email để chia tên — còn thiếu {len(missing)} người: {preview}.")
    ids = [r["id"] for r in rows]
    pairs = [(e["a_id"], e["b_id"]) for e in exclusions_of(party["id"])]
    rng = random.SystemRandom()
    assignment = build_assignment(ids, pairs, rng)
    pool = [f"{n:02d}" for n in range(10, 100)] if len(ids) <= 90 else [str(n) for n in range(100, 100 + len(ids) * 2)]
    codes = rng.sample(pool, len(ids))
    conn = db()
    conn.execute("UPDATE participants SET receiver_id=NULL, gift_code='', gift_ready=0 WHERE party_id=?", (party["id"],))
    for (giver, receiver), code in zip(assignment.items(), codes):
        conn.execute("UPDATE participants SET receiver_id=?, gift_code=? WHERE id=?", (receiver, code, giver))
    conn.execute("UPDATE parties SET drawn=1, drawn_at=?, game_started=0, started_at=NULL WHERE id=?",
                 (now_iso(), party["id"]))
    conn.commit()
    return assignment


# ---------------------------------------------------------------- emailing ---

PLACEHOLDER_DOC = [
    ("{{ giver_name }}", "Tên người nhận mail (người đi tặng quà)"),
    ("{{ receiver_name }}", "Người bí ẩn kèm mã số (vd: Người bí ẩn #47 (Nữ))"),
    ("{{ gift_code }}", "Số bí ẩn ghi lên hộp quà (vd: #47)"),
    ("{{ party_name }}", "Tên party"),
    ("{{ organizer_name }}", "Tên người tổ chức"),
    ("{{ budget_line }}", "Câu ngân sách bắt buộc, vd: Ngân sách bắt buộc: Dưới 200k VNĐ"),
    ("{{ party_note }}", "Nội quy / ghi chú bữa tiệc của Host"),
    ("{{ event_date_line }}", "Câu ngày tổ chức"),
    ("{{ wishlist_url }}", "Link wishlist của người được tặng"),
    ("{{ personal_url }}", "Link trang cá nhân của người nhận mail"),
    ("{{ party_url }}", "Link trang quản lý party"),
    ("{{ year }}", "Năm hiện tại"),
    ("{{ app_title }}", "Tên ứng dụng"),
]


def email_context(party, giver, receiver, base_url: str) -> dict:
    conn = db()
    org = conn.execute(
        "SELECT name FROM participants WHERE party_id=? AND is_organizer=1 LIMIT 1",
        (party["id"],)).fetchone()
    budget = (party["budget"] or "").strip() or "Dưới 200k"
    budget_line = f"Ngân sách bắt buộc: {budget} {party['currency']}".strip()
    date_raw = (party["event_date"] or "").strip()
    if date_raw:
        try:
            d = datetime.strptime(date_raw, "%Y-%m-%d")
            event_date_line = f"Ngày trao quà: {d.strftime('%d/%m/%Y')}"
        except ValueError:
            event_date_line = f"Ngày trao quà: {date_raw}"
    else:
        event_date_line = "Ngày trao quà: chưa chốt"
    code_str = f"#{giver['gift_code']}" if (giver and giver["gift_code"]) else "#47"
    if receiver:
        gender_part = f" ({receiver['gender']})" if receiver["gender"] else ""
        rec_display = f"Người bí ẩn {code_str}{gender_part}"
        wish_link = f"{base_url}/p/{giver['token']}#receiver-wishlist"
    else:
        rec_display = f"Người bí ẩn {code_str}"
        wish_link = base_url

    return {
        "app_title": APP_TITLE,
        "party_name": party["name"],
        "organizer_name": org["name"] if org else "—",
        "giver_name": giver["name"],
        "receiver_name": rec_display,
        "gift_code": code_str,
        "budget_line": budget_line,
        "party_note": (party["note"] or "").strip(),
        "event_date_line": event_date_line,
        "wishlist_url": wish_link,
        "personal_url": f"{base_url}/p/{giver['token']}",
        "party_url": f"{base_url}/party/{party['token']}",
        "avatar_url": f"{base_url}/static/assets/santa-avatar.jpg",
        "year": datetime.now().year,
    }


def render_template_string_safe(text: str, ctx: dict) -> str:
    try:
        return Template(text).render(**ctx)
    except Exception as exc:  # template người dùng gõ sai -> báo lỗi rõ ràng
        raise DrawError(f"Template lỗi cú pháp: {exc}") from exc


def invalidate_draw(party_id: int) -> None:
    db().execute("UPDATE participants SET receiver_id=NULL, gift_code='', gift_ready=0 WHERE party_id=?", (party_id,))
    db().execute("UPDATE parties SET drawn=0, drawn_at=NULL, game_started=0, started_at=NULL WHERE id=?", (party_id,))


def clean_url(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if re.match(r"^https?://", value, re.IGNORECASE):
        return value
    return ""


def save_wishlist_image(file_storage) -> str:
    if not file_storage or not file_storage.filename:
        return ""
    ext = os.path.splitext(file_storage.filename)[1].lower()
    if ext not in ALLOWED_IMG_EXTS:
        raise DrawError("Chỉ hỗ trợ ảnh JPG, PNG, WEBP hoặc GIF.")
    head = file_storage.stream.read(16)
    file_storage.stream.seek(0)
    valid_magic = (
        head.startswith(b"\xff\xd8\xff")
        or head.startswith(b"\x89PNG\r\n\x1a\n")
        or head.startswith(b"GIF87a")
        or head.startswith(b"GIF89a")
        or (head.startswith(b"RIFF") and head[8:12] == b"WEBP")
    )
    if not valid_magic:
        raise DrawError("File tải lên không phải ảnh hợp lệ.")
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    fname = f"{secrets.token_urlsafe(12)}{ext}"
    file_storage.save(os.path.join(UPLOAD_DIR, fname))
    return fname


def sheet_csv_url(url: str) -> str:
    url = (url or "").strip()
    m = re.search(r"docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]+)", url)
    if not m:
        raise DrawError("Link không phải Google Sheets hợp lệ.")
    sheet_id = m.group(1)
    gid_m = re.search(r"[#&?]gid=(\d+)", url)
    export_url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv"
    if gid_m:
        export_url += f"&gid={gid_m.group(1)}"
    return export_url


def parse_sheet_csv(csv_text: str) -> list[tuple[str, str, str]]:
    """Trả về list (name, email, note) từ CSV xuất từ Google Sheets."""
    rows = list(csv.reader(io.StringIO(csv_text.lstrip("\ufeff"))))
    name_idx = email_idx = note_idx = None
    start_row = 0

    for idx, row in enumerate(rows):
        norm = [c.strip().lower() for c in row]
        n_i = next((i for i, c in enumerate(norm) if len(c) <= 35 and ("tên" in c or c in ("name", "full name", "họ tên", "họ và tên"))), None)
        e_i = next((i for i, c in enumerate(norm) if i != n_i and len(c) <= 35 and ("email" in c or "gmail" in c or "mail" in c)), None)
        if n_i is not None and e_i is not None:
            name_idx, email_idx = n_i, e_i
            note_idx = next((i for i, c in enumerate(norm) if i not in (n_i, e_i) and len(c) <= 35 and ("ghi chú" in c or "note" in c or "wishlist" in c)), None)
            start_row = idx + 1
            break

    if name_idx is None:
        # fallback: cột 0 = tên, cột 1 = email, cột 2 = ghi chú
        name_idx, email_idx, note_idx, start_row = 0, 1, 2, 0

    people = []
    seen = set()
    for row in rows[start_row:]:
        if name_idx >= len(row):
            continue
        nm = row[name_idx].strip()
        if not nm or nm.isdigit():
            continue
        key = nm.lower()
        if key in seen:
            continue
        seen.add(key)
        em = clean_email(row[email_idx]) if (email_idx is not None and email_idx < len(row)) else ""
        note = row[note_idx].strip() if (note_idx is not None and note_idx < len(row)) else ""
        people.append((nm, em, note))
    return people


def sync_party_from_sheet(party, raw_url: str) -> tuple[int, int, int]:
    export_url = sheet_csv_url(raw_url)
    req = urllib.request.Request(export_url, headers={"User-Agent": "SantaDraw/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            csv_text = resp.read().decode("utf-8", errors="replace")
    except Exception as exc:
        raise DrawError(f"Không tải được Google Sheet (kiểm tra quyền 'Bất kỳ ai có liên kết đều xem được'): {exc}") from exc

    if "<html" in csv_text[:400].lower():
        raise DrawError("Google Sheet chưa bật chia sẻ công khai ('Bất kỳ ai có liên kết đều xem được').")

    people = parse_sheet_csv(csv_text)
    if not people:
        raise DrawError("Không đọc được người chơi nào từ Google Sheet.")

    conn = db()
    existing = {
        r["name"].strip().lower(): r
        for r in participants_of(party["id"])
    }
    added = updated = 0
    for nm, em, note in people:
        key = nm.lower()
        if key in existing:
            cur = existing[key]
            new_em = em or cur["email"]
            new_note = note if note else cur["wishlist_note"]
            if new_em != cur["email"] or new_note != cur["wishlist_note"]:
                conn.execute(
                    "UPDATE participants SET email=?, wishlist_note=? WHERE id=?",
                    (new_em, new_note, cur["id"]))
                updated += 1
        else:
            conn.execute(
                "INSERT INTO participants(party_id, name, email, token, wishlist_slug, is_organizer, wishlist_note, created_at) "
                "VALUES (?,?,?,?,?,0,?,?)",
                (party["id"], nm, em, new_token(), new_token(), note, now_iso()))
            added += 1

    conn.execute("UPDATE parties SET sheet_url=? WHERE id=?", (raw_url.strip(), party["id"]))
    if added and party["drawn"]:
        invalidate_draw(party["id"])
    conn.commit()
    return added, updated, len(people)


def smtp_ready() -> tuple[bool, str]:
    host = get_setting("smtp_host").strip()
    user = get_setting("smtp_user").strip()
    password = get_setting("smtp_password")
    if not host:
        return False, "Chưa cấu hình SMTP host."
    if not user:
        return False, "Chưa cấu hình tài khoản Gmail gửi."
    if not password:
        return False, "Chưa có App Password. Vào Cài đặt để nhập."
    return True, ""


def _open_smtp():
    host = get_setting("smtp_host").strip()
    try:
        port = int(get_setting("smtp_port").strip() or 587)
    except ValueError as exc:
        raise DrawError("SMTP port không hợp lệ.") from exc
    mode = get_setting("smtp_encryption").strip().lower()
    user = get_setting("smtp_user").strip()
    password = get_setting("smtp_password")
    if mode == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=25)
    else:
        server = smtplib.SMTP(host, port, timeout=25)
        if mode == "starttls":
            server.starttls()
    server.login(user, password)
    return server


def _build_email_msg(to_email: str, subject: str, html_body: str) -> EmailMessage:
    user = get_setting("smtp_user").strip()
    from_email = (get_setting("smtp_from_email").strip() or user)
    from_name = get_setting("smtp_from_name").strip() or APP_TITLE
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((from_name, from_email))
    msg["To"] = to_email
    msg.set_content(re.sub(r"<[^>]+>", " ", html_body)[:4000])
    msg.add_alternative(html_body, subtype="html")
    return msg


def send_mail(to_email: str, subject: str, html_body: str) -> tuple[bool, str]:
    ok, reason = smtp_ready()
    if not ok:
        return False, reason
    try:
        msg = _build_email_msg(to_email, subject, html_body)
        with _open_smtp() as server:
            server.send_message(msg)
        return True, ""
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


MAIL_DELAY_SEC = float(os.environ.get("SANTA_MAIL_DELAY", "1.5"))


def _run_mail_job(job_id: int, party_id: int, job_type: str, items: list[dict]) -> None:
    """Gửi mail tuần tự từng người (xong người này delay rồi mới tới người tiếp theo)."""
    with app.app_context():
        conn = db()
        sent = failed = 0
        errors = []
        server = None
        try:
            for idx, item in enumerate(items):
                pid = item["pid"]
                name = item["name"]
                to_email = item["email"]
                subject = item["subject"]
                html_body = item["html"]

                conn.execute(
                    "UPDATE mail_jobs SET current_name=?, updated_at=? WHERE id=?",
                    (f"{name} ({idx + 1}/{len(items)})", now_iso(), job_id))
                conn.commit()

                ok = False
                err = ""
                for attempt in range(2):
                    try:
                        if server is None:
                            server = _open_smtp()
                        msg = _build_email_msg(to_email, subject, html_body)
                        server.send_message(msg)
                        ok = True
                        break
                    except Exception as exc:
                        err = f"{type(exc).__name__}: {exc}"
                        try:
                            if server is not None:
                                server.quit()
                        except Exception:
                            pass
                        server = None
                        if attempt == 0:
                            time.sleep(2.0)

                if ok:
                    sent += 1
                    conn.execute(
                        "UPDATE participants SET last_mail_type=?, last_mail_status='sent', last_mail_at=?, last_mail_error='' WHERE id=?",
                        (job_type, now_iso(), pid))
                else:
                    failed += 1
                    errors.append(f"{name}: {err}")
                    conn.execute(
                        "UPDATE participants SET last_mail_type=?, last_mail_status='failed', last_mail_at=?, last_mail_error=? WHERE id=?",
                        (job_type, now_iso(), err[:240], pid))

                conn.execute(
                    "UPDATE mail_jobs SET sent=?, failed=?, error_summary=?, updated_at=? WHERE id=?",
                    (sent, failed, " | ".join(errors[:3]), now_iso(), job_id))
                conn.commit()

                if idx + 1 < len(items) and MAIL_DELAY_SEC > 0:
                    time.sleep(MAIL_DELAY_SEC)
        finally:
            if server is not None:
                try:
                    server.quit()
                except Exception:
                    pass
            conn.execute(
                "UPDATE mail_jobs SET status='done', current_name='', updated_at=? WHERE id=?",
                (now_iso(), job_id))
            conn.commit()


def enqueue_mail_job(party_id: int, job_type: str, items: list[dict]) -> int:
    conn = db()
    for it in items:
        conn.execute(
            "UPDATE participants SET last_mail_type=?, last_mail_status='pending', last_mail_error='' WHERE id=?",
            (job_type, it["pid"]))
    cur = conn.execute(
        "INSERT INTO mail_jobs(party_id, job_type, total, sent, failed, current_name, status, created_at, updated_at) "
        "VALUES (?,?,?,0,0,'','running',?,?)",
        (party_id, job_type, len(items), now_iso(), now_iso()))
    job_id = cur.lastrowid
    conn.commit()
    if app.testing or os.environ.get("SANTA_SYNC_MAIL") == "1":
        _run_mail_job(job_id, party_id, job_type, items)
    else:
        t = threading.Thread(target=_run_mail_job, args=(job_id, party_id, job_type, items), daemon=True)
        t.start()
    return job_id


def latest_mail_job(party_id: int):
    return db().execute(
        "SELECT * FROM mail_jobs WHERE party_id=? ORDER BY id DESC LIMIT 1",
        (party_id,)).fetchone()


def build_wishlist_mail(party, p, org_name: str, root_url: str) -> tuple[str, str]:
    note_txt = (party["note"] or "").strip()
    note_block = (
        f'<div style="background:#FEF6E0;border:1.5px solid #E4A83C;border-radius:12px;padding:14px 16px;margin:0 0 16px 0;color:#0D4A34;font-size:13.8px;line-height:1.6;">'
        f'<strong>📜 Nội quy & Lưu ý bữa tiệc:</strong><br>{note_txt}</div>'
    ) if note_txt else ""
    personal_url = f"{root_url}/p/{p['token']}"
    subject = f"📝 {party['name']} — Mời bạn điền wishlist Secret Santa nhé!"
    html_body = f"""<!doctype html>
<html lang="vi"><body style="margin:0;padding:0;background:#FBF3E4;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#143326;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#FBF3E4;padding:24px 12px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:520px;background:#FFFBF2;border:2px solid #E5D6BC;border-radius:20px;overflow:hidden;">
        <tr><td style="background:#0D4A34;border-bottom:3px solid #E8AD42;padding:22px 24px;text-align:center;">
          <img src="{root_url}/static/assets/santa-avatar.jpg" width="64" height="64" alt="SantaDraw" style="width:64px;height:64px;border-radius:50%;border:2.5px solid #E8AD42;display:block;margin:0 auto 10px auto;">
          <div style="font-size:12px;letter-spacing:2px;text-transform:uppercase;color:#F7CE68;font-weight:700;">🎄 {party['name']}</div>
          <h1 style="margin:8px 0 0 0;font-size:22px;color:#FFFBF2;font-family:Georgia,serif;">Chào {p['name']} 🎅</h1>
        </td></tr>
        <tr><td style="padding:22px 24px;font-size:15px;line-height:1.65;color:#4D6B5D;">
          <p style="margin:0 0 14px 0;">Host <strong style="color:#0D4A34;">{org_name}</strong> chuẩn bị bấm bốc thăm Secret Santa rồi! Bạn vào link riêng bên dưới để chọn <b>Giới tính</b> và thêm <b>tối đa 3 món wishlist</b> (hoặc chọn chế độ <b>Random — Món gì cũng được</b>) nhé:</p>
          {note_block}
          <p style="margin:0 0 18px 0;text-align:center;">
            <a href="{personal_url}" style="display:inline-block;background:#C81E2B;color:#FFFBF2;text-decoration:none;font-weight:700;font-size:15px;padding:13px 26px;border-radius:12px;">📝 Điền wishlist của bạn</a>
          </p>
          <p style="margin:0;font-size:12.5px;color:#527062;text-align:center;">🔒 Đây là link cá nhân của riêng bạn — giữ kín để xem kết quả sau khi bốc thăm nhé.</p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>"""
    return subject, html_body


def build_start_mail(party, rec, code: str, root_url: str) -> tuple[str, str]:
    personal_url = f"{root_url}/p/{rec['token']}"
    subject = f"🎉 {party['name']} — Trò chơi bắt đầu! Số bí ẩn quà của bạn là #{code}"
    html_body = f"""<!doctype html>
<html lang="vi"><body style="margin:0;padding:0;background:#FBF3E4;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#143326;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#FBF3E4;padding:24px 12px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:520px;background:#FFFBF2;border:2px solid #E5D6BC;border-radius:22px;overflow:hidden;">
        <tr><td style="background:#0D4A34;border-bottom:3px solid #E8AD42;padding:24px 24px;text-align:center;">
          <img src="{root_url}/static/assets/santa-avatar.jpg" width="68" height="68" alt="SantaDraw" style="width:68px;height:68px;border-radius:50%;border:2.5px solid #E8AD42;display:block;margin:0 auto 10px auto;">
          <div style="font-size:12px;letter-spacing:2px;text-transform:uppercase;color:#F7CE68;font-weight:700;">🎄 {party['name']}</div>
          <h1 style="margin:8px 0 0 0;font-size:24px;color:#FFFBF2;font-family:Georgia,serif;">Tiệc bắt đầu rồi, {rec['name']} ơi! 🎉</h1>
        </td></tr>
        <tr><td style="padding:24px;text-align:center;color:#4D6B5D;font-size:15px;line-height:1.65;">
          <p style="margin:0 0 16px 0;">Món quà Secret Santa dành riêng cho bạn mang <strong>số bí ẩn</strong>:</p>
          <div style="display:inline-block;background:#C81E2B;border:3px solid #E8AD42;border-radius:18px;padding:18px 36px;margin:0 0 20px 0;">
            <div style="font-size:11px;letter-spacing:2px;text-transform:uppercase;color:#F7CE68;font-weight:700;">SỐ BÍ ẨN CỦA BẠN</div>
            <div style="font-size:42px;font-weight:800;color:#FFFBF2;line-height:1.15;margin-top:4px;font-family:Georgia,serif;">#{code}</div>
          </div>
          <p style="margin:0 0 18px 0;">Hãy giữ số <strong style="color:#0D4A34;">#{code}</strong> này đến buổi tiệc và <strong>chờ Host đọc tên</strong> nhé! 🎅</p>
          <p style="margin:0;">
            <a href="{personal_url}" style="display:inline-block;background:#0D4A34;color:#FFFBF2;text-decoration:none;font-weight:700;font-size:14px;padding:11px 22px;border-radius:11px;">Mở trang cá nhân</a>
          </p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>"""
    return subject, html_body


def base_url() -> str:
    return request.url_root.rstrip("/")


def require_settings_unlocked() -> bool:
    return bool(session.get("settings_ok"))


# ------------------------------------------------------------------ routes ---

def _asset_version() -> str:
    mtimes = []
    for rel in ("static/style.css", "static/app.js"):
        p = os.path.join(BASE_DIR, rel)
        if os.path.exists(p):
            mtimes.append(int(os.path.getmtime(p)))
    return str(max(mtimes) if mtimes else 1)


@app.context_processor
def inject_globals():
    return {
        "app_title": APP_TITLE,
        "year": datetime.now().year,
        "settings_unlocked": require_settings_unlocked(),
        "asset_v": _asset_version(),
    }


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/create")
def create_page():
    return render_template("create.html")


@app.post("/create")
def create_submit():
    name = (request.form.get("party_name") or "").strip()
    organizer = (request.form.get("organizer_name") or "").strip()
    org_email = clean_email(request.form.get("organizer_email"))
    budget = (request.form.get("budget") or "").strip() or "Dưới 200k"
    currency = (request.form.get("currency") or "VNĐ").strip()
    event_date = (request.form.get("event_date") or "").strip()
    note = (request.form.get("note") or "").strip()
    join_open = 1 if request.form.get("join_open") else 0

    names = request.form.getlist("p_name[]")
    emails = request.form.getlist("p_email[]")

    if not name:
        name = "Secret Santa"
    if not organizer:
        flash("Cần tên người tổ chức.", "error")
        return redirect(url_for("create_page"))

    people = [(organizer, org_email)]
    seen = {organizer.lower()}
    for raw_name, raw_email in zip(names, emails):
        nm = (raw_name or "").strip()
        if not nm:
            continue
        key = nm.lower()
        if key in seen:
            continue
        seen.add(key)
        people.append((nm, clean_email(raw_email)))

    if len(people) < 3:
        flash("Cần ít nhất 3 người mới chơi được.", "error")
        return redirect(url_for("create_page"))

    conn = db()
    token = new_token()
    cur = conn.execute(
        "INSERT INTO parties(token, name, budget, currency, event_date, note, join_open, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (token, name, budget, currency, event_date, note, join_open, now_iso()))
    party_id = cur.lastrowid
    for i, (nm, em) in enumerate(people):
        conn.execute(
            "INSERT INTO participants(party_id, name, email, token, wishlist_slug, is_organizer, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (party_id, nm, em, new_token(), new_token(), 1 if i == 0 else 0, now_iso()))
    conn.commit()
    return redirect(url_for("admin", token=token, fresh=1))


@app.get("/party/<token>")
def admin(token):
    party = party_or_404(token)
    rows = participants_of(party["id"])
    return render_template(
        "admin.html",
        party=party,
        participants=rows,
        exclusions=exclusions_of(party["id"]),
        mystery_codes=mystery_codes_of(party["id"]) if party["drawn"] else [],
        mail_job=latest_mail_job(party["id"]),
        stats=party_stats(party),
        fresh=request.args.get("fresh"),
        smtp_ok=smtp_ready(),
        base=base_url(),
    )


@app.get("/party/<token>/mail-status")
def mail_status(token):
    party = party_or_404(token)
    job = latest_mail_job(party["id"])
    if not job:
        return jsonify({"has_job": False})
    return jsonify({
        "has_job": True,
        "id": job["id"],
        "job_type": job["job_type"],
        "total": job["total"],
        "sent": job["sent"],
        "failed": job["failed"],
        "current_name": job["current_name"],
        "status": job["status"],
        "error_summary": job["error_summary"],
    })


@app.post("/party/<token>/settings")
def admin_settings(token):
    party = party_or_404(token)
    db().execute(
        "UPDATE parties SET name=?, budget=?, currency=?, event_date=?, note=?, join_open=? WHERE id=?",
        ((request.form.get("party_name") or party["name"]).strip(),
         (request.form.get("budget") or "").strip() or "Dưới 200k",
         (request.form.get("currency") or party["currency"]).strip(),
         (request.form.get("event_date") or "").strip(),
         (request.form.get("note") or "").strip(),
         1 if request.form.get("join_open") else 0,
         party["id"]))
    db().commit()
    flash("Đã lưu thông tin party.", "ok")
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/participants")
def add_participant(token):
    party = party_or_404(token)
    nm = (request.form.get("name") or "").strip()
    em = clean_email(request.form.get("email"))
    if not nm:
        flash("Tên không được để trống.", "error")
        return redirect(url_for("admin", token=token))
    exists = db().execute(
        "SELECT 1 FROM participants WHERE party_id=? AND lower(name)=lower(?)",
        (party["id"], nm)).fetchone()
    if exists:
        flash(f"'{nm}' đã có trong party.", "error")
        return redirect(url_for("admin", token=token))
    db().execute(
        "INSERT INTO participants(party_id, name, email, token, wishlist_slug, is_organizer, created_at) "
        "VALUES (?,?,?,?,?,0,?)",
        (party["id"], nm, em, new_token(), new_token(), now_iso()))
    if party["drawn"]:
        invalidate_draw(party["id"])
        flash("Đã thêm người — cần chia tên lại.", "warn")
    else:
        flash(f"Đã thêm {nm}.", "ok")
    db().commit()
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/participants/<int:pid>/email")
def update_participant_email(token, pid):
    party = party_or_404(token)
    row = db().execute("SELECT * FROM participants WHERE id=? AND party_id=?", (pid, party["id"])).fetchone()
    if row is None:
        abort(404)
    em = clean_email(request.form.get("email"))
    if not is_email(em):
        flash(f"Email cho {row['name']} không hợp lệ.", "error")
        return redirect(url_for("admin", token=token))
    db().execute("UPDATE participants SET email=? WHERE id=?", (em, pid))
    db().commit()
    flash(f"Đã cập nhật email cho {row['name']}.", "ok")
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/participants/<int:pid>/delete")
def delete_participant(token, pid):
    party = party_or_404(token)
    row = db().execute("SELECT * FROM participants WHERE id=? AND party_id=?", (pid, party["id"])).fetchone()
    if row is None:
        abort(404)
    db().execute("DELETE FROM participants WHERE id=?", (pid,))
    invalidate_draw(party["id"])
    db().commit()
    flash(f"Đã xoá {row['name']}.", "ok")
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/participants/<int:pid>/resend-mail")
def resend_participant_mail(token, pid):
    party = party_or_404(token)
    ok_smtp, reason = smtp_ready()
    if not ok_smtp:
        flash(reason, "error")
        return redirect(url_for("admin", token=token))
    rows = participants_of(party["id"])
    p = next((r for r in rows if r["id"] == pid), None)
    if p is None:
        abort(404)
    if not is_email(p["email"]):
        flash(f"{p['name']} chưa có email hợp lệ.", "error")
        return redirect(url_for("admin", token=token))

    root = base_url()
    org = next((r["name"] for r in rows if r["is_organizer"]), "Host")
    if party["game_started"]:
        row_in = db().execute(
            "SELECT gift_code FROM participants WHERE party_id=? AND receiver_id=? AND gift_code != '' LIMIT 1",
            (party["id"], p["id"])).fetchone()
        if not row_in:
            flash(f"Chưa có mã số bí ẩn dành cho {p['name']}.", "error")
            return redirect(url_for("admin", token=token))
        job_type = "start"
        subject, html_body = build_start_mail(party, p, row_in["gift_code"], root)
    elif party["drawn"] and p["receiver_id"]:
        receiver = db().execute("SELECT * FROM participants WHERE id=?", (p["receiver_id"],)).fetchone()
        ctx = email_context(party, p, receiver, root)
        try:
            subject = render_template_string_safe(get_setting("email_subject"), ctx)
            html_body = render_template_string_safe(get_setting("email_body"), ctx)
        except DrawError as exc:
            flash(str(exc), "error")
            return redirect(url_for("admin", token=token))
        job_type = "draw"
    else:
        job_type = "wishlist"
        subject, html_body = build_wishlist_mail(party, p, org, root)

    enqueue_mail_job(party["id"], job_type, [{
        "pid": p["id"], "name": p["name"], "email": p["email"],
        "subject": subject, "html": html_body,
    }])
    flash(f"Đang gửi lại Gmail cho {p['name']} ({p['email']})…", "ok")
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/remind-wishlist")
def remind_wishlist(token):
    party = party_or_404(token)
    ok_smtp, reason = smtp_ready()
    if not ok_smtp:
        flash(reason, "error")
        return redirect(url_for("admin", token=token))
    rows = participants_of(party["id"])
    only_unsent = request.form.get("only_unsent") == "1"
    targets = [
        p for p in rows
        if is_email(p["email"]) and not has_wishlist(p)
        and (not only_unsent or not (p["last_mail_type"] == "wishlist" and p["last_mail_status"] == "sent"))
    ]
    if not targets:
        flash("Không có ai cần gửi (mọi người đã điền wishlist hoặc đã nhận mail).", "ok")
        return redirect(url_for("admin", token=token))
    org = next((p["name"] for p in rows if p["is_organizer"]), "Host")
    root = base_url()
    items = []
    for p in targets:
        subject, html_body = build_wishlist_mail(party, p, org, root)
        items.append({"pid": p["id"], "name": p["name"], "email": p["email"], "subject": subject, "html": html_body})
    enqueue_mail_job(party["id"], "wishlist", items)
    flash(f"Đang gửi lần lượt từng người tới {len(items)} Gmail (delay {MAIL_DELAY_SEC}s/người). Theo dõi tiến độ ngay trên trang!", "ok")
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/sync-sheet")
def sync_sheet(token):
    party = party_or_404(token)
    raw_url = (request.form.get("sheet_url") or party["sheet_url"] or "").strip()
    if not raw_url:
        flash("Dán link Google Sheet trước đã.", "error")
        return redirect(url_for("admin", token=token))
    try:
        added, updated, total = sync_party_from_sheet(party, raw_url)
    except DrawError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin", token=token))
    msg = f"Đã đồng bộ Google Sheet ({total} người): thêm {added}, cập nhật {updated}."
    if added and party["drawn"]:
        msg += " Có người mới — cần chia tên lại."
        flash(msg, "warn")
    else:
        flash(msg, "ok")
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/exclusions")
def add_exclusion(token):
    party = party_or_404(token)

    def resolve(value: str):
        value = (value or "").strip()
        if not value:
            return None
        if value.isdigit():
            return db().execute("SELECT * FROM participants WHERE id=? AND party_id=?",
                                (int(value), party["id"])).fetchone()
        return db().execute("SELECT * FROM participants WHERE party_id=? AND lower(name)=lower(?)",
                            (party["id"], value)).fetchone()

    a = resolve(request.form.get("a"))
    b = resolve(request.form.get("b"))
    if not a or not b:
        flash("Chọn đủ hai người để loại trừ.", "error")
    elif a["id"] == b["id"]:
        flash("Một người không thể loại trừ chính mình.", "error")
    else:
        dup = db().execute(
            "SELECT 1 FROM exclusions WHERE party_id=? AND ((a_id=? AND b_id=?) OR (a_id=? AND b_id=?))",
            (party["id"], a["id"], b["id"], b["id"], a["id"])).fetchone()
        if dup:
            flash("Cặp này đã bị loại trừ rồi.", "error")
        else:
            db().execute("INSERT INTO exclusions(party_id, a_id, b_id) VALUES (?,?,?)",
                         (party["id"], a["id"], b["id"]))
            invalidate_draw(party["id"])
            db().commit()
            flash(f"Đã loại trừ {a['name']} ↔ {b['name']}.", "ok")
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/exclusions/<int:eid>/delete")
def delete_exclusion(token, eid):
    party = party_or_404(token)
    db().execute("DELETE FROM exclusions WHERE id=? AND party_id=?", (eid, party["id"]))
    invalidate_draw(party["id"])
    db().commit()
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/draw")
def do_draw(token):
    party = party_or_404(token)
    try:
        run_draw(party)
    except DrawError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin", token=token))
    flash("Đã chia tên xong. Giờ gửi mail cho từng người.", "ok")
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/reset")
def reset_draw(token):
    party = party_or_404(token)
    invalidate_draw(party["id"])
    db().commit()
    flash("Đã xoá kết quả chia tên.", "warn")
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/start-game")
def start_game(token):
    party = party_or_404(token)
    if not party["drawn"]:
        flash("Cần chia tên trước khi bắt đầu trò chơi.", "error")
        return redirect(url_for("admin", token=token))
    pairs = mystery_codes_of(party["id"])
    if not pairs:
        flash("Chưa có ai điền số bí ẩn cho gói quà.", "error")
        return redirect(url_for("admin", token=token))
    rows = participants_of(party["id"])
    code_for_receiver = {
        r["receiver_id"]: r["gift_code"]
        for r in rows
        if r["receiver_id"] and (r["gift_code"] or "").strip()
    }
    db().execute("UPDATE parties SET game_started=1, started_at=? WHERE id=?", (now_iso(), party["id"]))
    db().commit()

    ok_smtp, _ = smtp_ready()
    if not ok_smtp:
        flash("🎉 Trò chơi đã bắt đầu! (Chưa cấu hình SMTP nên chưa gửi Gmail.)", "warn")
        return redirect(url_for("admin", token=token))

    root = base_url()
    items = []
    for rec in rows:
        code = code_for_receiver.get(rec["id"], "")
        if not code or not is_email(rec["email"]):
            continue
        subject, html_body = build_start_mail(party, rec, code, root)
        items.append({"pid": rec["id"], "name": rec["name"], "email": rec["email"], "subject": subject, "html": html_body})
    if items:
        enqueue_mail_job(party["id"], "start", items)
        flash(f"🎉 Trò chơi đã bắt đầu! Đang gửi lần lượt số bí ẩn tới {len(items)} Gmail (delay {MAIL_DELAY_SEC}s/người).", "ok")
    else:
        flash("🎉 Trò chơi đã bắt đầu!", "ok")
    return redirect(url_for("admin", token=token))


def sample_pair(party_id: int):
    rows = participants_of(party_id)
    if not rows:
        return None, None
    giver = next((r for r in rows if r["receiver_id"]), rows[0])
    if giver["receiver_id"]:
        receiver = db().execute("SELECT * FROM participants WHERE id=?", (giver["receiver_id"],)).fetchone()
    else:
        receiver = rows[1] if len(rows) > 1 else rows[0]
    return giver, receiver


@app.get("/party/<token>/email")
def email_composer(token):
    party = party_or_404(token)
    rows = participants_of(party["id"])
    sample_giver, receiver = sample_pair(party["id"])
    ctx = email_context(party, sample_giver, receiver, base_url()) if sample_giver else {}
    subject_tpl = get_setting("email_subject")
    body_tpl = get_setting("email_body")
    preview_subject = ""
    preview_body = ""
    if ctx:
        try:
            preview_subject = render_template_string_safe(subject_tpl, ctx)
            preview_body = render_template_string_safe(body_tpl, ctx)
        except DrawError as exc:
            preview_subject = f"⚠ {exc}"
            preview_body = f"<p style='color:#ff6b6b;font-family:sans-serif;padding:16px;'>{exc}</p>"
            flash(str(exc), "error")
    return render_template(
        "email.html",
        party=party,
        participants=rows,
        subject=subject_tpl,
        body=body_tpl,
        placeholders=PLACEHOLDER_DOC,
        preview_subject=preview_subject,
        preview_body=preview_body,
        smtp_ok=smtp_ready(),
        base=base_url(),
    )


@app.post("/party/<token>/email/save")
def email_save(token):
    party_or_404(token)
    set_setting("email_subject", request.form.get("subject") or "")
    set_setting("email_body", request.form.get("body") or "")
    db().commit()
    flash("Đã lưu template mail.", "ok")
    return redirect(url_for("email_composer", token=token))


@app.post("/party/<token>/email/preview")
def email_preview(token):
    party = party_or_404(token)
    giver, receiver = sample_pair(party["id"])
    if not giver:
        return jsonify({"ok": False, "error": "Chưa có người tham gia."}), 400
    ctx = email_context(party, giver, receiver, base_url())
    try:
        subject = render_template_string_safe(request.form.get("subject") or "", ctx)
        body = render_template_string_safe(request.form.get("body") or "", ctx)
    except DrawError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "subject": subject, "body": body})


@app.post("/party/<token>/email/send")
def email_send(token):
    party = party_or_404(token)
    if not party["drawn"]:
        flash("Chưa chia tên thì chưa gửi được.", "error")
        return redirect(url_for("admin", token=token))
    ok_smtp, reason = smtp_ready()
    if not ok_smtp:
        flash(reason, "error")
        return redirect(url_for("admin", token=token))
    target = request.form.get("participant_id")
    only_unsent = request.form.get("only_unsent") == "1"
    rows = participants_of(party["id"])
    if target and target != "all":
        rows = [r for r in rows if str(r["id"]) == str(target)]
    subject_tpl = get_setting("email_subject")
    body_tpl = get_setting("email_body")
    root = base_url()
    items = []
    errors = []
    for giver in rows:
        if not giver["receiver_id"] or not is_email(giver["email"]):
            continue
        if only_unsent and giver["last_mail_type"] == "draw" and giver["last_mail_status"] == "sent":
            continue
        receiver = db().execute("SELECT * FROM participants WHERE id=?", (giver["receiver_id"],)).fetchone()
        ctx = email_context(party, giver, receiver, root)
        try:
            subject = render_template_string_safe(subject_tpl, ctx)
            body = render_template_string_safe(body_tpl, ctx)
        except DrawError as exc:
            errors.append(f"{giver['name']}: {exc}")
            continue
        items.append({"pid": giver["id"], "name": giver["name"], "email": giver["email"], "subject": subject, "html": body})
    if errors:
        flash("Template lỗi: " + " | ".join(errors[:2]), "error")
        return redirect(url_for("admin", token=token))
    if not items:
        flash("Không có ai cần gửi (mọi người đã nhận mail hoặc thiếu email).", "ok")
        return redirect(url_for("admin", token=token))
    enqueue_mail_job(party["id"], "draw", items)
    flash(f"Đang gửi lần lượt từng người tới {len(items)} Gmail (delay {MAIL_DELAY_SEC}s/người). Theo dõi tiến độ ngay trên trang!", "ok")
    return redirect(url_for("admin", token=token))


@app.post("/party/<token>/email/test")
def email_test(token):
    party = party_or_404(token)
    to = clean_email(request.form.get("to_email"))
    if not is_email(to):
        flash("Nhập địa chỉ mail hợp lệ để test.", "error")
        return redirect(url_for("email_composer", token=token))
    giver, receiver = sample_pair(party["id"])
    if giver is None:
        flash("Chưa có người tham gia.", "error")
        return redirect(url_for("email_composer", token=token))
    ctx = email_context(party, giver, receiver, base_url())
    try:
        subject = render_template_string_safe(request.form.get("subject") or get_setting("email_subject"), ctx)
        body = render_template_string_safe(request.form.get("body") or get_setting("email_body"), ctx)
    except DrawError as exc:
        flash(str(exc), "error")
        return redirect(url_for("email_composer", token=token))
    ok, err = send_mail(to, "[TEST] " + subject, body)
    flash("Mail test đã gửi tới " + to if ok else "Gửi test lỗi: " + err, "ok" if ok else "error")
    return redirect(url_for("email_composer", token=token))


@app.get("/join/<token>")
def join_page(token):
    party = party_or_404(token)
    if not party["join_open"]:
        return render_template("join.html", party=party, closed=True), 403
    return render_template("join.html", party=party, closed=False)


@app.post("/join/<token>")
def join_submit(token):
    party = party_or_404(token)
    if not party["join_open"]:
        abort(403)
    nm = (request.form.get("name") or "").strip()
    em = clean_email(request.form.get("email"))
    if not nm:
        flash("Nhập tên đã.", "error")
        return redirect(url_for("join_page", token=token))
    exists = db().execute("SELECT 1 FROM participants WHERE party_id=? AND lower(name)=lower(?)",
                          (party["id"], nm)).fetchone()
    if exists:
        flash("Tên này đã có trong party. Nếu là bạn, hãy mở bằng link cá nhân riêng hoặc nhờ host gửi lại.", "error")
        return redirect(url_for("join_page", token=token))
    p_token, w_slug = new_token(), new_token()
    db().execute(
        "INSERT INTO participants(party_id, name, email, token, wishlist_slug, is_organizer, created_at) "
        "VALUES (?,?,?,?,?,0,?)",
        (party["id"], nm, em, p_token, w_slug, now_iso()))
    invalidate_draw(party["id"])
    db().commit()
    return redirect(url_for("participant", token=p_token))


@app.get("/p/<token>")
def participant(token):
    me = participant_or_404(token)
    party = db().execute("SELECT * FROM parties WHERE id=?", (me["party_id"],)).fetchone()
    receiver = None
    if party["drawn"] and me["receiver_id"]:
        receiver = db().execute("SELECT * FROM participants WHERE id=?", (me["receiver_id"],)).fetchone()
    receiver_items = []
    if receiver:
        receiver_items = db().execute(
            "SELECT * FROM wishlist_items WHERE participant_id=? ORDER BY id", (receiver["id"],)).fetchall()
    my_items = db().execute(
        "SELECT * FROM wishlist_items WHERE participant_id=? ORDER BY id", (me["id"],)).fetchall()
    my_incoming_code = ""
    if party["game_started"]:
        row_in = db().execute(
            "SELECT gift_code FROM participants WHERE party_id=? AND receiver_id=? AND gift_code != '' LIMIT 1",
            (party["id"], me["id"])).fetchone()
        if row_in:
            my_incoming_code = row_in["gift_code"]
    return render_template(
        "participant.html",
        party=party, me=me, receiver=receiver,
        receiver_items=receiver_items, my_items=my_items,
        my_incoming_code=my_incoming_code,
        base=base_url(),
    )


@app.post("/p/<token>/surprise")
def save_surprise(token):
    me = participant_or_404(token)
    if not ensure_not_started(me["party_id"]):
        return redirect(url_for("participant", token=token))
    gender = (request.form.get("gender") or me["gender"] or "").strip()
    fav_color = (request.form.get("fav_color") or "").strip()
    note = (request.form.get("note") or "").strip()
    if gender not in ("Nam", "Nữ", "Khác"):
        flash("Vui lòng chọn giới tính của bạn.", "error")
        return redirect(url_for("participant", token=token))
    if not fav_color:
        flash("Vui lòng nhập màu sắc bạn thích để người tặng dễ chọn quà.", "error")
        return redirect(url_for("participant", token=token))
    db().execute(
        "UPDATE participants SET surprise_mode=1, gender=?, fav_color=?, wishlist_note=? WHERE id=?",
        (gender, fav_color, note if note else me["wishlist_note"], me["id"]))
    db().commit()
    flash("Đã bật chế độ Random (món gì cũng được)! Người tặng sẽ chọn quà theo giới tính & màu sắc của bạn.", "ok")
    return redirect(url_for("participant", token=token))


@app.post("/p/<token>/gender")
def save_gender(token):
    me = participant_or_404(token)
    if not ensure_not_started(me["party_id"]):
        return redirect(url_for("participant", token=token))
    gender = (request.form.get("gender") or "").strip()
    if gender not in ("Nam", "Nữ", "Khác"):
        flash("Chọn giới tính hợp lệ (Nam, Nữ hoặc Khác).", "error")
        return redirect(url_for("participant", token=token))
    db().execute("UPDATE participants SET gender=? WHERE id=?", (gender, me["id"]))
    db().commit()
    flash(f"Đã lưu giới tính: {gender}.", "ok")
    return redirect(url_for("participant", token=token))


def ensure_not_started(party_id: int) -> bool:
    p = db().execute("SELECT game_started FROM parties WHERE id=?", (party_id,)).fetchone()
    if p and p["game_started"]:
        flash("Trò chơi đã bắt đầu — thông tin đã được khoá để tránh thay đổi nhầm.", "warn")
        return False
    return True


@app.post("/p/<token>/gift-ready")
def toggle_gift_ready(token):
    me = participant_or_404(token)
    party = db().execute("SELECT * FROM parties WHERE id=?", (me["party_id"],)).fetchone()
    if not party["drawn"] or not me["receiver_id"]:
        abort(403)
    if party["game_started"]:
        flash("Trò chơi đã bắt đầu — thông tin đã được khoá.", "warn")
        return redirect(url_for("participant", token=token))
    new_val = 0 if me["gift_ready"] else 1
    db().execute("UPDATE participants SET gift_ready=? WHERE id=?", (new_val, me["id"]))
    db().commit()
    if new_val:
        flash(f"Đã xác nhận gói quà xong! Nhớ ghi số #{me['gift_code']} lên hộp quà nhé.", "ok")
    else:
        flash("Đã chuyển trạng thái gói quà về đang chuẩn bị.", "warn")
    return redirect(url_for("participant", token=token))


@app.post("/p/<token>/gift-code")
def save_gift_code(token):
    me = participant_or_404(token)
    party = db().execute("SELECT * FROM parties WHERE id=?", (me["party_id"],)).fetchone()
    if not party["drawn"] or not me["receiver_id"]:
        abort(403)
    code = (request.form.get("gift_code") or "").strip().lstrip("#")
    if not re.fullmatch(r"[0-9A-Za-z]{1,8}", code):
        flash("Số bí ẩn chỉ gồm số hoặc chữ ngắn (tối đa 8 ký tự, VD: 07, 24, 88).", "error")
        return redirect(url_for("participant", token=token))
    dup = db().execute(
        "SELECT 1 FROM participants WHERE party_id=? AND id != ? AND lower(gift_code)=lower(?)",
        (party["id"], me["id"], code)).fetchone()
    if dup:
        flash(f"Số bí ẩn #{code} đã có người dùng rồi — hãy chọn một số khác nhé!", "error")
        return redirect(url_for("participant", token=token))
    db().execute("UPDATE participants SET gift_code=? WHERE id=?", (code, me["id"]))
    db().commit()
    flash(f"Đã lưu số bí ẩn #{code} cho gói quà! Nhớ ghi #{code} lên hộp quà nhé.", "ok")
    return redirect(url_for("participant", token=token))


@app.get("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.post("/p/<token>/wishlist")
def wishlist_add(token):
    me = participant_or_404(token)
    if not ensure_not_started(me["party_id"]):
        return redirect(url_for("participant", token=token))
    gender = (request.form.get("gender") or me["gender"] or "").strip()
    if gender not in ("Nam", "Nữ", "Khác"):
        flash("Vui lòng chọn giới tính của bạn trước khi thêm wishlist.", "error")
        return redirect(url_for("participant", token=token))
    if gender != me["gender"] or me["surprise_mode"]:
        db().execute("UPDATE participants SET gender=?, surprise_mode=0 WHERE id=?", (gender, me["id"]))
    cur_count = db().execute(
        "SELECT COUNT(*) c FROM wishlist_items WHERE participant_id=?", (me["id"],)).fetchone()["c"]
    if cur_count >= 3:
        flash("Wishlist chỉ được tối đa 3 món để đối phương chọn 1 món chuẩn bị.", "warn")
        db().commit()
        return redirect(url_for("participant", token=token))
    title = (request.form.get("title") or "").strip()
    if not title:
        flash("Nhập tên món quà đã.", "error")
        db().commit()
        return redirect(url_for("participant", token=token))
    raw_url = (request.form.get("url") or "").strip()
    safe_url = clean_url(raw_url)
    if raw_url and not safe_url:
        flash("Link shop phải bắt đầu bằng http:// hoặc https://.", "error")
        db().commit()
        return redirect(url_for("participant", token=token))
    try:
        image_path = save_wishlist_image(request.files.get("image"))
    except DrawError as exc:
        flash(str(exc), "error")
        db().commit()
        return redirect(url_for("participant", token=token))
    db().execute(
        "INSERT INTO wishlist_items(participant_id, title, url, note, image_path, created_at) VALUES (?,?,?,?,?,?)",
        (me["id"], title, safe_url,
         (request.form.get("note") or "").strip(), image_path, now_iso()))
    db().commit()
    flash(f"Đã thêm món vào wishlist ({cur_count + 1}/3).", "ok")
    return redirect(url_for("participant", token=token))


@app.post("/p/<token>/wishlist/<int:item_id>/delete")
def wishlist_delete(token, item_id):
    me = participant_or_404(token)
    if not ensure_not_started(me["party_id"]):
        return redirect(url_for("participant", token=token))
    row = db().execute("SELECT image_path FROM wishlist_items WHERE id=? AND participant_id=?",
                       (item_id, me["id"])).fetchone()
    db().execute("DELETE FROM wishlist_items WHERE id=? AND participant_id=?", (item_id, me["id"]))
    db().commit()
    if row and row["image_path"]:
        try:
            os.remove(os.path.join(UPLOAD_DIR, row["image_path"]))
        except OSError:
            pass
    return redirect(url_for("participant", token=token))


@app.post("/p/<token>/claim/<int:item_id>")
def claim_item(token, item_id):
    me = participant_or_404(token)
    party = db().execute("SELECT * FROM parties WHERE id=?", (me["party_id"],)).fetchone()
    item = db().execute("SELECT * FROM wishlist_items WHERE id=?", (item_id,)).fetchone()
    if item is None:
        abort(404)
    if not party["drawn"] or me["receiver_id"] != item["participant_id"]:
        abort(403)
    if item["claimed_by"] and item["claimed_by"] != me["id"]:
        flash("Món này đã có người khác đánh dấu mua.", "warn")
        return redirect(url_for("participant", token=token))
    new_value = None if item["claimed_by"] == me["id"] else me["id"]
    db().execute("UPDATE wishlist_items SET claimed_by=? WHERE id=?", (new_value, item_id))
    db().commit()
    return redirect(url_for("participant", token=token))


@app.post("/p/<token>/note")
def save_note(token):
    me = participant_or_404(token)
    if not ensure_not_started(me["party_id"]):
        return redirect(url_for("participant", token=token))
    db().execute("UPDATE participants SET wishlist_note=? WHERE id=?",
                 ((request.form.get("note") or "").strip(), me["id"]))
    db().commit()
    flash("Đã lưu ghi chú wishlist.", "ok")
    return redirect(url_for("participant", token=token))


@app.get("/wish/<slug>")
def public_wishlist(slug):
    owner = db().execute("SELECT * FROM participants WHERE wishlist_slug=?", (slug,)).fetchone()
    if owner is None:
        abort(404)
    party = db().execute("SELECT * FROM parties WHERE id=?", (owner["party_id"],)).fetchone()
    items = db().execute("SELECT * FROM wishlist_items WHERE participant_id=? ORDER BY id",
                         (owner["id"],)).fetchall()
    return render_template("wishlist.html", party=party, owner=owner, items=items)


# ---------------------------------------------------------------- settings ---

@app.get("/settings")
def settings_page():
    if not require_settings_unlocked():
        return render_template("settings.html", locked=True)
    return render_template(
        "settings.html", locked=False,
        config={k: get_setting(k) for k in DEFAULT_SETTINGS if k != "passcode_hash"},
        smtp_ok=smtp_ready())


@app.post("/settings/login")
def settings_login():
    code = request.form.get("passcode") or ""
    stored = get_setting("passcode_hash")
    if stored and check_password_hash(stored, code):
        session["settings_ok"] = True
        flash("Đã mở khoá cài đặt.", "ok")
    else:
        flash("Sai mật khẩu cài đặt.", "error")
    return redirect(url_for("settings_page"))


@app.post("/settings/logout")
def settings_logout():
    session.pop("settings_ok", None)
    return redirect(url_for("settings_page"))


@app.post("/settings")
def settings_save():
    if not require_settings_unlocked():
        abort(403)
    for key in ("smtp_host", "smtp_port", "smtp_encryption", "smtp_user",
                "smtp_from_name", "smtp_from_email"):
        set_setting(key, (request.form.get(key) or "").strip())
    pw = request.form.get("smtp_password") or ""
    if pw and pw != "********":
        set_setting("smtp_password", pw)
    new_pass = (request.form.get("new_passcode") or "").strip()
    if new_pass:
        set_setting("passcode_hash", generate_password_hash(new_pass))
    db().commit()
    flash("Đã lưu cấu hình.", "ok")
    return redirect(url_for("settings_page"))


@app.post("/settings/test-smtp")
def settings_test_smtp():
    if not require_settings_unlocked():
        abort(403)
    to = clean_email(request.form.get("to_email"))
    if not is_email(to):
        flash("Nhập mail nhận test.", "error")
        return redirect(url_for("settings_page"))
    ok, err = send_mail(to, f"[{APP_TITLE}] Test SMTP", "<p>SMTP hoạt động. 🎄</p>")
    flash("SMTP OK — mail test đã gửi." if ok else "SMTP lỗi: " + err, "ok" if ok else "error")
    return redirect(url_for("settings_page"))


@app.get("/health")
def health():
    return jsonify({"ok": True, "app": APP_TITLE, "db": os.path.basename(DB_PATH)})


@app.errorhandler(413)
def too_large(_e):
    flash("Ảnh quá lớn (tối đa 6MB). Chọn ảnh nhẹ hơn nhé.", "error")
    return redirect(request.referrer or url_for("index"))


@app.errorhandler(404)
def not_found(_e):
    return render_template("404.html"), 404


init_db()


if __name__ == "__main__":
    port = int(os.environ.get("SANTA_PORT", "5000"))
    print(f"  {APP_TITLE} -> http://127.0.0.1:{port}")
    app.run(host=os.environ.get("SANTA_HOST", "127.0.0.1"), port=port, debug=False)
