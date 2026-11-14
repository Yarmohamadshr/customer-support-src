"""Terminal front end: log in, then chat. Renders the pipeline's events (SPEC C-1 to C-3).

Contains no pipeline logic (P-1): it only draws what `support.pipeline.run_turn` yields.
In a later stage it becomes a thin client of `POST /api/chat` (C-0); the rendering stays.

    cd backend
    ./run.sh toolbox                                              # one terminal
    set -a; . ../.env; set +a                                     # another
    PYTHONPATH=. python -m support.cli                            # chat
    PYTHONPATH=. python -m support.cli --user alice.jones@example.com
    echo "What is the status of order 3?" | \\
        PYTHONPATH=. python -m support.cli --user alice.jones@example.com --events

The password is always asked on the terminal, never taken from an argument or a pipe.
With --events, stdout carries only NDJSON (one event per line); prompts go to stderr.
With piped input, each line is one message and the CLI exits at the end of the input.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys

from toolbox_core import ToolboxClient

from contract.events import Error, Event, Final, Stage, Step, ToolCall, ToolResult, Trace, dump_event
from support.auth import CustomerSession, LoginFailed, login
from support.pipeline import open_session, run_turn

TOOLBOX_URL = os.environ.get("TOOLBOX_URL", "http://127.0.0.1:5050")
QUIT_WORDS = {"quit", "exit", "q"}
LOGIN_ATTEMPTS = 3


# --- rendering: one readable line per thing that matters --------------------------------------


class Renderer:
    """Readable mode. A tool line is printed when its result arrives (it needs both halves)."""

    def __init__(self, out=sys.stdout) -> None:
        self.out = out
        self.trace_url = ""
        self.calls: dict[int, ToolCall] = {}

    def show(self, event: Event) -> None:
        if isinstance(event, Trace):
            self.trace_url = event.url
        elif isinstance(event, Stage):
            self._print(f"… {event.label}")
        elif isinstance(event, ToolCall):
            self.calls[event.id] = event
        elif isinstance(event, ToolResult):
            self._print("  " + tool_line(self.calls.pop(event.id, None), event))
        elif isinstance(event, Step):
            mark = "✓" if event.status == "passed" else "✗"
            verb = "" if event.status == "passed" else f" {event.status}"   # blocked | failed
            self._print(f"{mark} {event.key}{verb}  {seconds(event.ms)}  {event.detail}")
            for m in event.memories or []:   # recall: every candidate, kept or skipped (MEM-5)
                why = "inserted" if m.inserted else f"skipped, {m.reason.replace('_', ' ')}"
                self._print(f"  memory {m.score:.2f} {why}: {m.memory}")
        elif isinstance(event, Final):
            meta = [event.terminated, seconds(event.wall_clock_ms), f"${event.cost_usd:.4f}"]
            if self.trace_url:
                meta.append(f"trace {self.trace_url}")
            gap = "\n  " if "\n" in event.response else "          "  # long replies: facts below
            self._print(f"{event.response}{gap}{' · '.join(meta)}\n")
        elif isinstance(event, Error):
            tail = f" · trace {self.trace_url}" if self.trace_url else ""
            self._print(f"error at {event.step}: {event.error}{tail}\n")
        # llm events are shown only with --events.

    def _print(self, text: str) -> None:
        print(text, file=self.out, flush=True)


def tool_line(call: ToolCall | None, result: ToolResult) -> str:
    if call is None:
        head = f"tool {result.name}"
    else:
        args = ", ".join(f"{k}={v!r}" if isinstance(v, str) else f"{k}={v}" for k, v in call.args.items())
        head = f"tool {call.name}({args})"
        if call.info.bound:
            head += " · " + ", ".join(b.replace("customer_", "").replace("user_", "") for b in call.info.bound)
            head += " from login"
    outcome = f"ok, {result.ms} ms" if result.ok else f"failed: {result.error}"
    return f"{head} → {outcome}"


def seconds(ms: int) -> str:
    return f"{ms} ms" if ms < 1000 else f"{ms / 1000:.1f} s"


# --- login and loop ----------------------------------------------------------------------------


def ask_login(user: str | None) -> CustomerSession | None:
    for _ in range(LOGIN_ATTEMPTS):
        email = user or _ask("Email: ")
        password = getpass.getpass("Password: ")  # reads the terminal itself, even when stdin is a pipe
        try:
            return login(email, password)
        except LoginFailed:
            print("Wrong email or password.\n", file=sys.stderr)
    return None


def _ask(prompt: str) -> str:
    print(prompt, end="", file=sys.stderr, flush=True)
    with open("/dev/tty") as tty:
        return tty.readline().strip()


async def chat(customer: CustomerSession, raw_events: bool) -> None:
    interactive = sys.stdin.isatty()
    async with ToolboxClient(TOOLBOX_URL) as toolbox:
        session = await open_session(customer, toolbox, TOOLBOX_URL)
        if interactive:
            print(f"\nSigned in as {customer.full_name or customer.email}. Type 'quit' to leave.\n",
                  file=sys.stderr)
        renderer = Renderer()
        while True:
            try:
                text = input("You: ") if interactive else sys.stdin.readline()
            except (EOFError, KeyboardInterrupt):
                print(file=sys.stderr)
                return
            if not interactive and text == "":
                return  # end of piped input
            text = text.strip()
            if not text:
                continue
            if text.lower() in QUIT_WORDS:
                return
            async for event in run_turn(session, text):
                if raw_events:
                    print(dump_event(event), flush=True)
                else:
                    renderer.show(event)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m support.cli", description=__doc__.split("\n")[0])
    parser.add_argument("--user", help="email to log in as (the password is still asked)")
    parser.add_argument("--events", action="store_true", help="print raw NDJSON events only")
    args = parser.parse_args()

    customer = ask_login(args.user)
    if customer is None:
        print("Too many failed attempts.", file=sys.stderr)
        sys.exit(1)
    try:
        asyncio.run(chat(customer, args.events))
    except KeyboardInterrupt:  # a second Ctrl-C during shutdown: leave quietly, no traceback
        print(file=sys.stderr)
        sys.exit(130)


if __name__ == "__main__":
    main()
