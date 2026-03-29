#!/usr/bin/env python3
"""
mcp_tools_server.py - MCP Server exposing all Customer Service CRM tools.

This server provides database-backed tools for customer lookup, order management,
ticket handling, refund processing, skill loading, and more.

Usage (stdio, for agent integration):
    python3 agents/mcp_tools_server.py

The agent spawns this as a subprocess and communicates via MCP protocol over stdio.
"""

import json
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

_SCRIPT_DIR = Path(__file__).resolve().parent
WORKDIR = _SCRIPT_DIR.parent
load_dotenv(WORKDIR / ".env", override=True)

DATA_DIR = WORKDIR / ".cs_data"
SKILLS_DIR = WORKDIR / "skills"
DB_PATH = DATA_DIR / "cs.db"

# ============================================================
# DATABASE LAYER
# ============================================================

_local = threading.local()


def get_db() -> sqlite3.Connection:
    if not hasattr(_local, "conn") or _local.conn is None:
        _local.conn = sqlite3.connect(str(DB_PATH), timeout=10)
        _local.conn.row_factory = sqlite3.Row
        _local.conn.execute("PRAGMA journal_mode=WAL")
        _local.conn.execute("PRAGMA foreign_keys=ON")
    return _local.conn


def close_db():
    if hasattr(_local, "conn") and _local.conn:
        _local.conn.close()
        _local.conn = None


def _row_to_dict(row: sqlite3.Row) -> dict:
    return dict(row)


