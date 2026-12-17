import asyncio
import json
import logging
from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.llm import LLMClient
from app.agent.pending import PendingAction, PendingStore
from app.agent.prompts import build_system_prompt
from app.agent.tools import TOOLS, ToolExecutor
from app.db.models import AgentMessage
from app.services import spaces as space_service
from app.services.permissions import Ctx

log = logging.getLogger(__name__)
KEEP_MESSAGES = 40
MAX_MESSAGE_CHARS = 2000


@dataclass(slots=True)
class AgentReply:
    text: str
    confirmations: list[PendingAction] = field(default_factory=list)
    changed_space: bool = False
    failed: bool = False


class Agent:
    def __init__(
        self,
        llm: LLMClient,
        pending: PendingStore,
        history_limit: int = 10,
        max_iterations: int = 5,
        timeout: float = 60.0,
    ) -> None:
        self.llm = llm
        self.pending = pending
        self.history_limit = history_limit
        self.max_iterations = max_iterations
        self.timeout = timeout

    async def _history(self, session: AsyncSession, ctx: Ctx) -> list[dict]:
        rows = await session.scalars(
            select(AgentMessage)
            .where(AgentMessage.user_id == ctx.user.id, AgentMessage.space_id == ctx.space.id)
            .order_by(AgentMessage.id.desc())
            .limit(self.history_limit)
        )
        return [{"role": m.role, "content": m.content} for m in reversed(list(rows))]

    async def _remember(self, session: AsyncSession, ctx: Ctx, role: str, content: str) -> None:
        session.add(
            AgentMessage(user_id=ctx.user.id, space_id=ctx.space.id, role=role, content=content[:MAX_MESSAGE_CHARS])
        )
        await session.flush()

    async def _trim(self, session: AsyncSession, ctx: Ctx) -> None:
        keep = (
            select(AgentMessage.id)
            .where(AgentMessage.user_id == ctx.user.id)
            .order_by(AgentMessage.id.desc())
            .limit(KEEP_MESSAGES)
        )
        await session.execute(
            delete(AgentMessage).where(AgentMessage.user_id == ctx.user.id, AgentMessage.id.not_in(keep))
        )

    async def run(self, session: AsyncSession, ctx: Ctx, text: str) -> AgentReply:
        text = text.strip()[:MAX_MESSAGE_CHARS]
        members = await space_service.list_members(session, ctx.space.id)
        messages = [{"role": "system", "content": build_system_prompt(ctx, members)}]
        messages += await self._history(session, ctx)
        messages.append({"role": "user", "content": text})
        executor = ToolExecutor(session, ctx, self.pending)
        try:
            reply = await asyncio.wait_for(self._loop(messages, executor), timeout=self.timeout)
        except TimeoutError:
            log.warning("agent timeout for user %s", ctx.user.id)
            return AgentReply(text="", confirmations=executor.confirmations, failed=True)
        except Exception:
            log.exception("agent failed for user %s", ctx.user.id)
            return AgentReply(text="", confirmations=executor.confirmations, failed=True)

        await self._remember(session, ctx, "user", text)
        await self._remember(session, executor.ctx, "assistant", reply)
        await self._trim(session, ctx)
        return AgentReply(text=reply, confirmations=executor.confirmations, changed_space=executor.changed_space)

    async def _loop(self, messages: list[dict], executor: ToolExecutor) -> str:
        for _ in range(self.max_iterations):
            response = await self.llm.chat(messages, TOOLS)
            if not response.tool_calls:
                return (response.content or "").strip()
            messages.append(
                {
                    "role": "assistant",
                    "content": response.content,
                    "tool_calls": [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {
                                "name": c.name,
                                "arguments": c.raw_arguments or json.dumps(c.arguments),
                            },
                        }
                        for c in response.tool_calls
                    ],
                }
            )
            for call in response.tool_calls:
                result = await executor.run(call.name, call.arguments)
                log.info("tool %s -> %s", call.name, "error" if "error" in result else "ok")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result, ensure_ascii=False, default=str),
                    }
                )
        messages.append({"role": "system", "content": "Tool limit reached. Summarize what was done so far."})
        response = await self.llm.chat(messages, [])
        return (response.content or "").strip()
