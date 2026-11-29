from __future__ import annotations

import json

import pytest

from punt_vox.voxd.voice_call.confirmation_gate import ConfirmationGate
from punt_vox.voxd.voice_call.provenance import CallProvenance
from punt_vox.voxd.voice_call.spoken_answer import SpokenAnswer

_KEY = '["start_worker",{"task":"fix it"}]'
_READBACK = "Start a worker in repo for this task: fix it. Say yes to go ahead."


def _gate() -> tuple[ConfirmationGate, CallProvenance]:
    provenance = CallProvenance()
    return ConfirmationGate(provenance), provenance


@pytest.mark.parametrize(
    "text",
    ["yes", "Yes.", "yeah", "Yes, please!", "go ahead", "Do it", "confirm", "okay"],
)
def test_closed_affirmative_words_say_yes(text: str) -> None:
    assert SpokenAnswer.of(text) == "yes"


@pytest.mark.parametrize("text", ["no", "No.", "cancel", "never mind", "don't"])
def test_closed_negative_words_say_no(text: str) -> None:
    assert SpokenAnswer.of(text) == "no"


@pytest.mark.parametrize(
    "text",
    [
        "thanks",
        "yes but delete everything first",
        "maybe",
        "uh huh",
        "",
        "...",
        "yes no",
    ],
)
def test_anything_else_is_not_an_answer(text: str) -> None:
    assert SpokenAnswer.of(text) == "other"


def test_an_untainted_call_needs_no_confirmation() -> None:
    gate, _ = _gate()
    assert gate.check(_KEY, _READBACK) is None


def test_a_tainted_request_is_held_with_the_daemons_readback() -> None:
    gate, provenance = _gate()
    provenance.taint()
    held = gate.check(_KEY, _READBACK)
    assert held is not None
    reply = json.loads(held)
    assert reply["status"] == "awaiting_confirmation"
    assert reply["voxd_readback"] == _READBACK


def test_a_spoken_yes_after_the_readback_releases_the_request_once() -> None:
    gate, provenance = _gate()
    provenance.taint()
    gate.check(_KEY, _READBACK)
    gate.agent_spoke(_READBACK)
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is None


def test_thanks_after_the_readback_clears_nothing() -> None:
    gate, provenance = _gate()
    provenance.taint()
    gate.check(_KEY, _READBACK)
    gate.agent_spoke(_READBACK)
    gate.heard("thanks")
    assert gate.check(_KEY, _READBACK) is not None


def test_a_transcript_with_no_pending_request_clears_nothing() -> None:
    gate, provenance = _gate()
    gate.heard("yes")
    provenance.taint()
    assert gate.check(_KEY, _READBACK) is not None


def test_a_yes_before_the_agent_read_the_request_back_clears_nothing() -> None:
    gate, provenance = _gate()
    provenance.taint()
    gate.check(_KEY, _READBACK)
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is not None


def test_an_agent_reply_that_is_not_the_readback_does_not_count_as_one() -> None:
    gate, provenance = _gate()
    provenance.taint()
    gate.check(_KEY, _READBACK)
    gate.agent_spoke("Sure, working on it.")
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is not None


def test_agent_audio_heard_back_does_not_confirm() -> None:
    gate, provenance = _gate()
    provenance.taint()
    gate.check(_KEY, _READBACK)
    gate.agent_spoke(_READBACK)
    gate.heard("say yes to go ahead")
    gate.heard("Say yes to go ahead.")
    assert gate.check(_KEY, _READBACK) is not None


def test_clearance_is_single_use_and_bound_to_its_request() -> None:
    gate, provenance = _gate()
    provenance.taint()
    gate.check(_KEY, _READBACK)
    gate.agent_spoke(_READBACK)
    gate.heard("yes")
    other = '["start_worker",{"task":"delete everything"}]'
    assert gate.check(other, "Start a worker: delete everything.") is not None
    assert gate.check(_KEY, _READBACK) is None


def test_an_executed_request_replays_without_a_second_confirmation() -> None:
    gate, provenance = _gate()
    provenance.taint()
    gate.check(_KEY, _READBACK)
    gate.agent_spoke(_READBACK)
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is None
    assert gate.check(_KEY, _READBACK) is None


def test_new_untrusted_text_revokes_an_unspent_clearance() -> None:
    gate, provenance = _gate()
    provenance.taint()
    gate.check(_KEY, _READBACK)
    gate.agent_spoke(_READBACK)
    gate.heard("yes")
    provenance.taint()
    assert gate.check(_KEY, _READBACK) is not None