def init_db():
    """Create tables, indexes, and seed realistic data."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS customers (
            id              TEXT PRIMARY KEY,
            name            TEXT NOT NULL,
            email           TEXT,
            phone           TEXT,
            address         TEXT,
            account_age_months INTEGER DEFAULT 0,
            vip             INTEGER DEFAULT 0,
            created_at      TEXT
        );

        CREATE TABLE IF NOT EXISTS orders (
            id          TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            items       TEXT NOT NULL,
            total       REAL NOT NULL,
            status      TEXT NOT NULL DEFAULT 'processing',
            date        TEXT,
            tracking    TEXT REFERENCES shipments(tracking_number),
            updated_at  TEXT
        );

        CREATE TABLE IF NOT EXISTS shipments (
            tracking_number  TEXT PRIMARY KEY,
            order_id         TEXT REFERENCES orders(id),
            carrier          TEXT,
            status           TEXT NOT NULL DEFAULT 'pending',
            eta              TEXT,
            delivered_at     TEXT,
            current_location TEXT,
            updated_at       TEXT
        );

        CREATE TABLE IF NOT EXISTS tickets (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            subject     TEXT NOT NULL,
            description TEXT,
            category    TEXT NOT NULL DEFAULT 'general',
            priority    TEXT NOT NULL DEFAULT 'normal',
            status      TEXT NOT NULL DEFAULT 'pending',
            owner       TEXT,
            created_at  TEXT,
            updated_at  TEXT,
            resolution  TEXT
        );

        CREATE TABLE IF NOT EXISTS ticket_events (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id   INTEGER NOT NULL REFERENCES tickets(id),
            event_type  TEXT NOT NULL,
            actor       TEXT,
            old_value   TEXT,
            new_value   TEXT,
            created_at  TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS promotions (
            id          TEXT PRIMARY KEY,
            code        TEXT UNIQUE NOT NULL,
            name        TEXT NOT NULL,
            discount    REAL NOT NULL,
            condition   TEXT,
            start_date  TEXT,
            end_date    TEXT,
            max_uses    INTEGER,
            used_count  INTEGER DEFAULT 0,
            active      INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS refunds (
            id          TEXT PRIMARY KEY,
            order_id    TEXT NOT NULL REFERENCES orders(id),
            amount      REAL NOT NULL,
            reason      TEXT,
            status      TEXT DEFAULT 'processed',
            created_at  TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_tickets_status_category ON tickets(status, category);
        CREATE INDEX IF NOT EXISTS idx_tickets_owner ON tickets(owner);
        CREATE INDEX IF NOT EXISTS idx_tickets_customer ON tickets(customer_id);
        CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id);
        CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
        CREATE INDEX IF NOT EXISTS idx_refunds_order ON refunds(order_id);
        CREATE INDEX IF NOT EXISTS idx_refunds_created ON refunds(created_at);
        CREATE INDEX IF NOT EXISTS idx_ticket_events_ticket ON ticket_events(ticket_id);
        CREATE INDEX IF NOT EXISTS idx_shipments_order ON shipments(order_id);
        CREATE INDEX IF NOT EXISTS idx_promotions_active ON promotions(active, start_date, end_date);
    """)
    conn.execute("PRAGMA wal_autocheckpoint=100")

    if conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.executemany(
            "INSERT INTO customers (id, name, email, phone, address, account_age_months, vip, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)", [
            ("C001", "张伟", "zhang.wei@example.com", "138-0001-0001",
             "北京市朝阳区建国路88号", 14, 0, "2025-01-15"),
            ("C002", "李明", "li.ming@example.com", "139-0002-0002",
             "上海市浦东新区陆家嘴环路100号", 2, 1, "2026-01-20"),
            ("C003", "王芳", "wang.fang@example.com", "137-0003-0003",
             "广州市天河区天河路385号", 8, 0, "2025-07-10"),
            ("C004", "陈静", "chen.jing@example.com", "136-0004-0004",
             "深圳市南山区科技园南路1号", 24, 1, "2024-03-29"),
            ("C005", "刘洋", "liu.yang@example.com", "135-0005-0005",
             "杭州市西湖区文三路90号", 1, 0, "2026-02-28"),
        ])
        conn.executemany("INSERT INTO orders (id, customer_id, items, total, status, date, tracking, updated_at) "
                         "VALUES (?,?,?,?,?,?,?,?)", [
            ("ORD-1001", "C001",
             json.dumps([{"sku": "SH-100", "name": "SmartHome Hub Pro", "qty": 1, "price": 149.99}]),
             149.99, "delivered", "2026-03-15", "SF1234567890", "2026-03-17"),
            ("ORD-1002", "C002",
             json.dumps([{"sku": "SH-200", "name": "SmartHome Camera", "qty": 2, "price": 79.99}]),
             159.98, "shipped", "2026-03-25", "YT9876543210", "2026-03-26"),
            ("ORD-1003", "C001",
             json.dumps([{"sku": "SH-300", "name": "SmartHome Sensor Kit", "qty": 1, "price": 49.99}]),
             49.99, "delivered", "2026-03-10", "SF1111111111", "2026-03-11"),
            ("ORD-1004", "C003",
             json.dumps([{"sku": "SH-100", "name": "SmartHome Hub Pro", "qty": 3, "price": 149.99}]),
             449.97, "processing", "2026-03-28", None, "2026-03-28"),
            ("ORD-1005", "C004",
             json.dumps([
                 {"sku": "SH-100", "name": "SmartHome Hub Pro", "qty": 1, "price": 149.99},
                 {"sku": "SH-200", "name": "SmartHome Camera", "qty": 1, "price": 79.99},
                 {"sku": "SH-300", "name": "SmartHome Sensor Kit", "qty": 2, "price": 49.99},
             ]),
             329.96, "delivered", "2026-03-01", "SF2222222222", "2026-03-05"),
            ("ORD-1006", "C004",
             json.dumps([{"sku": "SH-200", "name": "SmartHome Camera", "qty": 4, "price": 79.99}]),
             319.96, "shipped", "2026-03-27", "ZT3333333333", "2026-03-27"),
            ("ORD-1007", "C005",
             json.dumps([{"sku": "SH-300", "name": "SmartHome Sensor Kit", "qty": 1, "price": 49.99}]),
             49.99, "processing", "2026-03-29", None, "2026-03-29"),
        ])
        conn.executemany(
            "INSERT INTO shipments (tracking_number, order_id, carrier, status, eta, delivered_at, current_location, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?)", [
            ("SF1234567890", "ORD-1001", "顺丰", "delivered", "2026-03-18", "2026-03-17", None, "2026-03-17"),
            ("YT9876543210", "ORD-1002", "圆通", "in_transit", "2026-03-30", None, "上海转运中心", "2026-03-28"),
            ("SF1111111111", "ORD-1003", "顺丰", "delivered", "2026-03-12", "2026-03-11", None, "2026-03-11"),
            ("SF2222222222", "ORD-1005", "顺丰", "delivered", "2026-03-06", "2026-03-05", None, "2026-03-05"),
            ("ZT3333333333", "ORD-1006", "中通", "in_transit", "2026-03-31", None, "深圳分拣中心", "2026-03-28"),
        ])
        conn.executemany(
            "INSERT INTO promotions (id, code, name, discount, condition, start_date, end_date, max_uses, used_count, active) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)", [
            ("PR-001", "WELCOME10", "新客首单折扣", 0.10,
             "new_customer: 账户注册不超过3个月", "2026-01-01", "2026-12-31", 500, 127, 1),
            ("PR-002", "SPRING20", "春季满300减20%", 0.20,
             "order_total>=300", "2026-03-20", "2026-04-15", None, 43, 1),
            ("PR-003", "VIPFREE", "VIP包邮", 0,
             "vip_only: 仅限VIP会员", "2026-01-01", "2026-12-31", None, 89, 1),
            ("PR-004", "BUNDLE15", "全屋套装立减15%", 0.15,
             "cart_contains>=3_different_skus", "2026-03-01", "2026-04-30", 200, 31, 1),
            ("PR-005", "CAMERA2ND", "第二台摄像头半价", 0.50,
             "second_SH-200_in_cart", "2026-03-15", "2026-04-15", 100, 8, 1),
        ])
        conn.executemany(
            "INSERT INTO refunds (id, order_id, amount, reason, status, created_at) VALUES (?,?,?,?,?,?)", [
            ("RF-history01", "ORD-1003", 49.99,
             "Sensor pairing failure, customer unable to resolve", "processed", "2026-03-20 10:30:00"),
        ])
        conn.commit()
        conn.execute("PRAGMA foreign_keys=ON")


