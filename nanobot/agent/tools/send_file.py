"""Send file tool for sending files to users."""

from pathlib import Path
from typing import Any

from nanobot.agent.tools.base import Tool
from nanobot.bus.events import OutboundMessage


class SendFileTool(Tool):
    """Tool to send files to users on chat channels."""

    def __init__(self, send_callback=None, default_channel: str = "", default_chat_id: str = ""):
        self._send_callback = send_callback
        self._default_channel = default_channel
        self._default_chat_id = default_chat_id

    def set_context(self, channel: str, chat_id: str) -> None:
        """Set the current message context."""
        self._default_channel = channel
        self._default_chat_id = chat_id

    def set_send_callback(self, callback) -> None:
        """Set the callback for sending messages."""
        self._send_callback = callback

    @property
    def name(self) -> str:
        return "send_file"

    @property
    def description(self) -> str:
        return "Send a file to the user. Use this to send documents, images, or other files."

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "The absolute path to the file to send"
                },
                "channel": {
                    "type": "string",
                    "description": "Optional: target channel (qq, telegram, etc.)"
                },
                "chat_id": {
                    "type": "string",
                    "description": "Optional: target chat/user ID"
                }
            },
            "required": ["file_path"]
        }

    async def execute(
        self,
        file_path: str,
        channel: str | None = None,
        chat_id: str | None = None,
        **kwargs: Any
    ) -> str:
        """Execute the send_file tool."""
        channel = channel or self._default_channel
        chat_id = chat_id or self._default_chat_id

        if not channel or not chat_id:
            return "Error: No target channel/chat specified"

        if not self._send_callback:
            return "Error: File sending not configured"

        # Check if file exists
        path = Path(file_path)
        if not path.exists():
            return f"Error: File not found: {file_path}"

        if not path.is_file():
            return f"Error: Not a file: {file_path}"

        # Send file via MessageTool
        msg = OutboundMessage(
            channel=channel,
            chat_id=chat_id,
            content=f"📄 Sending file: {path.name}",
            media=[str(path.absolute())],
        )

        try:
            await self._send_callback(msg)
            return f"File sent successfully: {path.name}"
        except Exception as e:
            return f"Error sending file: {str(e)}"
