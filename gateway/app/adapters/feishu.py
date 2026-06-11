"""Feishu (Lark) adapter — event deserialization + URL verification challenge."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from urllib.parse import urlparse
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ..bus import bus
from ..config import settings
from ..models import EventEnvelope, EventSource, EventType
from .base import ChannelAdapter

logger = logging.getLogger(__name__)


def _resolve_api_base(domain: str) -> str:
    normalized = (domain or "feishu").strip().lower()
    if normalized == "lark":
        return "https://open.larksuite.com/open-apis"
    if normalized == "feishu":
        return "https://open.feishu.cn/open-apis"

    # Allow a custom API host for advanced/self-hosted gateways.
    if normalized.startswith("https://"):
        parsed = urlparse(normalized)
        host = parsed.netloc
        if host:
            return f"{parsed.scheme}://{host}/open-apis"
    return "https://open.feishu.cn/open-apis"


def _is_signature_valid(headers: dict[str, str], body_bytes: bytes, encrypt_key: str) -> bool:
    if not encrypt_key:
        return True

    timestamp = headers.get("x-lark-request-timestamp", "")
    nonce = headers.get("x-lark-request-nonce", "")
    signature = headers.get("x-lark-signature", "")
    if not timestamp or not nonce or not signature:
        return False

    payload_text = body_bytes.decode("utf-8")
    computed = hashlib.sha256(f"{timestamp}{nonce}{encrypt_key}{payload_text}".encode("utf-8")).hexdigest()
    return hmac.compare_digest(computed, signature)


def _decrypt_feishu(encrypt_key: str, ciphertext: str) -> dict:
    """AES-256-CBC decrypt Feishu encrypted event."""
    key = hashlib.sha256(encrypt_key.encode()).digest()
    raw = base64.b64decode(ciphertext)
    iv, data = raw[:16], raw[16:]
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
    decryptor = cipher.decryptor()
    decrypted = decryptor.update(data) + decryptor.finalize()
    # Remove PKCS7 padding
    pad_len = decrypted[-1]
    decrypted = decrypted[:-pad_len]
    return json.loads(decrypted)


class FeishuAdapter(ChannelAdapter):
    source_name = "feishu"

    def __init__(self) -> None:
        self._app_id = settings.feishu_app_id
        self._app_secret = settings.feishu_app_secret
        self._api_base = _resolve_api_base(settings.feishu_domain)
        self._verification_token = settings.feishu_verification_token
        self._encrypt_key = settings.feishu_encrypt_key
        self._client = httpx.AsyncClient(timeout=10)
        self._tenant_token: str = ""

    def get_router(self) -> APIRouter:
        router = APIRouter()

        @router.post("/adapters/feishu/webhook")
        async def feishu_webhook(request: Request) -> dict:
            body_bytes = await request.body()
            headers = {k.lower(): v for k, v in request.headers.items()}

            if not _is_signature_valid(headers, body_bytes, self._encrypt_key):
                logger.warning("Feishu signature validation failed")
                return JSONResponse(status_code=401, content={"msg": "invalid signature"})

            try:
                payload: dict = json.loads(body_bytes.decode("utf-8"))
            except json.JSONDecodeError:
                logger.warning("Feishu webhook payload is not valid JSON")
                return JSONResponse(status_code=400, content={"msg": "invalid json"})

            # Decrypt if encrypted
            if "encrypt" in payload and self._encrypt_key:
                payload = _decrypt_feishu(self._encrypt_key, payload["encrypt"])

            # URL verification challenge
            if payload.get("type") == "url_verification":
                return {"challenge": payload.get("challenge", "")}

            # Token verification
            header = payload.get("header", {})
            token = header.get("token") or payload.get("token", "")
            if self._verification_token and token != self._verification_token:
                logger.warning("Feishu token mismatch")
                return JSONResponse(status_code=401, content={"msg": "invalid token"})

            events = self._parse_payload(payload)
            for event in events:
                await bus.publish(event)
            return {"msg": "success"}

        return router

    async def parse_inbound(self, request: Request) -> list[EventEnvelope]:
        payload: dict = await request.json()
        if "encrypt" in payload and self._encrypt_key:
            payload = _decrypt_feishu(self._encrypt_key, payload["encrypt"])
        return self._parse_payload(payload)

    def _parse_payload(self, payload: dict) -> list[EventEnvelope]:
        event = payload.get("event", {})
        header = payload.get("header", {})
        event_type_str = header.get("event_type", "")

        if event_type_str != "im.message.receive_v1":
            return []

        msg = event.get("message", {})
        sender = event.get("sender", {})
        content_str = msg.get("content", "{}")

        try:
            content_obj = json.loads(content_str)
            text = content_obj.get("text", "")
        except Exception:
            text = content_str

        event_type = EventType.command if text.startswith("/") else EventType.message
        chat_id = msg.get("chat_id", "")
        user_id = sender.get("sender_id", {}).get("open_id", "")

        return [
            EventEnvelope(
                source=EventSource.feishu,
                event_type=event_type,
                channel_id=chat_id,
                user_id=user_id,
                user_display_name=user_id,
                text=text or None,
                raw=payload,
            )
        ]

    async def send_message(
        self, channel_id: str, text: str, **kwargs: Any
    ) -> bool:
        token = await self._get_tenant_token()
        if not token:
            return False
        url = f"{self._api_base}/im/v1/messages"
        headers = {"Authorization": f"Bearer {token}"}
        payload = {
            "receive_id": channel_id,
            "msg_type": "text",
            "content": json.dumps({"text": text}),
        }
        try:
            resp = await self._client.post(
                url,
                json=payload,
                headers=headers,
                params={"receive_id_type": "chat_id"},
            )
            data = resp.json()
            if data.get("code", 0) != 0:
                logger.error("Feishu send error: %s", data)
                return False
            return True
        except Exception as exc:
            logger.error("Feishu send failed: %s", exc)
            return False

    async def _get_tenant_token(self) -> str:
        if self._tenant_token:
            return self._tenant_token
        if not self._app_id or not self._app_secret:
            logger.warning("Feishu app credentials not configured")
            return ""
        url = f"{self._api_base}/auth/v3/tenant_access_token/internal"
        try:
            resp = await self._client.post(
                url,
                json={"app_id": self._app_id, "app_secret": self._app_secret},
            )
            data = resp.json()
            self._tenant_token = data.get("tenant_access_token", "")
            return self._tenant_token
        except Exception as exc:
            logger.error("Feishu token fetch failed: %s", exc)
            return ""
