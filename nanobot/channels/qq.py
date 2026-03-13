"""QQ channel implementation using botpy SDK."""

from __future__ import annotations

import asyncio
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from loguru import logger

from nanobot.bus.events import OutboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.channels.base import BaseChannel
from nanobot.config.schema import QQConfig

try:
    import botpy
    from botpy.message import C2CMessage, GroupMessage

    QQ_AVAILABLE = True
except ImportError:
    QQ_AVAILABLE = False
    botpy = None
    C2CMessage = None
    GroupMessage = None

if TYPE_CHECKING:
    from botpy.message import C2CMessage, GroupMessage


async def upload_to_tmp_link(file_content: bytes, filename: str, timeout: int = 30) -> str | None:
    """Upload file to file sharing service and return URL, or None if failed."""
    # Try ImgBB first (with provided API key)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            # ImgBB API with user's API key
            response = await client.post(
                "https://api.imgbb.com/1/upload",
                data={"key": "7baef765c9e7b2427526f493c8305aa8"},
                files={"image": (filename, file_content)},
            )
            
            if response.status_code == 200:
                data = response.json()
                if data.get("success"):
                    url = data["data"]["url"]
                    logger.info("Successfully uploaded to ImgBB: {}", url)
                    return url
            
            logger.warning("ImgBB upload failed: {}", response.text[:200])
    except Exception as e:
        logger.error("Failed to upload to ImgBB: {}", e)
    
    # Try sm.ms as backup
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                "https://sm.ms/api/v2/upload",
                files={"smfile": (filename, file_content)},
            )
            
            if response.status_code == 200:
                data = response.json()
                if data.get("success"):
                    url = data["data"]["url"]
                    logger.info("Successfully uploaded to sm.ms: {}", url)
                    return url
                elif data.get("code") == "image_repeated":
                    url = data["images"]
                    logger.info("Image already exists on sm.ms: {}", url)
                    return url
            
            logger.warning("sm.ms upload failed: {}", response.text[:200])
    except Exception as e:
        logger.error("Failed to upload to sm.ms: {}", e)
    
    # All services failed, return None
    logger.warning("All file upload services failed, will send file info instead")
    return None


def _make_bot_class(channel: "QQChannel") -> "type[botpy.Client]":
    """Create a botpy Client subclass bound to the given channel."""
    intents = botpy.Intents(public_messages=True, direct_message=True)

    class _Bot(botpy.Client):
        def __init__(self):
            # Disable botpy's file log — nanobot uses loguru; default "botpy.log" fails on read-only fs
            super().__init__(intents=intents, ext_handlers=False)

        async def on_ready(self):
            logger.info("QQ bot ready: {}", self.robot.name)

        async def on_c2c_message_create(self, message: "C2CMessage"):
            await channel._on_message(message, is_group=False)

        async def on_group_at_message_create(self, message: "GroupMessage"):
            await channel._on_message(message, is_group=True)

        async def on_direct_message_create(self, message):
            await channel._on_message(message, is_group=False)

    return _Bot


