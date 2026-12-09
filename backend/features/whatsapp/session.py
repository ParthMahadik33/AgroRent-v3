"""
Persistent WhatsApp Bot Session Store.
Uses Redis when REDIS_URL is configured and reachable; automatically falls back
to a TTL-enforced SQLite table (`whatsapp_sessions`) so bot sessions survive
multi-worker Gunicorn requests and server restarts even without Redis.
"""

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from backend.config import REDIS_URL, WHATSAPP_SESSION_TTL_SECONDS
from backend.database import get_db

try:
    import redis as _redis_lib
except ImportError:
    _redis_lib = None


class WhatsAppSessionStore:
    def __init__(
        self,
        redis_url: Optional[str] = None,
        ttl_seconds: int = WHATSAPP_SESSION_TTL_SECONDS,
        key_prefix: str = "agrorent:wa:session:",
    ):
        self.redis_url = redis_url if redis_url is not None else REDIS_URL
        self.ttl_seconds = int(ttl_seconds)
        self.key_prefix = key_prefix
        self._redis_client = None
        self._redis_failed = False

    def _get_redis(self):
        if not self.redis_url or _redis_lib is None or self._redis_failed:
            return None
        if self._redis_client is None:
            try:
                client = _redis_lib.from_url(
                    self.redis_url,
                    decode_responses=True,
                    socket_connect_timeout=2,
                    socket_timeout=2,
                )
                client.ping()
                self._redis_client = client
            except Exception as exc:
                print(f"[WhatsAppSessionStore] Redis unavailable ({exc}); using SQLite session fallback.")
                self._redis_failed = True
                self._redis_client = None
        return self._redis_client

    def _redis_key(self, phone: str) -> str:
        return f"{self.key_prefix}{phone}"

    def _ensure_sqlite_table(self, conn) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS whatsapp_sessions (
                phone TEXT PRIMARY KEY,
                data TEXT NOT NULL,
                expires_at TIMESTAMP NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

    def get(self, phone: str) -> Dict[str, Any]:
        if not phone:
            return {}

        client = self._get_redis()
        if client is not None:
            try:
                raw = client.get(self._redis_key(phone))
                if raw:
                    parsed = json.loads(raw)
                    return parsed if isinstance(parsed, dict) else {}
                return {}
            except Exception as exc:
                print(f"[WhatsAppSessionStore] Redis get failed ({exc}); falling back to SQLite.")

        conn = get_db()
        try:
            self._ensure_sqlite_table(conn)
            now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            row = conn.execute(
                "SELECT data, expires_at FROM whatsapp_sessions WHERE phone = ?",
                (phone,),
            ).fetchone()
            if not row:
                return {}
            if str(row["expires_at"]) <= now_str:
                conn.execute("DELETE FROM whatsapp_sessions WHERE phone = ?", (phone,))
                conn.commit()
                return {}
            parsed = json.loads(row["data"])
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
        finally:
            conn.close()

    def set(self, phone: str, data: Dict[str, Any]) -> None:
        if not phone:
            return

        payload = json.dumps(data, default=str)
        client = self._get_redis()
        if client is not None:
            try:
                client.setex(self._redis_key(phone), self.ttl_seconds, payload)
                return
            except Exception as exc:
                print(f"[WhatsAppSessionStore] Redis set failed ({exc}); falling back to SQLite.")

        conn = get_db()
        try:
            self._ensure_sqlite_table(conn)
            now = datetime.now(timezone.utc)
            now_str = now.strftime("%Y-%m-%d %H:%M:%S")
            expires_str = (now + timedelta(seconds=self.ttl_seconds)).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                """
                INSERT INTO whatsapp_sessions (phone, data, expires_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(phone) DO UPDATE SET
                    data = excluded.data,
                    expires_at = excluded.expires_at,
                    updated_at = excluded.updated_at
                """,
                (phone, payload, expires_str, now_str),
            )
            conn.commit()
        finally:
            conn.close()

    def delete(self, phone: str) -> None:
        if not phone:
            return

        client = self._get_redis()
        if client is not None:
            try:
                client.delete(self._redis_key(phone))
            except Exception:
                pass

        conn = get_db()
        try:
            self._ensure_sqlite_table(conn)
            conn.execute("DELETE FROM whatsapp_sessions WHERE phone = ?", (phone,))
            conn.commit()
        finally:
            conn.close()


session_store = WhatsAppSessionStore()
