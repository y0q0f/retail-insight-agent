import json

from ..agent import PlanningContext
from .dataset import MockReply

MODEL_ID = "scripted-agent-planner-v1"


class ScriptedPlanner:
    """Replay authored provider responses without consulting reference outputs."""

    def __init__(self):
        self.reply: MockReply | None = None

    def set_reply(self, reply: MockReply) -> None:
        self.reply = reply

    def classify(self, context: PlanningContext) -> str:
        assert self.reply is not None
        return self.reply.intent.model_dump_json(exclude_unset=True)

    def build_query_plan(self, context: PlanningContext) -> str:
        assert self.reply is not None and self.reply.query is not None
        return json.dumps(self.reply.query, ensure_ascii=False)

    def build_task_plan(self, context: PlanningContext) -> str:
        assert self.reply is not None and self.reply.task is not None
        return self.reply.task.model_dump_json(exclude_unset=True)
