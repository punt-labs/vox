"""The client tools every call registers with its agent."""

from __future__ import annotations

from typing import ClassVar, final

from punt_vox.voxd.voice_agent.contracts import ClientTool
from punt_vox.voxd.voice_call.handoff_tool_spec import HandoffToolSpec
from punt_vox.voxd.voice_call.lookup.tools import PROVIDER_DEADLINE_S

__all__ = ["ToolCatalog"]


@final
class ToolCatalog:
    """The tools are the same on every call, so one registered agent serves all."""

    __slots__ = ()
    _ID: ClassVar[dict[str, object]] = {
        "type": "string",
        "description": (
            "A worker_id a tool returned, or a spoken worker label from this "
            "call's opener"
        ),
    }

    @staticmethod
    def _schema(properties: dict[str, object], *required: str) -> dict[str, object]:
        return {"type": "object", "properties": properties, "required": list(required)}

    TOOLS: ClassVar[tuple[ClientTool, ...]] = (
        ClientTool(
            "start_worker",
            "Start one persistent coding worker per task in an allowlisted repository.",
            _schema(
                {
                    "task": {"type": "string", "description": "The task, verbatim"},
                    "project": {
                        "type": "string",
                        "description": "Absolute repository path; omit if only one",
                    },
                },
                "task",
            ),
        ),
        ClientTool(
            "steer_worker",
            "Pass the person's words verbatim to a running worker.",
            _schema(
                {
                    "worker_id": _ID,
                    "words": {"type": "string", "description": "Words, verbatim"},
                    "choice": {
                        "type": "string",
                        "enum": ["approve", "deny"],
                        "description": (
                            "Required for permission_prompt: approve=yes, deny=no. "
                            "Also pass prompt_seq for the question you asked. "
                            "Omit for ordinary input."
                        ),
                    },
                    "prompt_seq": {
                        "type": "integer",
                        "minimum": 1,
                        "description": (
                            "Required with choice: seq of the permission prompt you "
                            "asked the person about, from the voxd update or "
                            "worker_status. Never substitute a newer prompt's seq."
                        ),
                    },
                    "urgent": {
                        "type": "boolean",
                        "description": "Interrupt the worker's current step first",
                    },
                },
                "worker_id",
                "words",
            ),
        ),
        ClientTool(
            "worker_status",
            "Report one worker's state (working, blocked, idle or finished), the "
            "tool it is running, the files it is touching, any open failure, how "
            "long since it last reported, and its latest progress.",
            _schema({"worker_id": _ID}, "worker_id"),
        ),
        ClientTool("list_workers", "List every worker and its state.", _schema({})),
        ClientTool(
            "stop_worker",
            "Stop a worker. Its branch and worktree are kept.",
            _schema({"worker_id": _ID}, "worker_id"),
        ),
        ClientTool(
            "remain_silent",
            "Stay quiet: the person is not talking to you or asked for quiet.",
            _schema({}),
        ),
        ClientTool(
            "search_web",
            "Search the web for current facts and news. Returns a few short, "
            "quoted results.",
            _schema(
                {"query": {"type": "string", "description": "What to search for"}},
                "query",
            ),
            response_timeout_secs=PROVIDER_DEADLINE_S,
        ),
        ClientTool(
            "read_docs",
            "Ask a question about a public code repository's documentation. "
            "Returns a short, quoted answer. Infer the repository owner/name "
            "yourself for well-known projects; never ask the person for an owner "
            "or a name you can work out.",
            _schema(
                {
                    "repo": {
                        "type": "string",
                        "description": (
                            "Public repository as owner/name, such as "
                            "modelcontextprotocol/python-sdk. A plain name is "
                            "looked up for you; if unsure, call search_web first"
                        ),
                    },
                    "question": {"type": "string", "description": "The question"},
                },
                "repo",
                "question",
            ),
            response_timeout_secs=PROVIDER_DEADLINE_S,
        ),
        ClientTool(
            "session_history",
            "Read back this call's own coding session, read-only: what the person "
            "asked and what was answered. action recent (default) returns a page "
            "of exchanges, newest first, 10 by default, with older_before to page "
            "back; action search returns the exchanges matching every word of "
            "query. Call it before answering anything about what we have done, "
            "what is done or what is open, and for anything older than your notes.",
            _schema(
                {
                    "action": {
                        "type": "string",
                        "enum": ["recent", "search"],
                        "description": "recent (default) or search",
                    },
                    "query": {
                        "type": "string",
                        "description": "Words to find; required for search",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 100,
                        "description": "Exchanges to return; 10 by default",
                    },
                    "before": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "older_before of the last result, to page back",
                    },
                },
            ),
        ),
        HandoffToolSpec.TOOL,
    )