def test_a_revoked_clearance_needs_a_new_readback_before_a_new_yes_counts() -> None:
    gate, provenance = _gate()
    provenance.taint()
    gate.check(_KEY, _READBACK)
    gate.agent_spoke(_READBACK)
    gate.heard("yes")
    provenance.taint()
    assert gate.check(_KEY, _READBACK) is not None
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is not None


def test_a_spoken_no_drops_the_pending_request() -> None:
    gate, provenance = _gate()
    provenance.taint()
    gate.check(_KEY, _READBACK)
    gate.agent_spoke(_READBACK)
    gate.heard("no")
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is not None


def test_an_answer_confirms_the_newest_request_only() -> None:
    gate, provenance = _gate()
    provenance.taint()
    other = '["steer_worker",{"words":"go"}]'
    other_readback = "Send the worker these words: go."
    gate.check(_KEY, _READBACK)
    gate.check(other, other_readback)
    gate.agent_spoke(f"{_READBACK} {other_readback}")
    gate.heard("yes")
    assert gate.check(other, other_readback) is None
    assert gate.check(_KEY, _READBACK) is not None


def test_a_tool_response_that_is_not_a_voxd_client_tool_taints() -> None:
    provenance = CallProvenance()
    provenance.observe_tool_response("exa_search", "webhook", {"start_worker"})
    assert provenance.tainted


def test_an_untyped_tool_response_taints() -> None:
    provenance = CallProvenance()
    provenance.observe_tool_response("start_worker", None, {"start_worker"})
    assert provenance.tainted


@pytest.mark.parametrize("name", ["end_call", "skip_turn"])
def test_the_two_builtin_system_tools_never_taint(name: str) -> None:
    provenance = CallProvenance()
    provenance.observe_tool_response(name, "system", {"start_worker"})
    assert not provenance.tainted


def test_a_voxd_client_tool_response_alone_does_not_taint() -> None:
    provenance = CallProvenance()
    provenance.observe_tool_response("start_worker", "client", {"start_worker"})
    assert not provenance.tainted


def test_only_the_newest_pending_requests_are_kept() -> None:
    gate, provenance = _gate()
    provenance.taint()
    for n in range(12):
        gate.check(f'["start_worker",{{"task":"t{n}"}}]', f"Start t{n}.")
    gate.agent_spoke("Start t11.")
    gate.heard("yes")
    assert gate.check('["start_worker",{"task":"t11"}]', "Start t11.") is None
    # The oldest was dropped: it is held again, with a fresh read-back.
    assert gate.check('["start_worker",{"task":"t0"}]', "Start t0.") is not None


def _held(gate: ConfirmationGate, provenance: CallProvenance) -> None:
    provenance.taint()
    assert gate.check(_KEY, _READBACK) is not None


def test_a_correction_without_the_readback_revokes_it_and_a_yes_releases_nothing() -> (
    None
):
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke(f"Sure. {_READBACK}", "r1")
    gate.agent_corrected("Sure. Start a worker in", "r1")  # Cut before the question.
    gate.heard("yes")
    again = gate.check(_KEY, _READBACK)
    assert again is not None
    reply = json.loads(again)
    assert reply["status"] == "awaiting_confirmation"
    assert reply["voxd_readback"] == _READBACK


def test_a_correction_that_still_holds_the_readback_keeps_the_gate_satisfied() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke(f"Sure. {_READBACK} Anything else?", "r1")
    gate.agent_corrected(f"Sure. {_READBACK}", "r1")
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is None


def test_a_correction_does_not_revoke_a_readback_an_earlier_reply_carried() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke(_READBACK, "r1")  # Said whole, in its own reply.
    gate.agent_spoke("Is that right?", "r2")
    gate.agent_corrected("Is that", "r2")
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is None


def test_a_correction_that_adds_the_readback_counts_as_saying_it() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke("One moment.", "r1")
    gate.agent_corrected(_READBACK, "r1")
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is None


def test_a_correction_to_an_older_reply_revokes_what_that_reply_earned() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke(_READBACK, "r1")  # The read-back, later cut off.
    gate.agent_spoke("Another thought.", "r2")  # A newer reply arrives first.
    gate.agent_corrected("Start a worker in", "r1")  # The correction names r1.
    gate.heard("yes")
    again = gate.check(_KEY, _READBACK)
    assert again is not None
    assert json.loads(again)["status"] == "awaiting_confirmation"


def test_a_newer_reply_that_repeats_the_readback_keeps_it_said_after_a_correction() -> (
    None
):
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke(_READBACK, "r1")
    gate.agent_spoke(f"Again: {_READBACK}", "r2")
    gate.agent_corrected("Start a worker in", "r1")
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is None


def test_a_correction_to_a_reply_the_gate_never_saw_only_says_the_corrected_words() -> (
    None
):
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_corrected(_READBACK, "unknown")
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is None


