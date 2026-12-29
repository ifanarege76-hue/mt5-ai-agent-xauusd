"""SQLite persistence layer for signals, paper positions, trades, and runtime settings."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_day_key(ts: int | None = None) -> str:
    dt = datetime.fromtimestamp(ts, tz=timezone.utc) if ts else datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%d")


class AgentStorage:
    """Thread-safe SQLite store for the MT5 Android AI agent."""

    def __init__(self, db_path: Path, initial_balance: float = 1000.0):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema(initial_balance)

    def _init_schema(self, initial_balance: float) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    data_source TEXT NOT NULL,
                    ai_source TEXT NOT NULL,
                    action TEXT NOT NULL,
                    entry REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    take_profit REAL NOT NULL,
                    rr_ratio REAL NOT NULL,
                    confidence REAL NOT NULL,
                    suggested_lot REAL NOT NULL,
                    risk_approved INTEGER NOT NULL,
                    risk_reason TEXT NOT NULL,
                    reasoning TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'NEW',
                    snapshot_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS positions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    opened_at INTEGER NOT NULL,
                    closed_at INTEGER,
                    signal_id INTEGER,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    lot REAL NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    take_profit REAL NOT NULL,
                    close_price REAL,
                    pnl_usd REAL NOT NULL DEFAULT 0.0,
                    status TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    external_id TEXT,
                    close_reason TEXT
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at INTEGER NOT NULL,
                    level TEXT NOT NULL,
                    message TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO kv_settings (key, value) VALUES ('paper_balance', ?)",
                (json.dumps(round(initial_balance, 2)),),
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO kv_settings (key, value) VALUES ('kill_switch', ?)",
                (json.dumps(False),),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv_settings WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        return json.loads(row["value"])

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO kv_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )
            self._conn.commit()

    def get_all_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM kv_settings").fetchall()
        return {row["key"]: json.loads(row["value"]) for row in rows}

    def log_event(self, level: str, message: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO events (created_at, level, message) VALUES (?, ?, ?)",
                (int(time.time()), level.upper(), message),
            )
            self._conn.commit()

    def list_events(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def save_signal(self, record: dict[str, Any]) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO signals (
                    created_at, symbol, timeframe, data_source, ai_source,
                    action, entry, stop_loss, take_profit, rr_ratio,
                    confidence, suggested_lot, risk_approved, risk_reason,
                    reasoning, status, snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(record.get("created_at", time.time())),
                    record["symbol"],
                    record["timeframe"],
                    record["data_source"],
                    record["ai_source"],
                    record["action"],
                    float(record["entry"]),
                    float(record["stop_loss"]),
                    float(record["take_profit"]),
                    float(record["rr_ratio"]),
                    float(record["confidence"]),
                    float(record["suggested_lot"]),
                    1 if record["risk_approved"] else 0,
                    record["risk_reason"],
                    record["reasoning"],
                    record.get("status", "NEW"),
                    json.dumps(record.get("snapshot", {})),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_signal(self, signal_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM signals WHERE id = ?", (signal_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["risk_approved"] = bool(item["risk_approved"])
        item["snapshot"] = json.loads(item.pop("snapshot_json"))
        return item

    def update_signal_status(self, signal_id: int, status: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE signals SET status = ? WHERE id = ?", (status, signal_id))
            self._conn.commit()

    def list_signals(self, limit: int = 25) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, created_at, symbol, timeframe, data_source, ai_source, "
                "action, entry, stop_loss, take_profit, rr_ratio, confidence, "
                "suggested_lot, risk_approved, risk_reason, reasoning, status "
                "FROM signals ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["risk_approved"] = bool(item["risk_approved"])
            items.append(item)
        return items

    def open_position(self, pos: dict[str, Any]) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO positions (
                    opened_at, signal_id, symbol, timeframe, direction, lot,
                    entry_price, stop_loss, take_profit, pnl_usd, status, mode, external_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, 'OPEN', ?, ?)
                """,
                (
                    int(pos.get("opened_at", time.time())),
                    pos.get("signal_id"),
                    pos["symbol"],
                    pos["timeframe"],
                    pos["direction"],
                    float(pos["lot"]),
                    float(pos["entry_price"]),
                    float(pos["stop_loss"]),
                    float(pos["take_profit"]),
                    pos["mode"],
                    pos.get("external_id"),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_open_positions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM positions WHERE status = 'OPEN' ORDER BY id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_closed_positions(self, limit: int = 40) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM positions WHERE status = 'CLOSED' ORDER BY closed_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_position(self, position_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM positions WHERE id = ?", (position_id,)).fetchone()
        return dict(row) if row else None

    def close_position(self, position_id: int, close_price: float, pnl_usd: float, reason: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE positions
                SET closed_at = ?, close_price = ?, pnl_usd = ?, status = 'CLOSED', close_reason = ?
                WHERE id = ? AND status = 'OPEN'
                """,
                (int(time.time()), round(close_price, 2), round(pnl_usd, 2), reason, position_id),
            )
            self._conn.commit()

    def last_trade_time(self) -> int | None:
        with self._lock:
            row = self._conn.execute("SELECT MAX(opened_at) AS t FROM positions").fetchone()
        return int(row["t"]) if row and row["t"] is not None else None

    def daily_realized_pnl(self, ts: int | None = None) -> float:
        day_key = _utc_day_key(ts)
        with self._lock:
            rows = self._conn.execute(
                "SELECT closed_at, pnl_usd FROM positions WHERE status = 'CLOSED' AND closed_at IS NOT NULL"
            ).fetchall()
        return round(
            sum(float(r["pnl_usd"]) for r in rows if _utc_day_key(int(r["closed_at"])) == day_key),
            2,
        )

    def performance_stats(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT pnl_usd FROM positions WHERE status = 'CLOSED'"
            ).fetchall()
        total = len(rows)
        if total == 0:
            return {"total_trades": 0, "wins": 0, "losses": 0, "win_rate": 0.0, "total_pnl": 0.0}
        wins = sum(1 for r in rows if float(r["pnl_usd"]) > 0)
        losses = total - wins
        total_pnl = round(sum(float(r["pnl_usd"]) for r in rows), 2)
        return {
            "total_trades": total,
            "wins": wins,
            "losses": losses,
            "win_rate": round((wins / total) * 100.0, 1),
            "total_pnl": total_pnl,
        }
