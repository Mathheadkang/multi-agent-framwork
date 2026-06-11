"""WeChat / WeCom adapter — XML parsing + ECHOSTR challenge."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import struct
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import unquote

import httpx
from fastapi import APIRouter, Query, Request
from fastapi.responses import PlainTextResponse
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from ..bus import bus
from ..config import settings
from ..models import EventEnvelope, EventSource, EventType
from .base import ChannelAdapter

logger = logging.getLogger(__name__)


def _check_signature(signature: str, timestamp: str, nonce: str, token: str) -> bool:
    items = sorted([token, timestamp, nonce])
    digest = hashlib.sha1("".join(items).encode()).hexdigest()
    return hmac_compare(digest, signature)


def _check_msg_signature(
    msg_signature: str, timestamp: str, nonce: str, token: str, encrypted: str
) -> bool:
    items = sorted([token, timestamp, nonce, encrypted])
    digest = hashlib.sha1("".join(items).encode()).hexdigest()
    return hmac_compare(digest, msg_signature)


def _check_signature_any_case(signature: str, timestamp: str, nonce: str, token: str) -> bool:
    # Some providers may send uppercase hex digests.
    items = sorted([token, timestamp, nonce])
    digest = hashlib.sha1("".join(items).encode()).hexdigest()
    return hmac_compare(digest.lower(), signature.lower())


def _check_msg_signature_any_case(
    msg_signature: str, timestamp: str, nonce: str, token: str, encrypted: str
) -> bool:
    items = sorted([token, timestamp, nonce, encrypted])
    digest = hashlib.sha1("".join(items).encode()).hexdigest()
    return hmac_compare(digest.lower(), msg_signature.lower())


def _decode_encoding_aes_key(encoding_aes_key: str) -> bytes:
    raw = (encoding_aes_key or "").strip()
    if not raw:
        return b""
    try:
        return base64.b64decode(raw + "=")
    except Exception:
        return b""


def _pkcs7_unpad(data: bytes) -> bytes:
    if not data:
        return b""
    pad = data[-1]
    if pad < 1 or pad > 32:
        raise ValueError("invalid PKCS7 padding")
    return data[:-pad]


def _decrypt_wecom(encrypted_b64: str, aes_key: bytes) -> tuple[str, str]:
    cipher_text = base64.b64decode(encrypted_b64)
    if len(aes_key) != 32:
        raise ValueError("invalid AES key length")
    if len(cipher_text) % 16 != 0:
        raise ValueError("invalid cipher text block size")

    iv = aes_key[:16]
    cipher = Cipher(algorithms.AES(aes_key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    padded = decryptor.update(cipher_text) + decryptor.finalize()
    plain = _pkcs7_unpad(padded)

    if len(plain) < 20:
        raise ValueError("invalid plain text length")

    msg_len = struct.unpack("!I", plain[16:20])[0]
    end = 20 + msg_len
    if end > len(plain):
        raise ValueError("invalid message length")

    msg = plain[20:end].decode("utf-8")
    receive_id = plain[end:].decode("utf-8")
    return msg, receive_id


def hmac_compare(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


class WeChatAdapter(ChannelAdapter):
    source_name = "wechat"

    def __init__(self) -> None:
        self._token = settings.wechat_token
        self._app_id = settings.wechat_app_id
        self._app_secret = settings.wechat_app_secret
        self._agent_id = settings.wechat_agent_id
        self._encoding_aes_key = settings.wechat_encoding_aes_key
        self._encoding_key_bytes = _decode_encoding_aes_key(self._encoding_aes_key)
        self._client = httpx.AsyncClient(timeout=10)
        self._access_token: str = ""

    def get_router(self) -> APIRouter:
        router = APIRouter()

        @router.get("/adapters/wechat/webhook")
        async def wechat_verify(
            signature: str = Query(""),
            msg_signature: str = Query(""),
            timestamp: str = Query(""),
            nonce: str = Query(""),
            echostr: str = Query(""),
        ) -> PlainTextResponse:
            # WeCom doc mode: verify msg_signature(token,timestamp,nonce,echostr) and decrypt echostr.
            if msg_signature and self._encoding_key_bytes and echostr:
                encrypted = unquote(echostr)
                if not _check_msg_signature(
                    msg_signature, timestamp, nonce, self._token, encrypted
                ):
                    return PlainTextResponse("invalid", status_code=401)

                try:
                    plain, receive_id = _decrypt_wecom(encrypted, self._encoding_key_bytes)
                    if self._app_id and receive_id and receive_id != self._app_id:
                        logger.warning(
                            "WeCom verify receive_id mismatch: expected=%s got=%s",
                            self._app_id,
                            receive_id,
                        )
                    return PlainTextResponse(plain)
                except Exception as exc:
                    logger.error("WeCom echostr decrypt failed: %s", exc)
                    return PlainTextResponse("invalid", status_code=401)

            if _check_signature(signature, timestamp, nonce, self._token):
                return PlainTextResponse(echostr)
            return PlainTextResponse("invalid", status_code=401)

        @router.post("/adapters/wechat/webhook")
        async def wechat_message(
            request: Request,
            signature: str = Query(""),
            msg_signature: str = Query(""),
            timestamp: str = Query(""),
            nonce: str = Query(""),
        ) -> PlainTextResponse:
            events: list[EventEnvelope] = []

            body = await request.body()

            # WeCom encrypted callback mode: signature includes encrypted payload in <Encrypt>.
            if msg_signature and self._encoding_key_bytes:
                encrypted = self._extract_encrypt_from_outer_xml(body)
                if encrypted:
                    if not _check_msg_signature_any_case(
                        msg_signature, timestamp, nonce, self._token, encrypted
                    ):
                        logger.warning(
                            "WeCom POST signature mismatch (encrypted mode): timestamp=%s nonce=%s",
                            timestamp,
                            nonce,
                        )
                        return PlainTextResponse("invalid", status_code=401)

                    try:
                        plain_xml, receive_id = _decrypt_wecom(encrypted, self._encoding_key_bytes)
                        if self._app_id and receive_id and receive_id != self._app_id:
                            logger.warning(
                                "WeCom message receive_id mismatch: expected=%s got=%s",
                                self._app_id,
                                receive_id,
                            )
                        events = self._parse_plain_xml(plain_xml.encode("utf-8"))
                    except Exception as exc:
                        logger.error("WeCom message decrypt failed: %s", exc)
                        return PlainTextResponse("invalid", status_code=401)
                else:
                    # Compatibility/plaintext fallback: some callback tools send msg_signature
                    # query param but no <Encrypt> wrapper.
                    if not _check_signature_any_case(msg_signature, timestamp, nonce, self._token):
                        logger.warning(
                            "WeCom POST signature mismatch (plaintext fallback): timestamp=%s nonce=%s",
                            timestamp,
                            nonce,
                        )
                        return PlainTextResponse("invalid", status_code=401)
                    events = self._parse_plain_xml(body)

            else:
                verify_sig = signature or msg_signature
                if not _check_signature_any_case(verify_sig, timestamp, nonce, self._token):
                    logger.warning(
                        "WeChat POST signature mismatch (legacy mode): timestamp=%s nonce=%s",
                        timestamp,
                        nonce,
                    )
                    return PlainTextResponse("invalid", status_code=401)
                events = self._parse_plain_xml(body)

            for event in events:
                await bus.publish(event)
            # WeCom docs allow returning an empty body for async handling.
            return PlainTextResponse("")

        return router

    async def parse_inbound(self, request: Request) -> list[EventEnvelope]:
        body = await request.body()
        return self._parse_plain_xml(body)

    def _extract_encrypt_from_outer_xml(self, body: bytes) -> str:
        try:
            root = ET.fromstring(body.decode("utf-8"))
        except ET.ParseError as exc:
            logger.error("WeCom outer XML parse error: %s", exc)
            return ""
        return (root.findtext("Encrypt", "") or "").strip()

    def _parse_plain_xml(self, body: bytes) -> list[EventEnvelope]:
        try:
            root = ET.fromstring(body.decode("utf-8"))
        except ET.ParseError as exc:
            logger.error("WeChat XML parse error: %s", exc)
            return []

        msg_type = root.findtext("MsgType", "")
        from_user = root.findtext("FromUserName", "")
        content = root.findtext("Content", "")
        agent_id = (root.findtext("AgentID", "") or "").strip()

        if msg_type not in ("text", "event"):
            return []

        event_type = EventType.message
        if msg_type == "event":
            event_type = EventType.system
        elif content.startswith("/"):
            event_type = EventType.command

        raw_dict = {child.tag: child.text for child in root}
        return [
            EventEnvelope(
                source=EventSource.wechat,
                event_type=event_type,
                # Reply target should be the sender in WeCom/WeChat callbacks.
                channel_id=from_user,
                user_id=from_user,
                user_display_name=from_user,
                text=content or None,
                metadata={"agent_id": agent_id} if agent_id else {},
                raw=raw_dict,
            )
        ]

    async def send_message(
        self, channel_id: str, text: str, **kwargs: Any
    ) -> bool:
        token = await self._get_access_token()
        if not token:
            return False

        is_wecom = bool(self._app_id and self._app_id.startswith("ww"))
        if is_wecom:
            runtime_agent_id = str(kwargs.get("agent_id") or self._agent_id or "").strip()
            if not runtime_agent_id:
                logger.error("WeCom send requires WECHAT_AGENT_ID")
                return False
            try:
                agent_id = int(runtime_agent_id)
            except ValueError:
                logger.error("Invalid WeCom agent id: %s", runtime_agent_id)
                return False
            url = "https://qyapi.weixin.qq.com/cgi-bin/message/send"
            payload = {
                "touser": channel_id,
                "msgtype": "text",
                "agentid": agent_id,
                "text": {"content": text},
                "safe": 0,
            }
        else:
            url = "https://api.weixin.qq.com/cgi-bin/message/custom/send"
            payload = {
                "touser": channel_id,
                "msgtype": "text",
                "text": {"content": text},
            }
        try:
            resp = await self._client.post(
                url, json=payload, params={"access_token": token}
            )
            data = resp.json()
            if data.get("errcode", 0) != 0:
                logger.error("WeChat send error: %s", data)
                return False
            return True
        except Exception as exc:
            logger.error("WeChat send failed: %s", exc)
            return False

    async def _get_access_token(self) -> str:
        if self._access_token:
            return self._access_token
        if not self._app_id or not self._app_secret:
            logger.warning("WeChat app credentials not configured")
            return ""

        is_wecom = bool(self._app_id.startswith("ww"))
        if is_wecom:
            url = "https://qyapi.weixin.qq.com/cgi-bin/gettoken"
            params = {
                "corpid": self._app_id,
                "corpsecret": self._app_secret,
            }
        else:
            url = "https://api.weixin.qq.com/cgi-bin/token"
            params = {
                "grant_type": "client_credential",
                "appid": self._app_id,
                "secret": self._app_secret,
            }
        try:
            resp = await self._client.get(url, params=params)
            data = resp.json()
            self._access_token = data.get("access_token", "")
            if not self._access_token:
                logger.error("WeChat token fetch returned no access_token: %s", data)
            return self._access_token
        except Exception as exc:
            logger.error("WeChat token fetch failed: %s", exc)
            return ""
