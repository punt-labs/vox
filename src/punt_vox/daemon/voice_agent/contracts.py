"""Typed options, registration records, and outgoing ElevenLabs messages."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal, NotRequired, TypedDict

if TYPE_CHECKING:
    from punt_vox.daemon.voice_agent.trace import EventTrace

__all__ = ["ClientTool", "SessionOptions"]


@dataclass(frozen=True, slots=True)
class ClientTool:
    """Describe a local client tool whose result the conversation waits for."""

    name: str
    description: str
    # Callers supply arbitrary JSON Schema; the provider allows null for no schema.
    parameters: dict[str, object] | None = None
    # How long the provider waits for the result; None keeps its own default.
    response_timeout_secs: int | None = None

    def _described(self, marker: str | None) -> str:
        if marker is None:
            return self.description
        return f"{self.description}\n\n{marker}"

    def create_body(
        self,
        marker: str | None = None,  # None is the unmarked form the fingerprint hashes.
    ) -> CreateToolConfig:
        """Return the create body of this tool, marked as voxd's if asked."""
        config: CreateToolConfig = {
            "tool_config": {
                "type": "client",
                "name": self.name,
                "description": self._described(marker),
                "expects_response": True,
                "parameters": self.parameters,
            }
        }
        if self.response_timeout_secs is not None:
            config["tool_config"]["response_timeout_secs"] = self.response_timeout_secs
        return config


@dataclass(frozen=True, slots=True)
class SessionOptions:
    """Select the prompt and the registered client-tool schemas for a call."""

    prompt: str
    tool_ids: tuple[str, ...]
    text_only: bool = False
    first_message: str | None = None  # None leaves the agent default in effect.

    def start_message(self) -> SessionStart:
        """Return the initiation message that opens a conversation."""
        message: SessionStart = {
            "type": "conversation_initiation_client_data",
            "conversation_config_override": {
                "agent": {
                    "prompt": {
                        "prompt": self.prompt,
                        "tool_ids": list(self.tool_ids),
                        "tool_ids_strict": True,
                    },
                },
                "conversation": {"text_only": self.text_only},
            },
        }
        if self.first_message is not None:
            message["conversation_config_override"]["agent"]["first_message"] = (
                self.first_message
            )
        return message

    def trace_detail(self) -> dict[str, object]:
        """Return the trace summary of the start message: no prompt text."""
        return {"text_only": self.text_only, "tools": len(self.tool_ids)}


@dataclass(frozen=True, slots=True)
class Registration:
    """Record the remote resources Vox can safely reuse or delete."""

    agent_id: str | None  # Absent before creation and after agent deletion.
    tool_ids: tuple[str, ...]
    configuration_hash: str
    credential_id: str
    # Replaced agents and tools awaiting deletion, retried after each call
    # connects so a slow delete never blocks a call.
    retired_agents: tuple[str, ...] = ()
    retired_tools: tuple[str, ...] = ()
    # What an unfinished replacement has created so far. A finished one empties
    # these; ids still here at the next start belong to a run that died.
    pending_agents: tuple[str, ...] = ()
    pending_tools: tuple[str, ...] = ()

    def remaining(
        self, agents: tuple[str, ...], tools: tuple[str, ...]
    ) -> Registration:
        """Return the record of a teardown that left *agents* and *tools* behind."""
        return replace(
            self,
            agent_id=None,
            tool_ids=(),
            retired_agents=agents,
            retired_tools=tools,
            pending_agents=(),
            pending_tools=(),
        )

    @property
    def orphaned_agents(self) -> tuple[str, ...]:
        """Return the agents nothing will use again: retired, or from a dead run."""
        return (*self.retired_agents, *self.pending_agents)

    @property
    def orphaned_tools(self) -> tuple[str, ...]:
        """Return the tools nothing will use again: retired, or from a dead run."""
        return (*self.retired_tools, *self.pending_tools)

    @property
    def agents(self) -> tuple[str, ...]:
        """Return every agent this record names, current or not."""
        return (
            *self.orphaned_agents,
            *(() if self.agent_id is None else (self.agent_id,)),
        )

    @property
    def tools(self) -> tuple[str, ...]:
        """Return every tool this record names, current or not."""
        return (*self.orphaned_tools, *self.tool_ids)


