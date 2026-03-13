"""ACPX tool for interacting with coding agents via ACP protocol."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from loguru import logger

from nanobot.agent.tools.base import Tool

if TYPE_CHECKING:
    from nanobot.config.schema import ACPXConfig


class ACPXTool(Tool):
    """
    Tool to interact with coding agents via Agent Client Protocol (ACP).

    Uses acpx CLI to communicate with coding agents like OpenCode, Codex, Claude Code, etc.
    Supports persistent sessions, task cancellation, and status queries.
    """

    DEFAULT_AGENT = "opencode"
    DEFAULT_TIMEOUT = 300
    MAX_OUTPUT_LEN = 20000

    def __init__(
        self,
        config: ACPXConfig | None = None,
        working_dir: str | None = None,
    ):
        self.config = config
        self.default_agent = config.default_agent if config else self.DEFAULT_AGENT
        self.default_timeout = config.timeout if config else self.DEFAULT_TIMEOUT
        self.default_permissions = config.default_permissions if config else "approve-reads"
        self.format = config.format if config else "json"
        self.ttl = config.ttl if config else 300
        self.working_dir = working_dir
        self._acpx_path = self._find_acpx()

    def _find_acpx(self) -> str:
        """Find acpx executable, preferring npx."""
        if shutil.which("acpx"):
            return "acpx"
        return "npx"

    def _build_base_cmd(self, cwd: str | None = None, permissions: str | None = None) -> list[str]:
        """Build base acpx command with common flags."""
        cmd = [self._acpx_path]
        if self._acpx_path == "npx":
            cmd.extend(["acpx@latest"])
        
        cmd.extend(["--format", self.format])
        if self.format == "json":
            cmd.append("--json-strict")
        
        perm = permissions or self.default_permissions
        if perm == "approve-all":
            cmd.append("--approve-all")
        elif perm == "approve-reads":
            cmd.append("--approve-reads")
        elif perm == "deny-all":
            cmd.append("--deny-all")
        
        cmd.extend(["--ttl", str(self.ttl)])
        
        if cwd:
            cmd.extend(["--cwd", cwd])
        
        if self.config and self.config.auth_policy == "skip":
            cmd.extend(["--auth-policy", "skip"])
        
        return cmd

    @property
    def name(self) -> str:
        return "acpx"

    @property
    def description(self) -> str:
        return (
            "Interact with coding agents (OpenCode, Codex, Claude Code, etc.) via ACP protocol. "
            "Use this to delegate coding tasks to specialized agents. "
            "Supports persistent sessions, task cancellation, and status queries."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["prompt", "session", "cancel", "status"],
                    "description": "Action to perform: prompt (send task), session (manage sessions), cancel (stop task), status (check state)",
                },
                "prompt": {
                    "type": "string",
                    "description": "The task/prompt to send to the agent (required for 'prompt' action)",
                },
                "agent": {
                    "type": "string",
                    "description": "Agent to use: opencode, codex, claude, cursor, pi, gemini (default: opencode)",
                },
                "session_name": {
                    "type": "string",
                    "description": "Named session for parallel workstreams (e.g., 'backend', 'frontend')",
                },
                "session_action": {
                    "type": "string",
                    "enum": ["new", "list", "show", "close", "ensure", "history"],
                    "description": "Session management action (for 'session' action)",
                },
                "timeout": {
                    "type": "integer",
                    "description": f"Timeout in seconds (default: {self.DEFAULT_TIMEOUT})",
                    "minimum": 10,
                    "maximum": 3600,
                },
                "cwd": {
                    "type": "string",
                    "description": "Working directory for the agent (defaults to current workspace)",
                },
                "no_wait": {
                    "type": "boolean",
                    "description": "Queue prompt and return immediately (fire-and-forget)",
                },
            },
            "required": ["action"],
        }

    async def execute(
        self,
        action: str,
        prompt: str | None = None,
        agent: str | None = None,
        session_name: str | None = None,
        session_action: str | None = None,
        timeout: int | None = None,
        cwd: str | None = None,
        no_wait: bool = False,
        **kwargs: Any,
    ) -> str:
        """Execute acpx command."""
        agent = agent or self.default_agent
        timeout = timeout or self.default_timeout
        work_dir = cwd or self.working_dir or os.getcwd()

        if action == "prompt":
            return await self._do_prompt(prompt, agent, session_name, timeout, work_dir, no_wait)
        elif action == "session":
            return await self._do_session(agent, session_name, session_action, work_dir)
        elif action == "cancel":
            return await self._do_cancel(agent, session_name, work_dir)
        elif action == "status":
            return await self._do_status(agent, session_name, work_dir)
        else:
            return f"Error: Unknown action '{action}'"

    async def _do_prompt(
        self,
        prompt: str | None,
        agent: str,
        session_name: str | None,
        timeout: int,
        cwd: str,
        no_wait: bool,
    ) -> str:
        """Send a prompt to the agent."""
        if not prompt:
            return "Error: 'prompt' is required for 'prompt' action"

        cmd = self._build_base_cmd(cwd)
        cmd.append(agent)

        if session_name:
            cmd.extend(["-s", session_name])

        if no_wait:
            cmd.append("--no-wait")

        cmd.extend(["prompt", prompt])

        return await self._run_command(cmd, timeout)

    async def _do_session(
        self,
        agent: str,
        session_name: str | None,
        session_action: str | None,
        cwd: str,
    ) -> str:
        """Manage sessions."""
        if not session_action:
            session_action = "list"

        cmd = self._build_base_cmd(cwd)
        cmd.append(agent)
        cmd.extend(["sessions", session_action])

        if session_name:
            if session_action in ("new", "ensure", "close", "show"):
                cmd.extend(["--name", session_name])
            elif session_action != "list":
                cmd.append(session_name)

        return await self._run_command(cmd, 30)

    async def _do_cancel(
        self,
        agent: str,
        session_name: str | None,
        cwd: str,
    ) -> str:
        """Cancel running task."""
        cmd = self._build_base_cmd(cwd)
        cmd.append(agent)

        if session_name:
            cmd.extend(["-s", session_name])

        cmd.append("cancel")

        return await self._run_command(cmd, 30)

    async def _do_status(
        self,
        agent: str,
        session_name: str | None,
        cwd: str,
    ) -> str:
        """Get session status."""
        cmd = self._build_base_cmd(cwd)
        cmd.append(agent)

        if session_name:
            cmd.extend(["-s", session_name])

        cmd.append("status")

        return await self._run_command(cmd, 30)

    async def _run_command(self, cmd: list[str], timeout: int) -> str:
        """Run acpx command and return formatted result."""
        logger.debug("Running acpx: {}", " ".join(cmd))

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=timeout,
                )
            except asyncio.TimeoutError:
                process.kill()
                try:
                    await asyncio.wait_for(process.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
                return f"Error: Command timed out after {timeout} seconds"

            stdout_text = stdout.decode("utf-8", errors="replace").strip()
            stderr_text = stderr.decode("utf-8", errors="replace").strip()

            if process.returncode != 0:
                error_msg = stderr_text or stdout_text or f"Exit code: {process.returncode}"
                return f"Error: {error_msg}"

            if not stdout_text:
                return "(no output)"

            return self._format_output(stdout_text, stderr_text)

        except FileNotFoundError:
            return "Error: acpx not found. Install with: npm install -g acpx"
        except Exception as e:
            return f"Error executing acpx: {str(e)}"

    def _format_output(self, stdout: str, stderr: str) -> str:
        """Format acpx JSON output for readability."""
        result_parts = []

        try:
            lines = stdout.strip().split("\n")
            parsed_events = []

            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                    parsed_events.append(event)
                except json.JSONDecodeError:
                    result_parts.append(line)

            if parsed_events:
                result_parts.append(self._format_events(parsed_events))

        except Exception:
            result_parts.append(stdout)

        if stderr:
            stderr_lines = [l for l in stderr.split("\n") if l.strip() and not l.startswith("npm")]
            if stderr_lines:
                result_parts.append(f"[stderr]\n" + "\n".join(stderr_lines[:5]))

        result = "\n".join(result_parts)

        if len(result) > self.MAX_OUTPUT_LEN:
            result = result[:self.MAX_OUTPUT_LEN] + f"\n... (truncated, {len(result) - self.MAX_OUTPUT_LEN} more chars)"

        return result

    def _format_events(self, events: list[dict]) -> str:
        """Format parsed JSON events into readable text."""
        output_parts = []
        final_content = None
        tool_calls = []

        for event in events:
            event_type = event.get("type", "")
            stream = event.get("stream", "")

            if stream == "prompt":
                if event_type == "thinking":
                    thinking = event.get("thinking", "")
                    if thinking:
                        output_parts.append(f"[thinking] {thinking[:200]}{'...' if len(thinking) > 200 else ''}")
                elif event_type == "tool_call":
                    title = event.get("title", "tool")
                    status = event.get("status", "")
                    output_parts.append(f"[tool] {title} ({status})")
                    tool_calls.append(title)
                elif event_type == "content":
                    content = event.get("content", "")
                    if content:
                        final_content = content
                elif event_type == "end_turn":
                    reason = event.get("stopReason", "done")
                    if reason == "cancelled":
                        output_parts.append("[cancelled]")
                    else:
                        output_parts.append(f"[{reason}]")

            elif stream == "session":
                output_parts.append(self._format_session_event(event))

        if final_content:
            output_parts.insert(0, "")
            output_parts.insert(0, final_content)

        return "\n".join(output_parts)

    def _format_session_event(self, event: dict) -> str:
        """Format session-related events."""
        event_type = event.get("type", "")
        session_id = event.get("sessionId", "")[:8]

        if event_type == "session_created":
            return f"[session] Created: {session_id}"
        elif event_type == "session_loaded":
            return f"[session] Loaded: {session_id}"
        elif event_type == "session_closed":
            return f"[session] Closed: {session_id}"
        elif event_type == "sessions_list":
            sessions = event.get("sessions", [])
            if not sessions:
                return "[session] No active sessions"
            lines = ["[session] Active sessions:"]
            for s in sessions[:10]:
                name = s.get("name", "default")
                sid = s.get("sessionId", "")[:8]
                status = "closed" if s.get("closed") else "active"
                lines.append(f"  - {name} ({sid}) [{status}]")
            return "\n".join(lines)
        else:
            return f"[session] {event_type}: {session_id}"