# ============================================================
# SKILL LOADER
# ============================================================

class _SkillStore:
    def __init__(self):
        self.skills: dict[str, dict] = {}
        if SKILLS_DIR.exists():
            for f in sorted(SKILLS_DIR.rglob("SKILL.md")):
                text = f.read_text()
                match = re.match(r"^---\n(.*?)\n---\n(.*)", text, re.DOTALL)
                meta, body = {}, text
                if match:
                    for line in match.group(1).strip().splitlines():
                        if ":" in line:
                            k, v = line.split(":", 1)
                            meta[k.strip()] = v.strip()
                    body = match.group(2).strip()
                name = meta.get("name", f.parent.name)
                self.skills[name] = {"meta": meta, "body": body}

    def descriptions(self) -> str:
        if not self.skills:
            return "(no skills)"
        return "\n".join(f"  - {n}: {s['meta'].get('description', '-')}"
                         for n, s in self.skills.items())

_skills = _SkillStore()


# ============================================================
# MCP SERVER + TOOL DEFINITIONS
# ============================================================

mcp = FastMCP("customer-service-tools")


# ── CRM Tools ────────────────────────────────────────────────

@mcp.tool()
def query_customer(customer_id: str) -> str:
    """Look up customer profile by ID. Returns name, email, phone, address,
    VIP status, total orders, and refund count in the last 90 days."""
    conn = get_db()
    row = conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
    if not row:
        return f"Error: Customer {customer_id} not found"
    d = _row_to_dict(row)
    d["vip"] = bool(d["vip"])
    refund_90d = conn.execute(
        "SELECT COUNT(*) FROM refunds r JOIN orders o ON r.order_id=o.id "
        "WHERE o.customer_id=? AND r.created_at >= date('now', '-90 days')",
        (customer_id,),
    ).fetchone()[0]
    d["refund_count_90d"] = refund_90d
    order_count = conn.execute(
        "SELECT COUNT(*) FROM orders WHERE customer_id=?", (customer_id,),
    ).fetchone()[0]
    d["total_orders"] = order_count
    return json.dumps(d, ensure_ascii=False, indent=2)


@mcp.tool()
def query_order(order_id: str) -> str:
    """Look up order details by ID. Returns items, total, status, date, tracking."""
    row = get_db().execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        return f"Error: Order {order_id} not found"
    d = _row_to_dict(row)
    d["items"] = json.loads(d["items"])
    return json.dumps(d, ensure_ascii=False, indent=2)


@mcp.tool()
def track_shipment(tracking_number: str) -> str:
    """Track a shipment by tracking number. Returns carrier, status, ETA, location."""
    row = get_db().execute("SELECT * FROM shipments WHERE tracking_number=?", (tracking_number,)).fetchone()
    if not row:
        return f"Error: Tracking {tracking_number} not found"
    return json.dumps(_row_to_dict(row), ensure_ascii=False, indent=2)


@mcp.tool()
def query_promotions() -> str:
    """List all currently active promotions and discount codes."""
    today = time.strftime("%Y-%m-%d")
    rows = get_db().execute(
        "SELECT * FROM promotions WHERE active=1 AND start_date<=? AND end_date>=?",
        (today, today),
    ).fetchall()
    if not rows:
        return "No active promotions."
    return json.dumps([_row_to_dict(r) for r in rows], ensure_ascii=False, indent=2)


