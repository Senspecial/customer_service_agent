#!/usr/bin/env python3
"""
customer_service_agent.py - Multi-Agent Customer Service System (MCP Edition)

All CRM / ticket / knowledge tools are served by mcp_tools_server.py via MCP protocol.
This file contains only the agent orchestration logic:
  - McpToolClient: sync wrapper for MCP client (subprocess + stdio)
  - MessageBus: inter-agent async messaging (in-process queue)
  - Context compression: microcompact + auto_compact
  - SpecialistTeam: persistent specialist loops with auto-claim
  - ServiceContext: top-level coordinator with Lead Agent loop

Architecture:
    ┌──────────────────────────────────────────────────────┐
    │                  Agent Process                        │
    │  Lead Agent ──┬──> McpToolClient ──stdio──> MCP Server│
    │               │    (tools: CRM, tickets, skills)     │
    │  Specialist 1 ┼──> McpToolClient ──stdio──> MCP Server│
    │  Specialist 2 ┘                                      │
    │                                                      │
    │  MessageBus (in-memory Queue, agent-internal)        │
    └──────────────────────────────────────────────────────┘
"""

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from queue import Queue

from anthropic import Anthropic
from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv(override=True)
if os.getenv("ANTHROPIC_BASE_URL"):
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

WORKDIR = Path.cwd()
client = Anthropic(base_url=os.getenv("ANTHROPIC_BASE_URL"))
MODEL = os.environ["MODEL_ID"]

DATA_DIR = WORKDIR / ".cs_data"
INBOX_DIR = DATA_DIR / "inbox"
MCP_SERVER_SCRIPT = str(Path(__file__).resolve().parent / "mcp_tools_server.py")
POLL_INTERVAL = 5
IDLE_TIMEOUT = 60


# ============================================================
# MCP CLIENT  (sync wrapper over async MCP stdio transport)
# ============================================================

class McpToolClient:
    """Synchronous MCP client that spawns the tools server as a subprocess.

    Each instance creates its own subprocess + event loop thread, providing
    an isolated connection. Thread-safe: multiple caller threads can share
    one instance via the internal lock.
    """

    def __init__(self, server_script: str = MCP_SERVER_SCRIPT):
        self._server_script = server_script
        self._loop = asyncio.new_event_loop()
        self._session: ClientSession | None = None
        self._tools: list = []
        self._ready = threading.Event()
        self._shutdown_event: asyncio.Event | None = None
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=30):
            raise RuntimeError("MCP tools server failed to start within 30s")

    def _run_loop(self):
        self._loop.run_until_complete(self._connect())

    async def _connect(self):
        self._shutdown_event = asyncio.Event()
        params = StdioServerParameters(
            command="python3",
            args=[self._server_script],
            env={**os.environ},
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                self._session = session
                result = await session.list_tools()
                self._tools = result.tools
                self._ready.set()
                await self._shutdown_event.wait()

    def list_tools(self) -> list[dict]:
        """Return all tools in Anthropic API format."""
        return [
            {
                "name": t.name,
                "description": t.description or "",
                "input_schema": t.inputSchema,
            }
            for t in self._tools
        ]

    def get_tools(self, names: set[str]) -> list[dict]:
        """Return a filtered subset of tools in Anthropic API format."""
        return [t for t in self.list_tools() if t["name"] in names]

    def call_tool(self, name: str, arguments: dict) -> str:
        """Call an MCP tool synchronously. Returns the text result."""
        future = asyncio.run_coroutine_threadsafe(
            self._session.call_tool(name, arguments=arguments),
            self._loop,
        )
        result = future.result(timeout=180)
        texts = [c.text for c in result.content if hasattr(c, "text")]
        return "\n".join(texts) if texts else ""

    def close(self):
        if self._shutdown_event and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._shutdown_event.set)
            self._thread.join(timeout=10)


# ============================================================
# MESSAGE BUS  (agent-internal, in-memory queues + audit log)
# ============================================================