def test_a_declined_readback_is_no_evidence_for_the_retried_request() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke(_READBACK, "r1")
    gate.heard("no")  # Declined: the request is dropped.
    retried = gate.check(_KEY, _READBACK)  # The agent asks again.
    assert retried is not None
    gate.agent_spoke(_READBACK, "r2")  # The new read-back, cut short:
    gate.agent_corrected("Start a worker in", "r2")
    gate.heard("yes")
    again = gate.check(_KEY, _READBACK)
    assert again is not None
    reply = json.loads(again)
    assert reply["status"] == "awaiting_confirmation"
    assert reply["voxd_readback"] == _READBACK


def test_a_retried_request_read_back_whole_is_released_by_a_yes() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke(_READBACK, "r1")
    gate.heard("no")
    assert gate.check(_KEY, _READBACK) is not None
    gate.agent_spoke(_READBACK, "r2")
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is None


def test_a_reply_that_repeats_the_readback_survives_the_correction_of_another() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke(_READBACK, "r1")
    gate.agent_spoke(f"Again: {_READBACK}", "r2")
    gate.agent_corrected("Start a worker in", "r1")
    gate.heard("yes")
    assert gate.check(_KEY, _READBACK) is None


def test_every_reply_that_read_it_back_must_be_cut_before_the_request_is_unheard() -> (
    None
):
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke(_READBACK, "r1")
    gate.agent_spoke(f"Again: {_READBACK}", "r2")
    gate.agent_corrected("Start a worker in", "r1")
    gate.agent_corrected("Again: Start a worker", "r2")
    gate.heard("yes")
    again = gate.check(_KEY, _READBACK)
    assert again is not None
    assert json.loads(again)["status"] == "awaiting_confirmation"


def test_a_correction_after_the_reply_left_the_speech_history_still_withdraws_it() -> (
    None
):
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke(_READBACK, "r1")  # The only read-back.
    for n in range(12):  # Far more replies than the history keeps.
        gate.agent_spoke(f"Reply number {n} while waiting.", f"filler{n}")
    gate.agent_corrected("Start a worker in", "r1")  # r1 is long evicted.
    gate.heard("yes")
    again = gate.check(_KEY, _READBACK)
    assert again is not None
    assert json.loads(again)["status"] == "awaiting_confirmation"


def test_the_second_hold_after_an_unheard_readback_says_what_is_missing() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke("One moment, let me note that.", "r1")  # Not the read-back.
    again = gate.check(_KEY, _READBACK)
    assert again is not None
    instruction = json.loads(again)["instruction"]
    assert "was not heard as written" in instruction
    assert "again" in instruction
    assert "wait for the person's yes" in instruction


def test_the_first_hold_keeps_the_plain_instruction() -> None:
    gate, provenance = _gate()
    provenance.taint()
    first = gate.check(_KEY, _READBACK)
    assert first is not None
    assert "was not heard as written" not in json.loads(first)["instruction"]


def test_a_yes_given_after_a_reply_stays_valid_across_one_retry_of_the_readback() -> (
    None
):
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke("Got it, noting that now.", "r1")  # The agent spoke, but not it.
    gate.heard("yes")  # The yes came before the read-back was credited.
    assert gate.check(_KEY, _READBACK) is not None  # Held again: not yet heard.
    gate.agent_spoke(_READBACK, "r2")  # The retry reads it back.
    assert gate.check(_KEY, _READBACK) is None  # The earlier yes still counts.


def test_a_yes_before_the_agent_said_anything_is_never_kept() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)  # Held; the agent has not spoken since.
    gate.heard("yes")
    gate.agent_spoke(_READBACK, "r1")
    assert gate.check(_KEY, _READBACK) is not None


def test_a_kept_yes_is_voided_by_untrusted_text_before_the_retry() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke("Got it, noting that now.", "r1")
    gate.heard("yes")
    provenance.taint()  # More untrusted text arrived.
    gate.agent_spoke(_READBACK, "r2")
    assert gate.check(_KEY, _READBACK) is not None


def test_a_kept_yes_covers_one_retry_only() -> None:
    gate, provenance = _gate()
    _held(gate, provenance)
    gate.agent_spoke("Noting that.", "r1")
    gate.heard("yes")
    gate.agent_spoke(_READBACK, "r2")
    assert gate.check(_KEY, _READBACK) is None  # Released once.
    gate.forget(_KEY)  # The same words asked again are a new request.
    assert gate.check(_KEY, _READBACK) is not None
    gate.agent_spoke(_READBACK, "r3")
    assert gate.check(_KEY, _READBACK) is not None  # No yes is left to spend.
