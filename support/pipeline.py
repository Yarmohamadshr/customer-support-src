"""The pipeline: one customer turn as a stream of events (SPEC P-1 to P-7, contract §2–3).

`run_turn()` is an async generator. The CLI and the API service both iterate it and only
render what it yields; neither contains pipeline logic (P-1).

Built so far (stages 4–5): `trace` (the real OpenTelemetry trace id and its Phoenix link), the
`agent` step with its
`llm` / `tool_call` / `tool_result` events, and the terminal `final` or `error`. The guard and
memory steps (sanitize, judge, guardrail, recall, mask, save) are added in stages 6–8, in the
places marked below.

Every turn runs inside one root span `agent.turn` (SPEC §8). ADK's own spans (invocation,
agent_run, call_llm, execute_tool) become its children because the runner is iterated inside it.

Every turn writes one `turn_log` row before its last event is emitted (P-5). If that write
fails, the turn ends with `error` (step "pipeline") instead: a turn is never answered without
its record.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
import warnings
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psycopg
import yaml
from opentelemetry.trace import Status, StatusCode
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from toolbox_core import ToolboxClient

from contract.events import (
    Error,
    dump_event,
    Event,
    Final,
    Llm,
    Stage,
    Step,
    Tokens,
    ToolCall,
    ToolInfo,
    ToolResult,
    Trace,
)
from support.agent import AGENT_MODEL, build_agent
from support.auth import CustomerSession
from support.callbacks import CAP_REPLY, MAX_WALL_S, TurnControls
from support.tracing import setup_tracing, trace_url, tracer

APP_NAME = "customer-support"
TOOLSET = "support-agent"
TOOLS_YAML = Path(__file__).resolve().parent.parent / "mcp_toolbox" / "tools.yaml"

# SPEC §2a, LLM-1: claude-sonnet-5-5, USD per 1M tokens (input, output).
PRICE_PER_M = {AGENT_MODEL: (2.0, 10.0)}

# Hosts where plain HTTP never leaves the machine or Fly's private network. toolbox-core warns
# about sending the login token over HTTP; the warning is silenced only for these.
PRIVATE_HOST_SUFFIXES = ("127.0.0.1", "localhost", ".internal")


class PipelineError(Exception):
    """Something the pipeline itself depends on failed (database, configuration)."""


# --- one session per logged-in customer ------------------------------------------------------


@dataclass
class TurnSession:
    """Everything one customer's conversation needs across turns."""

    customer: CustomerSession
    user_id: str  # users.id, used in turn_log and traces instead of the email (SPEC O-6)
    runner: Runner
    session_id: str
    controls: TurnControls


async def open_session(customer: CustomerSession, toolbox: ToolboxClient, toolbox_url: str) -> TurnSession:
    """Load the tools with this customer's login token and start a conversation."""
    setup_tracing()
    host = urlparse(toolbox_url).hostname or ""
    if host.endswith(PRIVATE_HOST_SUFFIXES):
        # toolbox-core warns on load AND on every call; only for these hosts is it noise.
        warnings.filterwarnings("ignore", message="This connection is using HTTP",
                                module=r"toolbox_core\.")
    tools = await toolbox.load_toolset(TOOLSET, auth_token_getters={"support-auth": customer.token})
    controls = TurnControls(customer.email)
    user_id = await asyncio.to_thread(_lookup_user_id, customer.email)
    sessions = InMemorySessionService()
    # ADK records its user id in spans: the customer number, never the email (SPEC O-6).
    session = await sessions.create_session(app_name=APP_NAME, user_id=user_id)
    runner = Runner(app_name=APP_NAME, agent=build_agent(tools, controls), session_service=sessions)
    return TurnSession(customer, user_id, runner, session.id, controls)


# --- one turn --------------------------------------------------------------------------------


async def run_turn(ts: TurnSession, message: str) -> AsyncIterator[Event]:
    turn_id = "turn_" + secrets.token_hex(8)
    with tracer().start_as_current_span("agent.turn") as span:
        span.set_attributes({
            "openinference.span.kind": "CHAIN",
            "input.value": message,  # masked before export (support/tracing.py)
            "user.id": ts.user_id,
            "session.id": ts.session_id,
            "turn.id": turn_id,
        })
        trace_id = format(span.get_span_context().trace_id, "032x")
        async for event in _turn(ts, message, turn_id, trace_id, await trace_url(trace_id)):
            if isinstance(event, Final):
                span.set_attributes({"output.value": event.response, "turn.outcome": event.terminated})
            elif isinstance(event, Error):
                span.set_attributes({"output.value": event.error, "turn.outcome": "error"})
                span.set_status(Status(StatusCode.ERROR, f"{event.step}: {event.error}"))
            yield event