class MessageBus:
    def __init__(self):
        INBOX_DIR.mkdir(parents=True, exist_ok=True)
        self._queues: dict[str, Queue] = {}
        self._lock = threading.Lock()

    def _get_queue(self, name: str) -> Queue:
        with self._lock:
            if name not in self._queues:
                self._queues[name] = Queue()
            return self._queues[name]

    def send(self, sender: str, to: str, content: str,
             msg_type: str = "message", extra: dict = None) -> str:
        msg = {"type": msg_type, "from": sender, "content": content,
               "timestamp": time.time()}
        if extra:
            msg.update(extra)
        self._get_queue(to).put(msg)
        with open(INBOX_DIR / f"{to}.audit.jsonl", "a") as f:
            f.write(json.dumps(msg, ensure_ascii=False) + "\n")
        return f"Sent {msg_type} to {to}"

    def read_inbox(self, name: str) -> list:
        q = self._get_queue(name)
        msgs = []
        while not q.empty():
            try:
                msgs.append(q.get_nowait())
            except Exception:
                break
        return msgs

    def wait_for_message(self, name: str, timeout: float = None):
        try:
            return self._get_queue(name).get(timeout=timeout)
        except Exception:
            return None

    def broadcast(self, sender: str, content: str, names: list) -> str:
        count = 0
        for n in names:
            if n != sender:
                self.send(sender, n, content, "broadcast")
                count += 1
        return f"Broadcast to {count} teammates"


# ============================================================
# CONTEXT COMPRESSION  (s06: three-layer pipeline)
# ============================================================

TOKEN_THRESHOLD = 80000

def estimate_tokens(messages: list) -> int:
    return len(json.dumps(messages, default=str, ensure_ascii=False)) // 4

def microcompact(messages: list):
    tool_results = []
    for msg in messages:
        if msg["role"] == "user" and isinstance(msg.get("content"), list):
            for part in msg["content"]:
                if isinstance(part, dict) and part.get("type") == "tool_result":
                    tool_results.append(part)
    if len(tool_results) <= 3:
        return
    for part in tool_results[:-3]:
        if isinstance(part.get("content"), str) and len(part["content"]) > 100:
            part["content"] = "[cleared]"

def auto_compact(messages: list) -> list:
    conv_text = json.dumps(messages, default=str, ensure_ascii=False)[:80000]
    resp = client.messages.create(
        model=MODEL,
        messages=[{"role": "user", "content":
                   "Summarize this customer service session for continuity. "
                   "Preserve: ticket IDs, customer IDs, resolution status, pending actions.\n\n"
                   + conv_text}],
        max_tokens=2000,
    )
    summary = resp.content[0].text
    return [
        {"role": "user", "content": f"[Session compressed]\n{summary}"},
        {"role": "assistant", "content": "Understood. Continuing with context."},
    ]


# ============================================================
# TOOL NAME SETS  (which MCP tools each role can use)
# ============================================================

LEAD_MCP_TOOLS = {
    "ticket_create", "ticket_get", "ticket_update", "ticket_list",
    "query_customer", "query_order", "query_promotions",
    "load_skill", "wait_for_ticket", "list_skills",
}

SPECIALIST_MCP_TOOLS = {
    "query_customer", "query_order", "track_shipment", "query_promotions",
    "process_refund", "send_customer_reply", "escalate_ticket", "ticket_update",
    "load_skill",
}


# ============================================================
# SPECIALIST TEAM  (s09 + s11: persistent loops with auto-claim via MCP)
# ============================================================

