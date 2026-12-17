#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Database layer (SQLite) for Observatório Inteligente:
- editions: structured JSON reports for Brasil, Geopolitica, Mercado_Financeiro, Industria_e_Tecnologia
- flashcards: spaced-repetition memory cards (interval_days, ease, next_review, status)
- cognitive_profile: persistent adaptive profile (current_stage, blind_spots, session_history)
- settings: non-secret model preferences (API keys stay in env / local memory, scrubbed on cloud export)
"""

import os
import json
import sqlite3
from datetime import datetime, timedelta, timezone

BRT = timezone(timedelta(hours=-3))
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "observatorio.db")


def get_conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS editions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL,
        date TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT 'diaria',
        title TEXT NOT NULL,
        data_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE(category, date)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS flashcards (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL,
        ref_date TEXT NOT NULL,
        front TEXT NOT NULL,
        back TEXT NOT NULL,
        hint TEXT DEFAULT '',
        interval_days INTEGER DEFAULT 1,
        next_review TEXT NOT NULL,
        review_count INTEGER DEFAULT 0,
        last_result TEXT DEFAULT 'new',
        UNIQUE(front)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS cognitive_profile (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        current_stage INTEGER DEFAULT 2,
        stage_name TEXT DEFAULT 'Cadeia de 2ª Ordem e Efeitos Colaterais',
        blind_spots_json TEXT DEFAULT '[]',
        strengths_json TEXT DEFAULT '[]',
        sessions_completed INTEGER DEFAULT 0,
        updated_at TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS inference_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        edition_id INTEGER,
        category TEXT NOT NULL,
        date TEXT NOT NULL,
        difficulty TEXT NOT NULL,
        question TEXT NOT NULL,
        user_answer TEXT NOT NULL,
        ai_feedback TEXT NOT NULL,
        score REAL,
        detected_blind_spot TEXT DEFAULT '',
        created_at TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """)

    # Seed default cognitive profile if missing
    cur.execute("SELECT id FROM cognitive_profile WHERE id = 1")
    if not cur.fetchone():
        cur.execute("""
        INSERT INTO cognitive_profile (id, current_stage, stage_name, blind_spots_json, strengths_json, sessions_completed, updated_at)
        VALUES (1, 2, 'Cadeia de 2ª Ordem e Efeitos Colaterais', '[]', '[]', 0, ?)
        """, (datetime.now(BRT).isoformat(),))

    # Seed default settings — NEVER persist environment API keys into SQLite!
    defaults = {
        "primary_model": "gemini-4-hydrogen",
        "fallback_model": "gemini-4-hydrogen",
    }
    for k, v in defaults.items():
        cur.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))

    conn.commit()
    conn.close()


def scrub_secrets():
    """Removes any persisted API keys from settings and runs VACUUM so zero secret bytes remain in SQLite pages."""
    conn = get_conn()
    conn.execute("DELETE FROM settings WHERE key IN ('gemini_api_key', 'gemini_paid_api_key')")
    conn.commit()
    conn.execute("VACUUM")
    conn.close()


def get_setting(key, default=""):
    conn = get_conn()
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key, value):
    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
    conn.commit()
    conn.close()


def delete_edition(category, date_str):
    conn = get_conn()
    conn.execute("DELETE FROM editions WHERE category = ? AND date = ?", (category, date_str))
    conn.commit()
    conn.close()


def save_edition(category, date_str, mode, title, data_dict):
    conn = get_conn()
    now = datetime.now(BRT).isoformat()
    conn.execute("""
    INSERT INTO editions (category, date, mode, title, data_json, created_at)
    VALUES (?, ?, ?, ?, ?, ?)
    ON CONFLICT(category, date) DO UPDATE SET
        mode = excluded.mode,
        title = excluded.title,
        data_json = excluded.data_json,
        created_at = excluded.created_at
    """, (category, date_str, mode, title, json.dumps(data_dict, ensure_ascii=False), now))

    # Also auto-extract memory_radar items into flashcards
    today = datetime.now(BRT).strftime("%Y-%m-%d")
    for card in data_dict.get("memory_radar", []):
        front = card.get("title", "").strip()
        back = f"{card.get('rule', '')} — Status: {card.get('status', '')}".strip(" —")
        if front and back:
            conn.execute("""
            INSERT OR IGNORE INTO flashcards (category, ref_date, front, back, hint, interval_days, next_review)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            """, (category, date_str, f"O que você precisa lembrar sobre: {front}?", back, card.get("status", ""), today))

    conn.commit()
    conn.close()


