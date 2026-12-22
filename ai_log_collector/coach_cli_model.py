"""LangChain chat adapter for the coach's fixed, read-only MCP workflows."""

from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from .coach_backend import run_cli


class CoachCLIModel(BaseChatModel):
    provider: str
    cli_model: str
    model_name: str

    @property
    def _llm_type(self):
        return "self-study-cli"

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        names = [tool.name for tool in tools]
        if names and (
            names != [tool_choice]
            or tool_choice not in {"read_attempt", "read_goal_brief", "read_profile_evidence"}
        ):
            raise ValueError("Unsupported tool binding for the learning coach.")
        return self.bind(forced_read=tool_choice, **kwargs)

    def _generate(
        self, messages, stop=None, run_manager=None, *, forced_read=None, response_format=None, **kwargs
    ):
        if forced_read:
            # Middleware requires exactly this no-argument read. LangGraph executes
            # the real MCP tool and passes its ToolMessage into the next model turn.
            message = AIMessage(
                content="", tool_calls=[{"name": forced_read, "args": {}, "id": str(uuid4())}]
            )
        else:
            dialogue = [{"role": m.type, "content": m.content} for m in messages if m.content]
            schema = (response_format or {}).get("json_schema", {}).get("schema")
            message = AIMessage(content=run_cli(self.provider, self.cli_model, dialogue, schema))
        return ChatResult(generations=[ChatGeneration(message=message)])
