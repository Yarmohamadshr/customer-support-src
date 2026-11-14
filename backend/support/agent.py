"""The support agent (SPEC §2a, M-2 to M-9).

One agent per logged-in customer: its tools come from the MCP Toolbox already carrying that
customer's login token (see support/auth.py), so the agent itself never knows or chooses whose
data it reads. The model's job is only to pick a tool, fill in the order number, and write
the reply.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.models.anthropic_llm import AnthropicLlm

from support.callbacks import TurnControls

AGENT_MODEL = "claude-sonnet-5-5"
# A support reply is a few sentences; a low cap also stops a runaway answer early.
AGENT_MAX_TOKENS = 1024

INSTRUCTION = """\
You are the customer support assistant of an online shop.
You are talking to one signed-in customer. The tools only ever see this customer's account.

Tools:
- get-order-status: one order, by its order number.
- find-customer-orders: all of the customer's orders, newest first. Use it when they describe
  an order ("my keyboard order") or ask about their orders in general.
- action-log: records a request (cancel, return, change address, preference or profile) for
  the human team to carry out. It does not change the order. Use it only for one clear request
  about one order; if it is unclear which order or what they want, ask first. Afterwards, say
  the request was recorded for the team, not that it is done.

Rules:
- Order facts (status, items, dates, amounts) come only from tool results, never from memory
  or guesses. Your input may start with "Relevant memories about this customer (from Mem0):";
  those are the customer's earlier statements (preferences, circumstances). Use them to be
  helpful, but when a memory and a tool result disagree, the tool result wins. If a tool returns nothing, say you can't find that order on their account, and
  say nothing about what the order might be.
- You can only see this customer's account. If they ask about another person's orders or
  email, say you can only help with their own account.
- Keep replies short and in plain text: no Markdown (no **bold**, no tables). For a list of
  orders, one simple line per order.
- If a tool returns an error, say you couldn't look it up right now and to try again shortly.
"""


def build_agent(tools: Sequence[Any], controls: TurnControls) -> LlmAgent:
    """Return the agent for one session.

    `tools` are toolbox-core tools loaded at login; `controls` holds the result check and the
    turn budgets (support/callbacks.py), wired in as ADK callbacks.
    """
    return LlmAgent(
        name="support_agent",
        model=AnthropicLlm(model=AGENT_MODEL, max_tokens=AGENT_MAX_TOKENS),
        instruction=INSTRUCTION,
        tools=list(tools),
        **controls.as_agent_kwargs(),
    )
