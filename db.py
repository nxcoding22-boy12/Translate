import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DB_PATH = Path(os.getenv("DB_PATH", "data/nx_translate.db"))


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                approved INTEGER NOT NULL DEFAULT 0,
                expires_at TEXT,
                target_lang TEXT NOT NULL DEFAULT 'hi',
                output_format TEXT NOT NULL DEFAULT 'docx',
                split_mode TEXT NOT NULL DEFAULT 'auto'
            )
            """
        )
        conn.commit()


def ensure_user(user_id: int, is_admin: bool = False) -> dict:
    init_db()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT user_id, approved, expires_at, target_lang, output_format, split_mode FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if not row:
            approved_val = 1 if is_admin else 0
            conn.execute(
                "INSERT INTO users (user_id, approved) VALUES (?, ?)",
                (user_id, approved_val),
            )
            conn.commit()
            row = (user_id, approved_val, None, "hi", "docx", "auto")

        return {
            "user_id": row[0],
            "approved": bool(row[1]),
            "expires_at": row[2],
            "target_lang": row[3],
            "output_format": row[4],
            "split_mode": row[5],
        }


def set_user_setting(user_id: int, column: str, value: str) -> None:
    if column not in {"target_lang", "output_format", "split_mode"}:
        raise ValueError("Invalid column")
    init_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(f"UPDATE users SET {column} = ? WHERE user_id = ?", (value, user_id))
        conn.commit()


def set_user_access(user_id: int, approved: bool, expires_at_iso: Optional[str]) -> None:
    init_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "UPDATE users SET approved = ?, expires_at = ? WHERE user_id = ?",
            (1 if approved else 0, expires_at_iso, user_id),
        )
        conn.commit()


def get_all_users() -> list[dict]:
    init_db()
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT user_id, approved, expires_at, target_lang, output_format, split_mode FROM users"
        ).fetchall()
    return [
        {
            "user_id": r[0],
            "approved": bool(r[1]),
            "expires_at": r[2],
            "target_lang": r[3],
            "output_format": r[4],
            "split_mode": r[5],
        }
        for r in rows
    ]


def has_active_access(user: dict, admin_ids: set[int]) -> bool:
    if user["user_id"] in admin_ids:
        return True
    if not user["approved"]:
        return False
    if user["expires_at"]:
        exp = datetime.fromisoformat(user["expires_at"])
        if datetime.now(timezone.utc) >= exp:
            set_user_access(user["user_id"], False, None)
            return False
    return True
  