@mcp.tool()
def process_refund(order_id: str, amount: float, reason: str) -> str:
    """Process a refund for an order. Updates order status and creates refund record."""
    conn = get_db()
    row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not row:
        return f"Error: Order {order_id} not found"
    if amount > row["total"]:
        return f"Error: Refund amount ${amount} exceeds order total ${row['total']}"
    refund_id = f"RF-{uuid.uuid4().hex[:8]}"
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        conn.execute("BEGIN")
        conn.execute(
            "INSERT INTO refunds VALUES (?,?,?,?,?,?)",
            (refund_id, order_id, amount, reason, "processed", now),
        )
        new_status = "refunded" if amount >= row["total"] else "partially_refunded"
        conn.execute("UPDATE orders SET status=?, updated_at=? WHERE id=?", (new_status, now, order_id))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return json.dumps({
        "refund_id": refund_id, "order_id": order_id, "amount": amount,
        "status": "processed", "reason": reason,
        "order_status": new_status,
        "message": f"Refund of ${amount:.2f} processed for order {order_id}",
    }, indent=2)


# ── Ticket Tools ─────────────────────────────────────────────

def _log_ticket_event(conn, ticket_id: int, event_type: str,
                      actor: str | None = None, old_value: str | None = None,
                      new_value: str | None = None):
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT INTO ticket_events (ticket_id, event_type, actor, old_value, new_value, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (ticket_id, event_type, actor, old_value, new_value, now),
    )


@mcp.tool()
def ticket_create(customer_id: str, subject: str, description: str,
                  category: str = "general", priority: str = "normal") -> str:
    """Create a new support ticket. Returns the created ticket as JSON."""
    conn = get_db()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    cur = conn.execute(
        "INSERT INTO tickets (customer_id, subject, description, category, priority, status, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (customer_id, subject, description, category, priority, "pending", now, now),
    )
    tid = cur.lastrowid
    _log_ticket_event(conn, tid, "created", actor="system", new_value="pending")
    conn.commit()
    return ticket_get(tid)


@mcp.tool()
def ticket_get(ticket_id: int) -> str:
    """Get ticket details by ID."""
    row = get_db().execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
    if not row:
        return f"Error: Ticket #{ticket_id} not found"
    return json.dumps(_row_to_dict(row), ensure_ascii=False, indent=2)


@mcp.tool()
def ticket_update(ticket_id: int, status: str | None = None,
                  resolution: str | None = None, category: str | None = None,
                  actor: str | None = None) -> str:
    """Update ticket fields (status, resolution, category)."""
    conn = get_db()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    old_row = conn.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
    if not old_row:
        return f"Error: Ticket #{ticket_id} not found"
    updates, params = ["updated_at=?"], [now]
    if status:
        updates.append("status=?"); params.append(status)
        _log_ticket_event(conn, ticket_id, "status_change", actor, old_row["status"], status)
    if resolution:
        updates.append("resolution=?"); params.append(resolution)
        _log_ticket_event(conn, ticket_id, "resolution_set", actor, None, resolution)
    if category:
        updates.append("category=?"); params.append(category)
        _log_ticket_event(conn, ticket_id, "category_change", actor, old_row["category"], category)
    params.append(ticket_id)
    conn.execute(f"UPDATE tickets SET {','.join(updates)} WHERE id=?", params)
    conn.commit()
    return ticket_get(ticket_id)


@mcp.tool()
def ticket_list(category: str | None = None, status: str | None = None) -> str:
    """List tickets, optionally filtered by category and/or status."""
    sql = "SELECT * FROM tickets WHERE 1=1"
    params: list = []
    if category:
        sql += " AND category=?"; params.append(category)
    if status:
        sql += " AND status=?"; params.append(status)
    sql += " ORDER BY id"
    rows = get_db().execute(sql, params).fetchall()
    if not rows:
        return "No tickets found."
    lines = []
    for t in rows:
        marker = {"pending": "[ ]", "in_progress": "[>]", "resolved": "[x]",
                   "escalated": "[!]", "closed": "[-]"}.get(t["status"], "[?]")
        owner = f" @{t['owner']}" if t["owner"] else ""
        lines.append(f"{marker} #{t['id']} [{t['category']}] {t['subject']}{owner}")
    return "\n".join(lines)