def list_editions(category=None, limit=300):
    conn = get_conn()
    if category and category != "ALL":
        rows = conn.execute(
            "SELECT id, category, date, mode, title, data_json, created_at FROM editions WHERE category = ? ORDER BY date DESC, id DESC LIMIT ?",
            (category, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, category, date, mode, title, data_json, created_at FROM editions ORDER BY date DESC, id DESC LIMIT ?",
            (limit,)
        ).fetchall()
    conn.close()
    out = []
    for r in rows:
        out.append({
            "id": r["id"],
            "category": r["category"],
            "date": r["date"],
            "mode": r["mode"],
            "title": r["title"],
            "data": json.loads(r["data_json"]),
            "created_at": r["created_at"]
        })
    return out


def get_recent_context(category, days=7):
    """Returns compact summary of recent editions for anti-duplication & continuity."""
    editions = list_editions(category=category, limit=days)
    lines = []
    for ed in editions:
        d = ed["data"]
        priming = "; ".join(d.get("priming", [])[:4])
        lines.append(f"[{ed['date']}] {priming}")
    return "\n".join(lines)


def get_cognitive_profile():
    conn = get_conn()
    row = conn.execute("SELECT * FROM cognitive_profile WHERE id = 1").fetchone()
    recent = conn.execute(
        "SELECT * FROM inference_sessions ORDER BY id DESC LIMIT 10"
    ).fetchall()
    conn.close()
    return {
        "current_stage": row["current_stage"],
        "stage_name": row["stage_name"],
        "blind_spots": json.loads(row["blind_spots_json"]),
        "strengths": json.loads(row["strengths_json"]),
        "sessions_completed": row["sessions_completed"],
        "recent_sessions": [dict(r) for r in recent]
    }


def update_cognitive_profile(new_stage, stage_name, blind_spots, strengths):
    conn = get_conn()
    conn.execute("""
    UPDATE cognitive_profile
    SET current_stage = ?, stage_name = ?, blind_spots_json = ?, strengths_json = ?,
        sessions_completed = sessions_completed + 1, updated_at = ?
    WHERE id = 1
    """, (
        new_stage,
        stage_name,
        json.dumps(blind_spots[-8:], ensure_ascii=False),
        json.dumps(strengths[-8:], ensure_ascii=False),
        datetime.now(BRT).isoformat()
    ))
    conn.commit()
    conn.close()


def save_inference_session(edition_id, category, date_str, difficulty, question, user_answer, ai_feedback, score, blind_spot):
    conn = get_conn()
    conn.execute("""
    INSERT INTO inference_sessions (edition_id, category, date, difficulty, question, user_answer, ai_feedback, score, detected_blind_spot, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (edition_id, category, date_str, difficulty, question, user_answer, ai_feedback, score, blind_spot, datetime.now(BRT).isoformat()))
    conn.commit()
    conn.close()


def list_flashcards():
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM flashcards ORDER BY next_review ASC, id DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def review_flashcard(card_id, result):
    """Spaced repetition update: result in ('easy', 'hard', 'forgot')."""
    conn = get_conn()
    row = conn.execute("SELECT interval_days, review_count FROM flashcards WHERE id = ?", (card_id,)).fetchone()
    if not row:
        conn.close()
        return None
    interval = row["interval_days"]
    if result == "easy":
        new_interval = min(30, max(3, interval * 2))
    elif result == "hard":
        new_interval = max(1, int(interval * 1.2))
    else:  # forgot
        new_interval = 1

    next_rev = (datetime.now(BRT) + timedelta(days=new_interval)).strftime("%Y-%m-%d")
    conn.execute("""
    UPDATE flashcards
    SET interval_days = ?, next_review = ?, review_count = review_count + 1, last_result = ?
    WHERE id = ?
    """, (new_interval, next_rev, result, card_id))
    conn.commit()
    conn.close()
    return {"id": card_id, "interval_days": new_interval, "next_review": next_rev, "last_result": result}
