"""The hook store keeps each session's last exchanges, apart from its snapshot."""

from __future__ import annotations

from typing import TYPE_CHECKING

from punt_vox.core.hook_context_event import HookIdentity
from punt_vox.daemon.hook_exchanges import Exchange
from punt_vox.daemon.hook_sessions import HookContextStore
from punt_vox.plugins.claude_code.hook_context_stage import HookContextStage

if TYPE_CHECKING:
    from pathlib import Path


def _event(
    session: str, event: str, sequence: int, **fields: object
) -> dict[str, object]:
    return {
        "session_id": session,
        "hook_event_name": event,
        "relay_seq": sequence,
        **fields,
    }


def _turn(
    store: HookContextStore, n: int, prompt: str, reply: str, s: str = "s"
) -> None:
    store.ingest(_event(s, "UserPromptSubmit", n * 2 - 1, prompt=prompt))
    store.ingest(_event(s, "Stop", n * 2, last_assistant_message=reply))


def test_the_store_pairs_each_prompt_with_the_reply_after_it() -> None:
    store = HookContextStore()
    _turn(store, 1, "fix the importer", "Done.")
    _turn(store, 2, "now the tests", "Passing.")
    assert store.exchanges("s") == (
        Exchange("fix the importer", "Done."),
        Exchange("now the tests", "Passing."),
    )


def test_a_long_session_is_held_whole_with_no_count_limit() -> None:
    store = HookContextStore()
    for n in range(1, 301):
        _turn(store, n, f"q{n}", f"r{n}")
    assert [e.prompt for e in store.exchanges("s")] == [f"q{n}" for n in range(1, 301)]


def test_a_long_prompt_and_reply_are_kept_whole_not_clipped_to_a_snapshot_cap() -> None:
    store = HookContextStore()
    _turn(store, 1, "p" * 4_600, "r" * 4_600)
    (kept,) = store.exchanges("s")
    assert (len(kept.prompt), len(kept.reply)) == (4_600, 4_600)


def test_sessions_keep_their_own_windows() -> None:
    store = HookContextStore()
    _turn(store, 1, "mine", "ok", "a")
    _turn(store, 1, "yours", "ok", "b")
    assert [e.prompt for e in store.exchanges("a")] == ["mine"]


def test_a_slash_command_is_not_an_exchange() -> None:
    store = HookContextStore()
    _turn(store, 1, "fix it", "Done.")
    store.ingest(_event("s", "UserPromptSubmit", 3, prompt="/vox:call"))
    assert [e.prompt for e in store.exchanges("s")] == ["fix it"]


def test_a_paste_is_marked_and_its_content_never_kept() -> None:
    store = HookContextStore()
    paste = "<pasted_content id=1>jfreeman@keble vox % make</pasted_content>"
    _turn(store, 1, f"why? {paste}", "Because.")
    _turn(store, 2, paste, "I see.")
    prompts = [e.prompt for e in store.exchanges("s")]
    assert prompts == ["why? [pasted text omitted]", "[pasted text omitted]"]


def test_an_empty_reply_leaves_the_exchange_unanswered() -> None:
    store = HookContextStore()
    _turn(store, 1, "q", "")
    assert store.exchanges("s") == (Exchange("q", ""),)


def test_an_unknown_session_has_no_exchanges() -> None:
    assert HookContextStore().exchanges("nobody") == ()


def test_exchanges_are_not_part_of_the_snapshot_or_the_durable_checkpoint() -> None:
    store = HookContextStore()
    _turn(store, 1, "q", "r")
    assert "exchanges" not in store.snapshot("s")
    checkpoint = store.checkpoint("s")
    assert checkpoint is not None
    assert "exchanges" not in checkpoint


def test_a_restored_session_starts_with_no_exchanges() -> None:
    store = HookContextStore()
    _turn(store, 1, "q", "r")
    store.restore("s", store.checkpoint("s"))
    assert store.exchanges("s") == ()


def test_a_long_typed_prompt_reaches_the_store_whole() -> None:
    store = HookContextStore()
    thirteen = "\n".join("abcdefghijklm")
    _turn(store, 1, thirteen, "ok")
    assert store.exchanges("s") == (Exchange(thirteen, "ok"),)


def test_a_late_command_does_not_lose_the_reply_it_leaves_behind() -> None:
    store = HookContextStore()
    store.ingest(_event("s", "UserPromptSubmit", 1, prompt="fix it"))
    store.ingest(_event("s", "Stop", 2, last_assistant_message="Done"))
    store.ingest(_event("s", "Stop", 4, last_assistant_message="Recap"))
    store.ingest(_event("s", "UserPromptSubmit", 3, prompt="/vox:recap"))
    assert store.exchanges("s") == (Exchange("fix it", "Done"),)


def test_a_huge_paste_the_hook_cut_is_stored_as_the_note(tmp_path: Path) -> None:
    payload = _event(
        "s",
        "UserPromptSubmit",
        1,
        prompt="fix this <pasted_content>" + "x" * 300_000 + "</pasted_content>",
    )
    staged = HookContextStage.prepare(
        HookIdentity("s", "UserPromptSubmit"), payload, tmp_path
    )
    store = HookContextStore()
    store.ingest({**staged, "relay_seq": 1})
    assert store.exchanges("s") == (Exchange("fix this [pasted text omitted]", ""),)