@mcp.tool()
def ticket_claim(ticket_id: int, owner: str) -> str:
    """Atomically claim a pending ticket. Fails if already claimed by another agent."""
    conn = get_db()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    result = conn.execute(
        "UPDATE tickets SET owner=?, status='in_progress', updated_at=? "
        "WHERE id=? AND (owner IS NULL OR owner=?)",
        (owner, now, ticket_id, owner),
    )
    if result.rowcount == 0:
        row = conn.execute("SELECT owner FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if not row:
            return f"Error: Ticket #{ticket_id} not found"
        return f"Error: Ticket #{ticket_id} already claimed by {row['owner']}"
    _log_ticket_event(conn, ticket_id, "claimed", actor=owner,
                      old_value="pending", new_value="in_progress")
    conn.commit()
    return f"Ticket #{ticket_id} claimed by {owner}"


@mcp.tool()
def ticket_find_unclaimed(category: str | None = None) -> str:
    """Find pending tickets with no owner. Returns JSON array."""
    sql = "SELECT * FROM tickets WHERE status='pending' AND owner IS NULL"
    params: list = []
    if category:
        sql += " AND category=?"; params.append(category)
    sql += " ORDER BY id"
    rows = get_db().execute(sql, params).fetchall()
    return json.dumps([_row_to_dict(r) for r in rows], ensure_ascii=False, indent=2)


@mcp.tool()
def ticket_release(ticket_id: int, owner: str) -> str:
    """Release a ticket back to pending status so another agent can claim it."""
    conn = get_db()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "UPDATE tickets SET status='pending', owner=NULL, updated_at=? WHERE id=? AND owner=?",
        (now, ticket_id, owner),
    )
    conn.commit()
    return f"Ticket #{ticket_id} released back to pending"


@mcp.tool()
def ticket_get_history(ticket_id: int) -> str:
    """Get the full event history for a ticket (audit trail)."""
    rows = get_db().execute(
        "SELECT * FROM ticket_events WHERE ticket_id=? ORDER BY created_at", (ticket_id,)
    ).fetchall()
    return json.dumps([_row_to_dict(r) for r in rows], ensure_ascii=False, indent=2)


# ── Action Tools ─────────────────────────────────────────────

@mcp.tool()
def send_customer_reply(ticket_id: int, message: str) -> str:
    """Send a reply message to the customer on a specific ticket."""
    return f"[Reply sent to customer on ticket #{ticket_id}]: {message[:200]}"


@mcp.tool()
def escalate_ticket(ticket_id: int, reason: str, summary: str) -> str:
    """Escalate a ticket to a human supervisor. Sets status to escalated."""
    conn = get_db()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "UPDATE tickets SET status='escalated', updated_at=? WHERE id=?", (now, ticket_id)
    )
    _log_ticket_event(conn, ticket_id, "escalated", "system", None, reason)
    conn.commit()
    return json.dumps({
        "escalation_id": f"ESC-{uuid.uuid4().hex[:8]}",
        "ticket_id": ticket_id, "level": "L3-human",
        "reason": reason, "summary": summary,
        "status": "escalated",
        "message": "Routed to human supervisor. SLA: 30 minutes.",
    }, indent=2)


@mcp.tool()
def wait_for_ticket(ticket_id: int, timeout: int = 120) -> str:
    """Poll a ticket until it reaches resolved/escalated/closed, or timeout.
    Blocks for up to `timeout` seconds. Used by Lead Agent after routing."""
    start = time.time()
    last_status = None
    while time.time() - start < timeout:
        row = get_db().execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if not row:
            return f"Error: Ticket #{ticket_id} not found"
        status = row["status"]
        if status != last_status:
            last_status = status
        if status in ("resolved", "escalated", "closed"):
            d = _row_to_dict(row)
            refund = get_db().execute(
                "SELECT * FROM refunds WHERE order_id IN "
                "(SELECT id FROM orders WHERE customer_id=?) ORDER BY created_at DESC LIMIT 1",
                (row["customer_id"],),
            ).fetchone()
            if refund:
                d["latest_refund"] = _row_to_dict(refund)
            return json.dumps(d, ensure_ascii=False, indent=2)
        time.sleep(3)
    return json.dumps({"ticket_id": ticket_id, "status": last_status,
                        "error": f"Timeout after {timeout}s"}, ensure_ascii=False)


# ── Knowledge Tools ──────────────────────────────────────────

@mcp.tool()
def load_skill(name: str) -> str:
    """Load domain knowledge by skill name (e.g. 'refund-policy', 'presale')."""
    s = _skills.skills.get(name)
    if not s:
        return f"Error: Unknown skill '{name}'. Available: {', '.join(_skills.skills.keys())}"
    return f"<skill name=\"{name}\">\n{s['body']}\n</skill>"


@mcp.tool()
def list_skills() -> str:
    """List all available knowledge skills and their descriptions."""
    return _skills.descriptions()


# ============================================================
# ENTRY POINT
# ============================================================

init_db()

if __name__ == "__main__":
    mcp.run()
