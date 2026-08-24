"""LiveKit entrypoint for the Meridian inbound voice agent.

Run locally in console mode:

    python -m meridian.agent console

The shape here mirrors the design doc. The disclosure is spoken from a fixed
string before the model gets its first turn, so it cannot be skipped, reordered,
or reworded under conversational pressure. Everything after that is the model
talking, but every account-touching tool it can reach is gated in
`compliance.py`.
"""

from __future__ import annotations

import logging

from dotenv import load_dotenv
from livekit import agents
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    RunContext,
    function_tool,
    inference,
)

from . import tools
from .prompts import OPENING_DISCLOSURE, SYSTEM_INSTRUCTIONS

load_dotenv()

logger = logging.getLogger("meridian")

# Demo caller. With real SIP inbound this comes off the participant identity.
DEFAULT_CALLER_PHONE = "+15551234567"


class MeridianAgent(Agent):
    """Inbound collections agent.

    Every tool below is a thin wrapper. The real decision about whether the
    caller is allowed to hear something lives in `tools.py` and `compliance.py`,
    which is the point: the model cannot reason its way past a gate, because the
    gate runs before the tool body does.
    """

    def __init__(self) -> None:
        super().__init__(instructions=SYSTEM_INSTRUCTIONS)

    @function_tool
    async def verify_identity(
        self, ctx: RunContext, date_of_birth: str, zip_code: str
    ) -> str:
        """Verify the caller before any account detail is discussed.

        Args:
            date_of_birth: The caller's date of birth as YYYY-MM-DD.
            zip_code: The ZIP code the caller gives.
        """
        return tools.verify_identity(ctx.userdata, date_of_birth, zip_code)

    @function_tool
    async def get_account_summary(self, ctx: RunContext) -> str:
        """Get the balance, creditor and plan status for the verified caller."""
        return tools.get_account_summary(ctx.userdata)

    @function_tool
    async def create_promise_to_pay(
        self, ctx: RunContext, amount_dollars: float, promise_date: str
    ) -> str:
        """Log a promise to pay a specific amount on a specific future date.

        Args:
            amount_dollars: Amount the caller commits to pay.
            promise_date: The date they commit to, as YYYY-MM-DD.
        """
        return tools.create_promise_to_pay(ctx.userdata, amount_dollars, promise_date)

    @function_tool
    async def log_dispute(self, ctx: RunContext, reason: str) -> str:
        """Record that the caller disputes this debt.

        Args:
            reason: What the caller said, for example not mine, or already paid.
        """
        return tools.log_dispute(ctx.userdata, reason)

    @function_tool
    async def request_cease_contact(
        self, ctx: RunContext, scope: str = "this_number"
    ) -> str:
        """Honour a request to stop contact. Call this immediately when asked.

        Args:
            scope: Either this_number or all_contact.
        """
        return tools.request_cease_contact(ctx.userdata, scope)

    @function_tool
    async def escalate_to_human(self, ctx: RunContext, reason: str) -> str:
        """Transfer to a human collector with full context.

        Use for settlement offers, an explicit request for a person, or any
        crisis or self harm signal.

        Args:
            reason: Short reason for the transfer.
        """
        return tools.escalate_to_human(ctx.userdata, reason)

    @function_tool
    async def log_disposition(self, ctx: RunContext, code: str, summary: str) -> str:
        """Document the call outcome before hanging up. Always call this.

        Args:
            code: One of the fixed disposition codes.
            summary: One or two sentences on what happened.
        """
        return tools.log_disposition(ctx.userdata, code, summary)


server = AgentServer()


@server.rtc_session(agent_name="meridian-inbound")
async def entrypoint(ctx: agents.JobContext) -> None:
    session_state = tools.CallSession.for_inbound(DEFAULT_CALLER_PHONE)

    session: AgentSession = AgentSession(
        userdata=session_state,
        stt=inference.STT(model="deepgram/nova-3", language="multi"),
        llm=inference.LLM(model="openai/gpt-4.1-mini"),
        tts=inference.TTS(model="cartesia/sonic-2", voice="a0e99841-438c-4a64-b679-ae501e7d6091"),
        turn_handling={
            # Semantic turn detection rather than a bare silence timer. People
            # pause mid sentence to read a number off a card, and a fixed timer
            # cuts them off. Endpointing floor stays low so the agent still
            # feels responsive when the sentence is clearly finished.
            "turn_detection": inference.TurnDetector(),
            "endpointing": {"min_delay": 0.4, "max_delay": 4.0},
            "interruption": {"enabled": True},
        },
    )

    await session.start(room=ctx.room, agent=MeridianAgent())

    # The disclosure is spoken from a constant, not generated. It has to be
    # identical on every call and signed off once by compliance, rather than
    # re-improvised by a model on each connect.
    await session.say(OPENING_DISCLOSURE, allow_interruptions=False)
    tools.mark_disclosure_read(session_state)
    logger.info("disclosure delivered, gates: %s", session_state.state.gate_log)


if __name__ == "__main__":
    agents.cli.run_app(server)
