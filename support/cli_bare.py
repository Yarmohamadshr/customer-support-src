"""Bare CLI (temporary, replaced by the thin-client CLI of SPEC C-0 in a later stage).

Log in, then chat with the agent in the terminal. Needs a running Toolbox:
    ./run.sh toolbox                                    # in one terminal
    set -a; . ./.env; set +a
    PYTHONPATH=. python -m support.cli_bare             # in another
"""

from __future__ import annotations

import asyncio
import getpass
import json
import os

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from toolbox_core import ToolboxClient

from support.agent import build_agent
from support.callbacks import TurnControls
from support.auth import CustomerSession, LoginFailed, login

APP_NAME = "customer-support"
TOOLBOX_URL = os.environ.get("TOOLBOX_URL", "http://127.0.0.1:5050")
QUIT_WORDS = {"quit", "exit", "q"}
LOGIN_ATTEMPTS = 3


def ask_login() -> CustomerSession | None:
    for _ in range(LOGIN_ATTEMPTS):
        email = input("Email: ").strip()
        password = getpass.getpass("Password: ")
        try:
            return login(email, password)
        except LoginFailed:
            print("Wrong email or password.\n")
    return None


async def chat(customer: CustomerSession) -> None:
    async with ToolboxClient(TOOLBOX_URL) as toolbox:
        # The tools carry this customer's login token on every call (the getter refreshes it).
        tools = await toolbox.load_toolset(
            "support-agent", auth_token_getters={"support-auth": customer.token}
        )
        controls = TurnControls(customer.email)
        sessions = InMemorySessionService()
        session = await sessions.create_session(app_name=APP_NAME, user_id=customer.email)
        runner = Runner(app_name=APP_NAME, agent=build_agent(tools, controls), session_service=sessions)

        print(f"\nSigned in as {customer.full_name or customer.email}. Type 'quit' to leave.\n")
        while True:
            try:
                text = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if not text:
                continue
            if text.lower() in QUIT_WORDS:
                return
            controls.start_turn()
            message = types.Content(role="user", parts=[types.Part(text=text)])
            async for event in runner.run_async(
                user_id=customer.email, session_id=session.id, new_message=message
            ):
                for call in event.get_function_calls():
                    print(f"  [tool] {call.name} {json.dumps(dict(call.args or {}))}")
                if event.is_final_response() and event.content and event.content.parts:
                    reply = "".join(part.text or "" for part in event.content.parts).strip()
                    print(f"Agent: {reply}\n")


def main() -> None:
    customer = ask_login()
    if customer is None:
        print("Too many failed attempts.")
        return
    asyncio.run(chat(customer))


if __name__ == "__main__":
    main()