class ToolConfig(TypedDict):
    type: Literal["client"]
    name: str
    description: str
    expects_response: bool
    # The JSON Schema belongs to the tool author; null means no parameters.
    parameters: dict[str, object] | None
    response_timeout_secs: NotRequired[int]


class CreateToolConfig(TypedDict):
    tool_config: ToolConfig


class _SystemToolParams(TypedDict):
    system_tool_type: Literal["end_call", "skip_turn"]
    # How long Skip turn waits before the agent may speak; -1 waits indefinitely.
    wait_timeout_secs: NotRequired[int]


class SystemTool(TypedDict):
    """One of the provider's built-in tools, run on its side, not by a client."""

    type: Literal["system"]
    name: str
    description: str
    params: _SystemToolParams


class BuiltInTools(TypedDict):
    end_call: SystemTool
    skip_turn: SystemTool


class _RegisteredPrompt(TypedDict):
    prompt: str
    llm: str
    timezone: str
    tool_ids: list[str]
    built_in_tools: BuiltInTools


class _RegisteredAgent(TypedDict):
    first_message: str
    language: str
    prompt: _RegisteredPrompt


class _TTSConfig(TypedDict):
    voice_id: str
    agent_output_audio_format: str


class _TurnConfig(TypedDict):
    turn_timeout: int
    turn_eagerness: str


class _ASRConfig(TypedDict):
    user_input_audio_format: str


class _ClientEvents(TypedDict):
    client_events: list[str]


class _AgentConfig(TypedDict):
    agent: _RegisteredAgent
    tts: _TTSConfig
    asr: _ASRConfig
    turn: _TurnConfig
    conversation: _ClientEvents


class _Privacy(TypedDict):
    record_voice: bool


class _Auth(TypedDict):
    enable_auth: bool


class _PromptPermissions(TypedDict):
    prompt: bool
    tool_ids: bool
    tool_ids_strict: bool


class AgentPermissions(TypedDict):
    prompt: _PromptPermissions
    first_message: NotRequired[bool]


class _TextOnly(TypedDict):
    text_only: bool


class _OverridePermissions(TypedDict):
    agent: AgentPermissions
    conversation: _TextOnly


class _Overrides(TypedDict):
    conversation_config_override: _OverridePermissions


class _PlatformSettings(TypedDict):
    auth: _Auth
    overrides: _Overrides
    privacy: _Privacy


class CreateAgentConfig(TypedDict):
    name: str
    conversation_config: _AgentConfig
    platform_settings: _PlatformSettings


class _PromptOverride(TypedDict):
    prompt: str
    tool_ids: list[str]
    tool_ids_strict: bool


class _AgentOverride(TypedDict):
    prompt: _PromptOverride
    first_message: NotRequired[str]


class _SessionOverride(TypedDict):
    agent: _AgentOverride
    conversation: _TextOnly


class SessionStart(TypedDict):
    type: Literal["conversation_initiation_client_data"]
    conversation_config_override: _SessionOverride


class UserMessage(TypedDict):
    type: Literal["user_message"]
    text: str


class ContextualUpdate(TypedDict):
    type: Literal["contextual_update"]
    text: str


class UserAudio(TypedDict):
    user_audio_chunk: str


class ToolResult(TypedDict):
    type: Literal["client_tool_result"]
    tool_call_id: str
    result: str
    is_error: bool


class Pong(TypedDict):
    type: Literal["pong"]
    event_id: int


type ClientMessage = (
    SessionStart | UserMessage | ContextualUpdate | UserAudio | ToolResult | Pong
)
type CreateConfig = CreateAgentConfig | CreateToolConfig
type OptionalTrace = EventTrace | None  # None disables the opt-in trace sink.