async def _turn(ts: TurnSession, message: str, turn_id: str, trace_id: str, url: str) -> AsyncIterator[Event]:
    started = time.monotonic()
    emitted: list[Event] = []

    def emit(event: Event) -> Event:
        emitted.append(event)
        return event

    yield emit(Trace(turn_id=turn_id, trace_id=trace_id, url=url))

    # (stage 6) sanitize, judge · (stage 7) guardrail · (stage 8) recall go here.

    yield emit(Stage(key="agent", label="Support agent"))
    agent = _AgentRun(ts)
    terminal: Final | Error | None = None  # None until decided below
    cap: str | None = None
    try:
        async with asyncio.timeout(MAX_WALL_S):
            async for event in agent.events(message):
                yield emit(event)
        cap = ts.controls.cap
    except TimeoutError:
        cap = "wall"  # the hard timer: one model or tool call hung past the turn's limit
    except Exception as exc:  # fail loud: never a made-up answer (product rule, N-4)
        terminal = Error(step="agent", error=f"{type(exc).__name__}: {exc}"[:300])

    # Contract rule 3: a call cut off by the timer still gets its (failed) result.
    for result in agent.cut_off_results():
        yield emit(result)

    if terminal is None:
        if ts.controls.violation:
            # Second ownership control fired: the row was never passed on (D-27).
            terminal = Error(step="agent", error=f"result check failed: {ts.controls.violation}")
        else:
            yield emit(Step(key="agent", status="passed", detail=agent.detail(cap), ms=_ms(started),
                            span="agent_run [support_agent]", kind="in-process"))
            # (stage 8) mask, save go here; final.response becomes the masked reply.
            try:
                terminal = agent.final(cap, _ms(started))
            except PipelineError as exc:
                terminal = Error(step="agent", error=str(exc))

    # P-5: the record is written before the last event leaves.
    try:
        await asyncio.to_thread(_write_turn_log, turn_id, ts.user_id, terminal, emitted, agent, started)
    except Exception as exc:
        terminal = Error(step="pipeline", error=f"turn_log write failed: {type(exc).__name__}")
    yield emit(terminal)


class _AgentRun:
    """Turns ADK's events for one message into contract events, and keeps the totals."""

    def __init__(self, ts: TurnSession) -> None:
        self.ts = ts
        self.tokens_in = 0
        self.tokens_out = 0
        self.llm_calls = 0
        self.reply = ""
        self.results: list[ToolResult] = []
        self._next_id = 1
        self._open: dict[str, tuple[int, str, float]] = {}  # ADK call id → (our id, name, start)

    async def events(self, message: str) -> AsyncIterator[Event]:
        ts = self.ts
        ts.controls.start_turn()
        mark = time.monotonic()
        content = types.Content(role="user", parts=[types.Part(text=message)])
        async for ev in ts.runner.run_async(user_id=ts.user_id, session_id=ts.session_id,
                                            new_message=content):
            now = time.monotonic()
            calls = ev.get_function_calls()
            usage = ev.usage_metadata
            # A model answer carries usage; a stub reply from before_model (turn stopped) does not.
            if ev.author == "support_agent" and usage is not None and not ev.partial:
                tin, tout = usage.prompt_token_count or 0, usage.candidates_token_count or 0
                self.tokens_in += tin
                self.tokens_out += tout
                self.llm_calls += 1
                decision = "call " + ", ".join(c.name for c in calls) if calls else "final answer"
                yield Llm(model=AGENT_MODEL, decision=decision, tokens_in=tin, tokens_out=tout,
                          ms=_ms(mark, now))
            for call in calls:
                our_id = self._next_id
                self._next_id += 1
                self._open[call.id or str(our_id)] = (our_id, call.name, now)
                yield ToolCall(id=our_id, name=call.name, args=_decode_args(call.args or {}),
                               info=tool_info(call.name), span=f"execute_tool {call.name}")
            for resp in ev.get_function_responses():
                our_id, name, began = self._open.pop(resp.id or "", (None, resp.name, now))
                if our_id is None:  # no matching call seen: still report it, never drop it
                    our_id = self._next_id
                    self._next_id += 1
                # The tool's own run time, measured in the callbacks; the event clock only as a
                # fallback (it also counts ADK's overhead between the call and its result).
                ms = ts.controls.tool_ms.get(resp.id or "", _ms(began, now))
                result = _tool_result(our_id, name, resp.response or {}, ms)
                self.results.append(result)
                yield result
            if ev.is_final_response() and ev.content and ev.content.parts:
                self.reply = "".join(p.text or "" for p in ev.content.parts).strip()
            mark = now

    def detail(self, cap: str | None) -> str:
        text = f"{self.llm_calls} model call{'s' * (self.llm_calls != 1)}, " \
               f"{len(self.results)} tool call{'s' * (len(self.results) != 1)}"
        return f"{text}, stopped: {cap} limit" if cap else text

    def final(self, cap: str | None, wall_ms: int) -> Final:
        response = CAP_REPLY[cap] if cap else self.reply
        if not response:
            raise PipelineError("the agent finished without a reply")
        return Final(blocked=False, blocked_at=None, response=response,
                     terminated="cap" if cap else "done", wall_clock_ms=wall_ms,
                     tokens=Tokens(in_=self.tokens_in, out=self.tokens_out), cost_usd=self.cost())

    def cut_off_results(self) -> list[ToolResult]:
        """Failed results for tool calls still open when the turn ended (timer or error)."""
        results = [ToolResult(id=our_id, name=name, ok=False, ms=0, error="not completed: turn ended")
                   for our_id, name, _ in self._open.values()]
        self._open.clear()
        self.results.extend(results)
        return results

    def cost(self) -> float:
        price_in, price_out = PRICE_PER_M[AGENT_MODEL]
        return round((self.tokens_in * price_in + self.tokens_out * price_out) / 1_000_000, 6)


