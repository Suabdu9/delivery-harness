"""Client for a Sim Hours order's `world` block: calls the world's MCP tools
(view, ask_person, mark_build_complete, report_change_live, practice_reset, and the
domain's scenario services) using the factory_token (authoring/build-time) or the
app_token (live service calls during the shift).

Keeps one persistent MCP session per token (instead of reconnecting per call) so a
burst of deliveries, each needing several service calls, stays well inside its
deadline.
"""
import asyncio
import json

from .mcpclient import mcp_session


class World:
    def __init__(self, world: dict):
        self.mcp_url = world["mcp_url"]
        self.factory_token = world.get("factory_token")
        self.app_token = world.get("app_token")
        self.webhook_secret = world.get("webhook_secret")
        self.inbound_url = world.get("inbound_url")
        self.inbound_secret = world.get("inbound_secret")
        self.expires_at = world.get("expires_at")

        self._cms = {}      # token -> opened async-context-manager
        self._sessions = {}  # token -> ClientSession
        self._locks = {}     # token -> asyncio.Lock
        self._tools_cache = {}  # token -> {name: input_schema}

    async def _get_session(self, token):
        if token not in self._sessions:
            cm = mcp_session(self.mcp_url, token)
            session = await cm.__aenter__()
            self._cms[token] = cm
            self._sessions[token] = session
            self._locks[token] = asyncio.Lock()
        return self._sessions[token]

    async def list_tool_schemas(self, token=None):
        token = token or self.factory_token
        if token not in self._tools_cache:
            session = await self._get_session(token)
            async with self._locks[token]:
                res = await session.list_tools()
            self._tools_cache[token] = {t.name: t.input_schema for t in res.tools}
        return self._tools_cache[token]

    async def _call(self, token, tool, args=None, timeout=30.0):
        """Call on the shared session, bounded in time. If it hangs or fails,
        drop that session (it may be dead, or bound to another asyncio task) and
        retry once on a one-shot session opened in this task. Larkspur attempt 1:
        report_change_live on a shared session hung with no timeout and the
        change was never reported live until done by hand. Writes are safe to
        retry: service writes carry idempotency keys, and the world's own
        release calls are idempotent for the same version."""
        try:
            session = await self._get_session(token)
            async with self._locks[token]:
                res = await asyncio.wait_for(session.call_tool(tool, args or {}), timeout)
            return _extract(res)
        except Exception:  # noqa: BLE001
            self._sessions.pop(token, None)
            self._cms.pop(token, None)   # never awaited here: closing it from this task can hang
            return await self._call_fresh(token, tool, args, timeout)

    async def _call_fresh(self, token, tool, args=None, timeout=30.0):
        async with mcp_session(self.mcp_url, token) as s:
            res = await asyncio.wait_for(s.call_tool(tool, args or {}), timeout)
        return _extract(res)

    async def close(self):
        for token, cm in list(self._cms.items()):
            try:
                await cm.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass
        self._cms.clear()
        self._sessions.clear()

    # --- factory-token (authoring) calls ---
    async def view(self):
        return await self._call(self.factory_token, "view")

    async def ask_person(self, persona_id: str, question: str):
        return await self._call(self.factory_token, "ask_person", {"persona_id": persona_id, "question": question})

    # Release calls are rare and decide whether a build or change counts as
    # live: always on their own one-shot session, opened in the calling task.
    async def mark_build_complete(self, order_id: str, release: dict):
        return await self._call_with_retry("mark_build_complete", {"order_id": order_id, "release": release})

    async def report_change_live(self, order_id: str, version: str, commit_sha=None, endpoints=None):
        args = {"order_id": order_id, "version": version}
        if commit_sha:
            args["commit_sha"] = commit_sha
        if endpoints:
            args["endpoints"] = endpoints
        return await self._call_with_retry("report_change_live", args)

    async def _call_with_retry(self, tool, args, attempts=3):
        last = None
        for i in range(attempts):
            try:
                return await self._call_fresh(self.factory_token, tool, args, timeout=30.0)
            except Exception as e:  # noqa: BLE001
                last = e
                await asyncio.sleep(2 * (i + 1))
        raise RuntimeError(f"{tool} failed after {attempts} attempts: {last}")

    async def practice_reset(self):
        return await self._call(self.factory_token, "practice_reset")

    # --- service calls: factory_token during build/discovery (practice copy),
    #     app_token during the live shift ---
    async def call_practice_service(self, tool: str, args: dict):
        return await self._call(self.factory_token, tool, args)

    async def call_service(self, tool: str, args: dict):
        return await self._call(self.app_token, tool, args)


def _extract(call_tool_result):
    """Pull a plain python object out of an MCP CallToolResult."""
    sc = getattr(call_tool_result, "structuredContent", None)
    if sc:
        return sc
    out = []
    for c in call_tool_result.content:
        text = getattr(c, "text", None)
        if text is not None:
            out.append(text)
    if len(out) == 1:
        try:
            return json.loads(out[0])
        except Exception:
            return out[0]
    return out