class SpecialistTeam:
    def __init__(self, bus: MessageBus):
        self.bus = bus
        self.members: dict[str, dict] = {}

    def _set_status(self, name: str, status: str):
        if name in self.members:
            self.members[name]["status"] = status

    def spawn(self, name: str, role: str, category: str, prompt: str) -> str:
        if name in self.members:
            return f"{name} already active (status: {self.members[name]['status']})"
        self.members[name] = {"role": role, "category": category, "status": "starting"}
        t = threading.Thread(
            target=self._specialist_loop,
            args=(name, role, category, prompt),
            daemon=True,
        )
        t.start()
        return f"Spawned {name} ({role}, {category})"

    def _specialist_loop(self, name: str, role: str, category: str, prompt: str):
        """Specialist agent loop: connects to its own MCP server, processes tickets."""
        mcp_client = McpToolClient()
        try:
            self._specialist_work(name, role, category, prompt, mcp_client)
        finally:
            mcp_client.close()

    def _specialist_work(self, name: str, role: str, category: str,
                         prompt: str, mcp_client: McpToolClient):
        skills_desc = mcp_client.call_tool("list_skills", {})
        sys_prompt = (
            f"You are '{name}', a customer service specialist.\n"
            f"Role: {role}\n"
            f"Specialty: {category} tickets\n"
            f"Use tools to look up customer/order data, process actions, and reply to customers.\n"
            f"Use load_skill to access policy and product knowledge.\n"
            f"Use idle when done with current ticket. You will auto-receive new {category} tickets.\n"
            f"Available skills:\n{skills_desc}\n"
            f"IMPORTANT: Always reply to the customer after resolving their issue."
        )

        mcp_tools = mcp_client.get_tools(SPECIALIST_MCP_TOOLS)
        local_tools = [
            {"name": "send_message", "description": "Send message to another agent.",
             "input_schema": {"type": "object", "properties": {
                 "to": {"type": "string"}, "content": {"type": "string"}
             }, "required": ["to", "content"]}},
            {"name": "idle", "description": "Signal done with current work; enter idle to wait for new tickets.",
             "input_schema": {"type": "object", "properties": {}}},
        ]
        tools = mcp_tools + local_tools

        MAX_API_RETRIES = 3
        messages = [{"role": "user", "content": prompt}]
        current_ticket_id = None

        while True:
            self._set_status(name, "working")

            # === WORK PHASE ===
            for _ in range(50):
                inbox = self.bus.read_inbox(name)
                for msg in inbox:
                    if msg.get("type") == "shutdown_request":
                        self._set_status(name, "shutdown")
                        print(f"  [{name}] shutdown.")
                        return
                    messages.append({"role": "user", "content": json.dumps(msg, ensure_ascii=False)})

                response = None
                for attempt in range(MAX_API_RETRIES):
                    try:
                        response = client.messages.create(
                            model=MODEL, system=sys_prompt, messages=messages,
                            tools=tools, max_tokens=8000)
                        break
                    except Exception as e:
                        print(f"  [{name}] API error (attempt {attempt + 1}/{MAX_API_RETRIES}): {e}")
                        if attempt < MAX_API_RETRIES - 1:
                            time.sleep(2 ** attempt)

                if response is None:
                    print(f"  [{name}] all retries exhausted, releasing ticket")
                    if current_ticket_id:
                        mcp_client.call_tool("ticket_release",
                                             {"ticket_id": current_ticket_id, "owner": name})
                    self._set_status(name, "shutdown")
                    return

                messages.append({"role": "assistant", "content": response.content})
                if response.stop_reason != "tool_use":
                    break

                results = []
                idle_requested = False
                for block in response.content:
                    if block.type != "tool_use":
                        continue
                    if block.name == "idle":
                        idle_requested = True
                        current_ticket_id = None
                        output = "Entering idle. Will auto-claim new tickets."
                    elif block.name == "send_message":
                        output = self.bus.send(name, block.input["to"], block.input["content"])
                    else:
                        try:
                            output = mcp_client.call_tool(block.name, block.input)
                        except Exception as e:
                            output = f"Error: {e}"
                    print(f"  [{name}] {block.name}: {str(output)[:160]}")
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": str(output)})
                messages.append({"role": "user", "content": results})
                if idle_requested:
                    break

            # === IDLE PHASE: poll for messages and unclaimed tickets via MCP ===
            self._set_status(name, "idle")
            print(f"  [{name}] idle, scanning for {category} tickets...")
            resume = False
            idle_deadline = time.time() + IDLE_TIMEOUT
            while time.time() < idle_deadline:
                msg = self.bus.wait_for_message(name, timeout=POLL_INTERVAL)
                if msg is not None:
                    if msg.get("type") == "shutdown_request":
                        self._set_status(name, "shutdown")
                        print(f"  [{name}] shutdown via message.")
                        return
                    messages.append({"role": "user", "content": json.dumps(msg, ensure_ascii=False)})
                    for extra in self.bus.read_inbox(name):
                        messages.append({"role": "user", "content": json.dumps(extra, ensure_ascii=False)})
                    resume = True
                    break

                unclaimed_json = mcp_client.call_tool("ticket_find_unclaimed", {"category": category})
                unclaimed = json.loads(unclaimed_json)
                if unclaimed:
                    ticket = unclaimed[0]
                    claim_result = mcp_client.call_tool("ticket_claim",
                                                        {"ticket_id": ticket["id"], "owner": name})
                    if claim_result.startswith("Error"):
                        continue
                    current_ticket_id = ticket["id"]
                    messages.append({"role": "user", "content":
                        f"<auto-claimed-ticket>\n{json.dumps(ticket, ensure_ascii=False, indent=2)}\n</auto-claimed-ticket>"})
                    messages.append({"role": "assistant", "content":
                        f"Claimed ticket #{ticket['id']}. Working on it now."})
                    print(f"  [{name}] auto-claimed ticket #{ticket['id']}: {ticket['subject']}")
                    resume = True
                    break

            if not resume:
                self._set_status(name, "shutdown")
                print(f"  [{name}] idle timeout, shutting down.")
                return

            microcompact(messages)
            if estimate_tokens(messages) > TOKEN_THRESHOLD:
                print(f"  [{name}] auto-compact triggered")
                messages[:] = auto_compact(messages)

    def list_all(self) -> str:
        if not self.members:
            return "No specialists active."
        lines = ["Active Specialists:"]
        for name, info in self.members.items():
            lines.append(f"  {name} ({info['role']}, {info['category']}): {info['status']}")
        return "\n".join(lines)

    def member_names(self) -> list:
        return list(self.members.keys())