# --- helpers ---------------------------------------------------------------------------------


def _ms(start: float, end: float | None = None) -> int:
    return max(0, int(((end if end is not None else time.monotonic()) - start) * 1000))


def _decode_args(args: dict[str, Any]) -> dict[str, Any]:
    """JSON-string argument values become real JSON (contract §2: decoded before emitting)."""
    out: dict[str, Any] = {}
    for key, value in args.items():
        if isinstance(value, str) and value[:1] in "{[":
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                pass
        out[key] = value
    return out


def _tool_result(our_id: int, name: str, response: dict[str, Any], ms: int) -> ToolResult:
    """Unwrap `{"result": "<JSON string>"}`; an `{"error": …}` anywhere is a failed call.

    The Toolbox can also report an error INSIDE the result string; that is checked too.
    """
    if "error" in response:
        return ToolResult(id=our_id, name=name, ok=False, ms=ms, error=str(response["error"]) or "error")
    raw = response.get("result")
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        value = raw
    if isinstance(value, dict) and set(value) == {"error"}:
        return ToolResult(id=our_id, name=name, ok=False, ms=ms, error=str(value["error"]) or "error")
    return ToolResult(id=our_id, name=name, ok=True, ms=ms, result=value)


_TOOL_INFO: dict[str, ToolInfo] = {}


def tool_info(name: str) -> ToolInfo:
    """The SQL a tool runs and which parameters come from the login (read from tools.yaml)."""
    if not _TOOL_INFO:
        for doc in yaml.safe_load_all(TOOLS_YAML.read_text()):
            if doc and doc.get("kind") == "tool":
                params = doc.get("parameters") or []
                statement = " ".join(doc["statement"].split())
                _TOOL_INFO[doc["name"]] = ToolInfo(
                    access="WRITE" if "INSERT" in statement.upper() else "READ",
                    statement=statement,
                    params=[p["name"] for p in params],
                    bound=[p["name"] for p in params if p.get("authServices")],
                )
    if name not in _TOOL_INFO:
        raise PipelineError(f"tool {name!r} is not in tools.yaml")
    return _TOOL_INFO[name]


# --- database (role cs_api: SELECT users, SELECT/INSERT turn_log) ----------------------------


def _connect() -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ["DB_HOST"], port=os.environ["DB_PORT"], dbname="postgres",
        user=os.environ["CS_API_DB_USER"], password=os.environ["CS_API_DB_PASSWORD"],
        sslmode="require", connect_timeout=5, autocommit=True,
    )


def _lookup_user_id(email: str) -> str:
    with _connect() as conn:
        row = conn.execute("SELECT id FROM users WHERE email = %s", (email,)).fetchone()
    if row is None:
        raise PipelineError("signed-in account has no customer record")
    return str(row[0])


def _write_turn_log(turn_id: str, user_id: str, terminal: Final | Error, events: list[Event],
                    agent: _AgentRun, started: float) -> None:
    all_events = [*events, terminal]
    outcome = terminal.terminated
    with _connect() as conn:
        conn.execute(
            "INSERT INTO turn_log (turn_id, user_id, outcome, events, tokens, cost_usd, ms) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (turn_id, user_id, outcome,
             json.dumps([json.loads(dump_event(e)) for e in all_events]),
             json.dumps({"in": agent.tokens_in, "out": agent.tokens_out}),
             agent.cost(), _ms(started)),
        )
