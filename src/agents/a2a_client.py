"""A2A: agent-to-agent delegation, distinct from MCP (agent-to-tool).

MCP -- an agent calls a tool (read_file, run_tests, propose_patch).
A2A -- an agent delegates a whole task to another agent: the supervisor
       routes a task to a specialist, and the engineering agent delegates
       patch review to the security agent.

In this prototype, transport is in-process: every agent runs in the same
Python process, so each delegate_*/route_* method just calls the target
agent directly. In production, each method's body is exactly where the A2A
Python SDK's transport would go instead -- everything above and below this
class is unaffected by that swap; callers only ever see this same
delegate_*(...) -> result interface.
"""

from __future__ import annotations

from src.agents.security_agent import SecurityAgent
from src.agents.supervisor_agent import SupervisorAgent
from src.models.schemas import RoutingDecision, SecurityVerdict


class A2AClient:
    def __init__(
        self,
        security_agent: SecurityAgent | None = None,
        supervisor_agent: SupervisorAgent | None = None,
    ) -> None:
        self._security_agent = security_agent or SecurityAgent()
        self._supervisor_agent = supervisor_agent or SupervisorAgent()

    async def delegate_security_review(self, patch: dict) -> SecurityVerdict:
        # --- A2A transport boundary ---
        # Production: send `patch` as an A2A task to the security agent's
        # server and await its returned artifact instead of calling it
        # in-process.
        return await self._security_agent.review(patch)

    async def route_task(self, task: str) -> RoutingDecision:
        # --- A2A discovery boundary ---
        # Production: query an A2A agent registry/discovery service for the
        # specialist agents currently available and their declared
        # capabilities, then route based on that instead of a hardcoded
        # SupervisorAgent instance.
        return await self._supervisor_agent.route(task)

    async def delegate_engineering_task(self, task: str, config: dict) -> dict:
        # --- A2A transport boundary ---
        # Production: send `task` as an A2A task request to the engineering
        # agent's A2A server and await its returned final-state artifact,
        # instead of running the harness graph in-process.
        from src.harness.runner import run_harness

        return await run_harness(task, config)