# ============================================================
# SERVICE CONTEXT  (encapsulates all shared state + Lead Agent)
# ============================================================

class ServiceContext:
    """Single entry point: creates MCP client, MessageBus, SpecialistTeam."""

    def __init__(self):
        self.mcp = McpToolClient()
        self.bus = MessageBus()
        self.team = SpecialistTeam(self.bus)
        self.system_prompt = self._build_system_prompt()
        self.lead_tools = self._build_lead_tools()

    def _build_system_prompt(self) -> str:
        skills_desc = self.mcp.call_tool("list_skills", {})
        return f"""You are the Lead Triage Agent for a customer service system.

Your job:
1. Receive customer tickets (or create them from user descriptions)
2. Classify tickets into categories: refund, tech-support, logistics, presale, general
3. For ACTION-oriented tickets (refund, tech-support, logistics):
   - Create ticket with ticket_create, route to specialist
   - Spawn specialists if none exist yet
   - Call wait_for_ticket to get the result, then report to user
4. For CONVERSATION-oriented tickets (presale, general):
   - Handle DIRECTLY yourself — do NOT route to specialists
   - Use load_skill("presale") to get recommendation guidelines
   - Use query_promotions to check current offers
   - Create a ticket for tracking, but resolve it yourself after replying
   - Support multi-turn conversation: ask follow-up questions, handle hesitation
5. Monitor team status and ticket resolution
6. Escalate when needed

IMPORTANT for specialist routing: After routing a ticket to a specialist, ALWAYS call
wait_for_ticket to wait for the result before responding to the user.

Available skills (use load_skill):
{skills_desc}

Available specialist roles to spawn (for action-oriented tickets ONLY):
  - refund-agent (category: refund) — handles returns, refunds, compensation
  - tech-agent (category: tech-support) — handles product issues, troubleshooting
  - logistics-agent (category: logistics) — handles shipping, delivery, tracking"""

    def _build_lead_tools(self) -> list:
        mcp_tools = self.mcp.get_tools(LEAD_MCP_TOOLS)
        local_tools = [
            {"name": "spawn_specialist",
             "description": "Spawn a specialist teammate thread for a category.",
             "input_schema": {"type": "object", "properties": {
                 "name": {"type": "string"}, "role": {"type": "string"},
                 "category": {"type": "string", "enum": ["refund", "tech-support", "logistics"]},
                 "prompt": {"type": "string", "description": "Initial task description for the specialist"}
             }, "required": ["name", "role", "category", "prompt"]}},
            {"name": "list_team", "description": "List all active specialist teammates and their status.",
             "input_schema": {"type": "object", "properties": {}}},
            {"name": "send_message", "description": "Send a message to a specific agent.",
             "input_schema": {"type": "object", "properties": {
                 "to": {"type": "string"}, "content": {"type": "string"}
             }, "required": ["to", "content"]}},
            {"name": "broadcast", "description": "Broadcast message to all active specialists.",
             "input_schema": {"type": "object", "properties": {
                 "content": {"type": "string"}
             }, "required": ["content"]}},
        ]
        return mcp_tools + local_tools

    def _dispatch_lead_tool(self, name: str, arguments: dict) -> str:
        """Route tool calls: local handlers for orchestration, MCP for everything else."""
        if name == "spawn_specialist":
            return self.team.spawn(arguments["name"], arguments["role"],
                                   arguments["category"], arguments["prompt"])
        if name == "list_team":
            return self.team.list_all()
        if name == "send_message":
            return self.bus.send("lead", arguments["to"], arguments["content"])
        if name == "broadcast":
            return self.bus.broadcast("lead", arguments["content"], self.team.member_names())
        return self.mcp.call_tool(name, arguments)

    def lead_agent_loop(self, messages: list):
        """Run the Lead Agent loop until it produces a text response."""
        while True:
            microcompact(messages)
            if estimate_tokens(messages) > TOKEN_THRESHOLD:
                print("[auto-compact triggered]")
                messages[:] = auto_compact(messages)

            inbox = self.bus.read_inbox("lead")
            if inbox:
                messages.append({"role": "user",
                                 "content": f"<inbox>{json.dumps(inbox, ensure_ascii=False, indent=2)}</inbox>"})
                messages.append({"role": "assistant", "content": "Noted inbox messages."})

            response = client.messages.create(
                model=MODEL, system=self.system_prompt, messages=messages,
                tools=self.lead_tools, max_tokens=8000,
            )
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason != "tool_use":
                return

            results = []
            for block in response.content:
                if block.type == "tool_use":
                    try:
                        output = self._dispatch_lead_tool(block.name, block.input)
                    except Exception as e:
                        output = f"Error: {e}"
                    print(f"> {block.name}: {str(output)[:200]}")
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": str(output)})
            messages.append({"role": "user", "content": results})

    def extract_text_response(self, messages: list) -> str:
        if not messages:
            return ""
        content = messages[-1].get("content", "")
        if isinstance(content, str):
            return content
        parts = []
        for block in content:
            if hasattr(block, "text"):
                parts.append(block.text)
        return "\n".join(parts)

    def close(self):
        self.mcp.close()


