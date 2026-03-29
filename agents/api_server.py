#!/usr/bin/env python3
"""
api_server.py - FastAPI wrapper for the Customer Service Multi-Agent System.

Exposes REST endpoints for tickets, customers, orders, team status,
and an SSE endpoint for streaming Lead Agent chat responses.

The API server imports database functions directly from mcp_tools_server.py
(as a Python module), while the Agent uses them via MCP protocol.

Usage:
    python3 agents/api_server.py
    # or: uvicorn agents.api_server:app --host 0.0.0.0 --port 8000 --reload
"""

import json
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.mcp_tools_server import (
    init_db, get_db, _row_to_dict,
    query_customer, query_order, track_shipment, query_promotions,
)
from agents.customer_service_agent import ServiceContext

ctx: ServiceContext = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global ctx
    init_db()
    ctx = ServiceContext()
    yield
    ctx.close()


app = FastAPI(title="Customer Service Agent API", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Request / Response models ──────────────────────────────

class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"

class TicketUpdateRequest(BaseModel):
    status: str | None = None
    resolution: str | None = None
    category: str | None = None


# ── Session management (per-session chat history) ──────────

_sessions: dict[str, list] = {}
_session_lock = threading.Lock()

def _get_session(sid: str) -> list:
    with _session_lock:
        if sid not in _sessions:
            _sessions[sid] = []
        return _sessions[sid]


# ── Chat endpoint (SSE streaming) ─────────────────────────

@app.post("/api/chat")
async def chat(req: ChatRequest):
    history = _get_session(req.session_id)
    history.append({"role": "user", "content": req.message})

    events = []

    def _run():
        ctx.lead_agent_loop(history)
        text = ctx.extract_text_response(history)
        events.append(text)

    thread = threading.Thread(target=_run)
    thread.start()
    thread.join(timeout=180)

    if not events:
        raise HTTPException(status_code=504, detail="Agent timeout")

    return {"response": events[0], "session_id": req.session_id}


@app.get("/api/chat/stream")
async def chat_stream(message: str = Query(...), session_id: str = Query("default")):
    """SSE endpoint: streams intermediate heartbeats then final response."""
    history = _get_session(session_id)
    history.append({"role": "user", "content": message})

    import asyncio
    result_holder = []

    def _run():
        ctx.lead_agent_loop(history)
        result_holder.append(ctx.extract_text_response(history))

    async def event_generator():
        thread = threading.Thread(target=_run)
        thread.start()

        while thread.is_alive():
            yield {"event": "heartbeat", "data": "processing"}
            await asyncio.sleep(1)

        thread.join()
        text = result_holder[0] if result_holder else "No response"
        yield {"event": "message", "data": json.dumps({"response": text}, ensure_ascii=False)}
        yield {"event": "done", "data": ""}

    return EventSourceResponse(event_generator())


# ── Ticket endpoints ───────────────────────────────────────

@app.get("/api/tickets")
def list_tickets(category: str | None = None, status: str | None = None):
    conn = get_db()
    sql = "SELECT * FROM tickets WHERE 1=1"
    params = []
    if category:
        sql += " AND category=?"; params.append(category)
    if status:
        sql += " AND status=?"; params.append(status)
    sql += " ORDER BY id DESC"
    rows = conn.execute(sql, params).fetchall()
    return [_row_to_dict(r) for r in rows]


@app.get("/api/tickets/{ticket_id}")
def get_ticket(ticket_id: int):
    row = get_db().execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Ticket #{ticket_id} not found")
    return _row_to_dict(row)


@app.get("/api/tickets/{ticket_id}/events")
def get_ticket_events(ticket_id: int):
    row = get_db().execute("SELECT id FROM tickets WHERE id=?", (ticket_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Ticket #{ticket_id} not found")
    rows = get_db().execute(
        "SELECT * FROM ticket_events WHERE ticket_id=? ORDER BY created_at", (ticket_id,)
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


@app.patch("/api/tickets/{ticket_id}")
def update_ticket(ticket_id: int, req: TicketUpdateRequest):
    from agents.mcp_tools_server import ticket_update
    try:
        result = ticket_update(ticket_id, req.status, req.resolution, req.category, actor="api_user")
        return json.loads(result)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# ── Team endpoints ─────────────────────────────────────────

@app.get("/api/team")
def list_team():
    return {
        "members": [
            {"name": name, **info}
            for name, info in ctx.team.members.items()
        ]
    }


# ── CRM data endpoints ────────────────────────────────────

@app.get("/api/customers")
def list_customers():
    rows = get_db().execute("SELECT * FROM customers ORDER BY id").fetchall()
    return [_row_to_dict(r) for r in rows]


@app.get("/api/customers/{customer_id}")
def get_customer(customer_id: str):
    result = query_customer(customer_id)
    if result.startswith("Error"):
        raise HTTPException(status_code=404, detail=result)
    return json.loads(result)


@app.get("/api/orders/{order_id}")
def get_order(order_id: str):
    result = query_order(order_id)
    if result.startswith("Error"):
        raise HTTPException(status_code=404, detail=result)
    return json.loads(result)


@app.get("/api/orders")
def list_orders(customer_id: str | None = None):
    conn = get_db()
    if customer_id:
        rows = conn.execute("SELECT * FROM orders WHERE customer_id=? ORDER BY date DESC", (customer_id,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM orders ORDER BY date DESC").fetchall()
    results = []
    for r in rows:
        d = _row_to_dict(r)
        d["items"] = json.loads(d["items"])
        results.append(d)
    return results


@app.get("/api/shipments/{tracking_number}")
def get_shipment(tracking_number: str):
    result = track_shipment(tracking_number)
    if result.startswith("Error"):
        raise HTTPException(status_code=404, detail=result)
    return json.loads(result)


@app.get("/api/promotions")
def list_promotions():
    result = query_promotions()
    if result == "No active promotions.":
        return []
    return json.loads(result)


@app.get("/api/refunds")
def list_refunds(order_id: str | None = None):
    conn = get_db()
    if order_id:
        rows = conn.execute("SELECT * FROM refunds WHERE order_id=? ORDER BY created_at DESC", (order_id,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM refunds ORDER BY created_at DESC").fetchall()
    return [_row_to_dict(r) for r in rows]


# ── Stats / Dashboard ─────────────────────────────────────

@app.get("/api/stats")
def stats():
    conn = get_db()
    tickets = conn.execute(
        "SELECT status, COUNT(*) as cnt FROM tickets GROUP BY status"
    ).fetchall()
    ticket_stats = {r["status"]: r["cnt"] for r in tickets}
    order_stats_rows = conn.execute(
        "SELECT status, COUNT(*) as cnt FROM orders GROUP BY status"
    ).fetchall()
    order_stats = {r["status"]: r["cnt"] for r in order_stats_rows}
    refund_total = conn.execute("SELECT COALESCE(SUM(amount),0) as total FROM refunds").fetchone()["total"]
    customer_count = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
    return {
        "customers": customer_count,
        "tickets": ticket_stats,
        "orders": order_stats,
        "refund_total": refund_total,
        "team_size": len(ctx.team.members) if ctx else 0,
    }


# ── Health check ───────────────────────────────────────────

@app.get("/api/health")
def health():
    return {"status": "ok", "team_size": len(ctx.team.members) if ctx else 0}


# ── Static files (serve workstation UI) ───────────────────

import pathlib
_workstation_dir = pathlib.Path(__file__).parent.parent / "workstation"
if _workstation_dir.exists():
    app.mount("/", StaticFiles(directory=str(_workstation_dir), html=True), name="workstation")


# ── Main ──────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("agents.api_server:app", host="0.0.0.0", port=8000, reload=False)
