# Meridian inbound voice agent

A working prototype of an inbound collections voice agent, built on the
[LiveKit Agents](https://docs.livekit.io/agents/) Python SDK.

It exists to demonstrate one idea, so the code is organised around it:

> **Compliance gates belong in the orchestration layer, not in the prompt.**

A prompt instruction is probabilistic. Language models yield to conversational
pressure, and a caller who talks fast, interrupts, or pushes back can walk a
well-prompted agent past a rule it was told to follow. Worse, that failure is
silent and repeats identically on every call until somebody notices.

So in this prototype the model has no path to account data until the gates are
satisfied. Call a gated tool out of order and it returns a refusal string
instead of the data. There is nothing to talk it out of.

## The design in one diagram

```
call connects
   |
   +-- CRM lookup by phone            (context only, never verification)
   |
   +-- OPENING DISCLOSURE             (fixed string, spoken before the LLM's first turn)
   |
   +-- model takes over
         |
         +-- verify_identity()        -> sets identity_verified
         |
         +-- get_account_summary()    -> GATED
         +-- create_promise_to_pay()  -> GATED
         +-- log_dispute()            -> GATED
         |
         +-- request_cease_contact()  -> ungated, works at any point
         +-- escalate_to_human()      -> ungated, never argued with
         |
         +-- log_disposition()        -> fixed code set, not free text
```

The gate order is: cease contact, then disclosure, then verification, then
legal hold. Cease contact and legal hold override everything after them.

## Why some things are deliberately not the model's job

- **The opening disclosure is a constant**, spoken with `session.say()` before
  the model gets its first turn. It has to be word for word identical on every
  call and signed off once by a compliance team, rather than re-improvised.
- **A phone number match never verifies anyone.** Caller ID is trivially
  spoofed, so the CRM lookup on connect pre-stages the record for latency and
  nothing else. `identity_verified` stays `False`.
- **Legal hold is checked the instant identity is known**, before intent is ever
  asked, because on a bankruptcy or cease-and-desist account the correct
  behaviour is to stop, not to route intelligently.
- **Cease contact is ungated.** "Stop calling me" has to work mid-sentence,
  before verification, at any point. Anything else is a rule with an asterisk.
- **Disposition codes come from a fixed set.** Compliance and reporting need to
  query structured data later, not prose the model wrote.
- **Refusal strings are constants too**, so the wording of a block cannot drift.

## Turn handling

```python
turn_handling={
    "turn_detection": inference.TurnDetector(),
    "endpointing": {"min_delay": 0.4, "max_delay": 4.0},
    "interruption": {"enabled": True},
}
```

A bare silence timer forces a bad tradeoff: short and you cut people off
mid-thought, long and every turn feels sluggish. Callers on this kind of call
pause to read a number off a card or find a letter. Semantic turn detection
scores whether the transcript so far is a complete thought and stretches the
window when it clearly is not, so the floor can stay low without interrupting
people.

## Known limitation, stated on purpose

Verification uses date of birth plus ZIP code, because those are the factors in
Meridian's existing human collector script. **Both are semi-public and
guessable**, and this is the weakest part of the design.

A production build should tier verification by the risk of the action rather
than using one fixed bar:

| Action | Bar |
|---|---|
| Confirm an account exists | knowledge factors |
| Discuss balance and terms | knowledge factors plus step-up on ambiguity |
| Move money, change a plan | out-of-band factor, OTP to the number on file |

That is not implemented here. It is the first thing I would change.

## Layout

```
src/meridian/
  call_state.py    per-call compliance state, the single source of truth
  compliance.py    the gates, and the fixed refusal strings
  mock_crm.py      stand-in for CollectCRM, incl. legal-hold fixtures
  prompts.py       persona plus the fixed compliance script lines
  tools.py         gated operations, no LiveKit dependency, unit testable
  agent.py         LiveKit wiring, function tools, entrypoint
tests/
  test_compliance_gates.py
```

`tools.py` has no LiveKit import on purpose, so the compliance behaviour can be
tested without spinning up a call.

## Tests

21 tests, all against the gates rather than the happy path. They call tools out
of order the way a model under pressure would, and assert the gate refuses.

```bash
pytest -q
```

Covered: disclosure before anything, no account facts before verification, a
phone match not counting as verification, lockout after two failed attempts,
failure messages that do not reveal which factor was wrong, legal hold blocking
even a verified caller, cease contact working before verification and blocking
everything after, escalation never being gated, zero-balance and active-plan
handling, disposition codes rejecting free text, and the gate audit trail
recording decisions in the right order.

## Running it

```bash
python -m venv .venv
.venv/Scripts/activate          # source .venv/bin/activate on macOS/Linux
pip install -r requirements.txt

cp .env.example .env            # fill in your LiveKit credentials

PYTHONPATH=src python -m meridian.agent console
```

`console` mode talks to the agent from the terminal with no telephony or
frontend needed. For a real inbound phone call you would attach a SIP trunk and
take the caller identity from the participant rather than the placeholder in
`agent.py`.

## What this is not

A prototype, not a deployable system. Not implemented: real payment execution
(the design routes card capture through DTMF passthrough so digits never reach
the transcript or the model context), tokenised stored payment methods, the
policy band for negotiating new plans, real warm transfer, state-specific
disclosure variants, and the tiered verification described above.

## Background

The design this implements was written as a take-home exercise: how an AI voice
agent should handle inbound calls for a debt collection agency, given five
non-negotiable compliance rules, a human collector script, and a fixed set of
systems. This repository is the interesting half of that design turned into
running code.