class QQChannel(BaseChannel):
    """QQ channel using botpy SDK with WebSocket connection."""

    name = "qq"

    def __init__(self, config: QQConfig, bus: MessageBus):
        super().__init__(config, bus)
        self.config: QQConfig = config
        self._client: "botpy.Client | None" = None
        self._processed_ids: deque = deque(maxlen=1000)
        self._msg_seq: int = 1  # 消息序列号，避免被 QQ API 去重
        self._chat_type_cache: dict[str, str] = {}

    async def start(self) -> None:
        """Start the QQ bot."""
        if not QQ_AVAILABLE:
            logger.error("QQ SDK not installed. Run: pip install qq-botpy")
            return

        if not self.config.app_id or not self.config.secret:
            logger.error("QQ app_id and secret not configured")
            return

        self._running = True
        BotClass = _make_bot_class(self)
        self._client = BotClass()
        logger.info("QQ bot started (C2C & Group supported)")
        await self._run_bot()

    async def _run_bot(self) -> None:
        """Run the bot connection with auto-reconnect."""
        while self._running:
            try:
                await self._client.start(appid=self.config.app_id, secret=self.config.secret)
            except Exception as e:
                logger.warning("QQ bot error: {}", e)
            if self._running:
                logger.info("Reconnecting QQ bot in 5 seconds...")
                await asyncio.sleep(5)

    async def stop(self) -> None:
        """Stop the QQ bot."""
        self._running = False
        if self._client:
            try:
                await self._client.close()
            except Exception:
                pass
        logger.info("QQ bot stopped")

    async def send(self, msg: OutboundMessage) -> None:
        """Send a message through QQ."""
        if not self._client:
            logger.warning("QQ client not initialized")
            return

        try:
            msg_id = msg.metadata.get("message_id")
            self._msg_seq += 1
            msg_type = self._chat_type_cache.get(msg.chat_id, "c2c")
            
            # Send media files if present
            if msg.media:
                for media_path in msg.media:
                    tmp_url = None
                    try:
                        # Determine file type
                        path = Path(media_path)
                        if not path.exists():
                            logger.error("Media file not found: {}", media_path)
                            continue
                        
                        suffix = path.suffix.lower()
                        file_type = 1  # image
                        if suffix in ['.mp4', '.avi', '.mov']:
                            file_type = 2  # video
                        elif suffix in ['.mp3', '.wav', '.m4a']:
                            file_type = 3  # audio
                        elif suffix in ['.pdf', '.docx', '.pptx', '.xlsx']:
                            file_type = 4  # file
                        
                        # Read file content
                        with open(path, 'rb') as f:
                            file_content = f.read()
                        
                        # Try to upload to temp service
                        tmp_url = await upload_to_tmp_link(file_content, path.name)
                        
                        if tmp_url:
                            # Upload file to QQ server
                            if msg_type == "group":
                                upload_media = await self._client.api.post_group_file(
                                    group_openid=msg.chat_id,
                                    file_type=file_type,
                                    url=tmp_url
                                )
                            else:
                                upload_media = await self._client.api.post_c2c_file(
                                    openid=msg.chat_id,
                                    file_type=file_type,
                                    url=tmp_url
                                )
                            
                            # Send file message
                            if msg_type == "group":
                                await self._client.api.post_group_message(
                                    group_openid=msg.chat_id,
                                    msg_type=7,  # Rich media message
                                    msg_id=msg_id,
                                    msg_seq=self._msg_seq,
                                    media=upload_media
                                )
                            else:
                                await self._client.api.post_c2c_message(
                                    openid=msg.chat_id,
                                    msg_type=7,  # Rich media message
                                    msg_id=msg_id,
                                    msg_seq=self._msg_seq,
                                    media=upload_media
                                )
                            
                            logger.info("Sent QQ media file via temp service: {}", path.name)
                        else:
                            # Upload failed, send file info instead
                            file_size = path.stat().st_size / 1024  # KB
                            file_info = f"📁 文件已保存\n文件名: {path.name}\n路径: {media_path}\n大小: {file_size:.1f} KB"
                            
                            if msg_type == "group":
                                await self._client.api.post_group_message(
                                    group_openid=msg.chat_id,
                                    msg_type=2,
                                    markdown={"content": file_info},
                                    msg_id=msg_id,
                                    msg_seq=self._msg_seq,
                                )
                            else:
                                await self._client.api.post_c2c_message(
                                    openid=msg.chat_id,
                                    msg_type=2,
                                    markdown={"content": file_info},
                                    msg_id=msg_id,
                                    msg_seq=self._msg_seq,
                                )
                            logger.info("Sent QQ file info (upload failed): {}", path.name)
                        
                    except Exception as e:
                        logger.error("Error sending QQ media {}: {}", media_path, e)
            
            # Send text content if present
            if msg.content:
                if msg_type == "group":
                    await self._client.api.post_group_message(
                        group_openid=msg.chat_id,
                        msg_type=2,
                        markdown={"content": msg.content},
                        msg_id=msg_id,
                        msg_seq=self._msg_seq,
                    )
                else:
                    await self._client.api.post_c2c_message(
                        openid=msg.chat_id,
                        msg_type=2,
                        markdown={"content": msg.content},
                        msg_id=msg_id,
                        msg_seq=self._msg_seq,
                    )
        except Exception as e:
            logger.error("Error sending QQ message: {}", e)

    async def _on_message(self, data: "C2CMessage | GroupMessage", is_group: bool = False) -> None:
        """Handle incoming message from QQ."""
        try:
            # Dedup by message ID
            if data.id in self._processed_ids:
                return
            self._processed_ids.append(data.id)

            content = (data.content or "").strip()
            if not content:
                return

            if is_group:
                chat_id = data.group_openid
                user_id = data.author.member_openid
                self._chat_type_cache[chat_id] = "group"
            else:
                chat_id = str(getattr(data.author, 'id', None) or getattr(data.author, 'user_openid', 'unknown'))
                user_id = chat_id
                self._chat_type_cache[chat_id] = "c2c"

            await self._handle_message(
                sender_id=user_id,
                chat_id=chat_id,
                content=content,
                metadata={"message_id": data.id},
            )
        except Exception:
            logger.exception("Error handling QQ message")
