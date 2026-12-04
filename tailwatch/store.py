"""SQLite memory: which pools were screened, what the agent said, and how that call aged."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    pool TEXT PRIMARY KEY,
    symbol TEXT,
    token TEXT,
    verdict TEXT,
    called_at REAL,
    price_usd REAL,
    reserve_usd REAL,
    screen_json TEXT
);
CREATE TABLE IF NOT EXISTS grades (
    pool TEXT PRIMARY KEY REFERENCES calls(pool),
    graded_at REAL,
    hours REAL,
    price_usd REAL,
    reserve_usd REAL,
    price_change_pct REAL,
    reserve_change_pct REAL,
    collapsed INTEGER,
    note TEXT
);
"""

# A pool "collapsed" if its liquidity or its price fell this far after the call.
COLLAPSE_DROP_PCT = 80.0


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def seen(self, pool: str) -> bool:
        return self.db.execute("SELECT 1 FROM calls WHERE pool = ?", (pool,)).fetchone() is not None

    def record(self, screen: dict) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO calls VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (screen["pool"], screen["symbol"], screen["token"], screen["verdict"], time.time(),
             screen["price_usd"], screen["reserve_usd"], json.dumps(screen)),
        )
        self.db.commit()

    def due_for_grading(self, hours: float, limit: int = 30) -> list[sqlite3.Row]:
        self.db.row_factory = sqlite3.Row
        rows = self.db.execute(
            "SELECT c.* FROM calls c LEFT JOIN grades g ON g.pool = c.pool "
            "WHERE g.pool IS NULL AND c.called_at <= ? ORDER BY c.called_at LIMIT ?",
            (time.time() - hours * 3600, limit),
        ).fetchall()
        self.db.row_factory = None
        return rows

    def grade(self, call: sqlite3.Row, price: float | None, reserve: float | None) -> dict:
        hours = (time.time() - call["called_at"]) / 3600
        if price is None or reserve is None:
            pc = rc = -100.0
            collapsed, note = 1, "pool no longer returned by CoinGecko"
        else:
            pc = (price / call["price_usd"] - 1) * 100 if call["price_usd"] else 0.0
            rc = (reserve / call["reserve_usd"] - 1) * 100 if call["reserve_usd"] else 0.0
            collapsed = int(pc <= -COLLAPSE_DROP_PCT or rc <= -COLLAPSE_DROP_PCT)
            note = ""
        self.db.execute(
            "INSERT OR REPLACE INTO grades VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (call["pool"], time.time(), hours, price, reserve, pc, rc, collapsed, note),
        )
        self.db.commit()
        return {"pool": call["pool"], "symbol": call["symbol"], "verdict": call["verdict"], "hours": hours,
                "price_change_pct": pc, "reserve_change_pct": rc, "collapsed": bool(collapsed), "note": note}

    def track_record(self) -> dict:
        """How often pools collapsed, split by the verdict the agent gave before it knew."""
        rows = self.db.execute(
            "SELECT c.verdict, COUNT(*), SUM(g.collapsed) FROM calls c JOIN grades g ON g.pool = c.pool GROUP BY c.verdict"
        ).fetchall()
        by_verdict = {v: {"graded": n, "collapsed": int(c or 0)} for v, n, c in rows}
        total = sum(v["graded"] for v in by_verdict.values())
        pending = self.db.execute(
            "SELECT COUNT(*) FROM calls c LEFT JOIN grades g ON g.pool = c.pool WHERE g.pool IS NULL"
        ).fetchone()[0]
        return {"graded": total, "pending": pending, "by_verdict": by_verdict}