# ============================================================
# REPL
# ============================================================

if __name__ == "__main__":
    ctx = ServiceContext()
    print("=" * 60)
    print("  Customer Service Multi-Agent System (MCP Edition)")
    print(f"  MCP Server: {MCP_SERVER_SCRIPT}")
    print("  Commands: /tickets /team /inbox /shutdown <name>  q=quit")
    print("=" * 60)
    print()
    print("Customers: C001 (张伟), C002 (李明), C003 (王芳), C004 (陈静), C005 (刘洋)")
    print("Orders: ORD-1001 ~ ORD-1007")
    print()

    history = []
    try:
        while True:
            try:
                query = input("\033[36mCS Lead >> \033[0m")
            except (EOFError, KeyboardInterrupt):
                break
            if query.strip().lower() in ("q", "exit", ""):
                break
            if query.strip() == "/tickets":
                print(ctx.mcp.call_tool("ticket_list", {}))
                continue
            if query.strip() == "/team":
                print(ctx.team.list_all())
                continue
            if query.strip() == "/inbox":
                print(json.dumps(ctx.bus.read_inbox("lead"), ensure_ascii=False, indent=2))
                continue
            if query.strip().startswith("/shutdown "):
                name = query.strip().split(" ", 1)[1]
                print(ctx.bus.send("lead", name, "Please shut down.", "shutdown_request"))
                continue

            history.append({"role": "user", "content": query})
            ctx.lead_agent_loop(history)
            print(ctx.extract_text_response(history))
            print()
    finally:
        ctx.close()
