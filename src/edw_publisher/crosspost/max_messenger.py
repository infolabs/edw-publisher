"""MAX Messenger Bot API connector (``platform-api2.max.ru``) with Минцифры РФ CA support."""
from __future__ import annotations

import os
from typing import Any

import httpx

from .formatter import FormattedPost
from .vk import ConnectorResult, CrosspostError


class MaxConnector:
    channel = "max"

    def __init__(
        self,
        *,
        chat_id: str | int,
        access_token: str,
        base_url: str = "https://platform-api2.max.ru",
        ca_bundle: str = "",
        dry_run: bool = False,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.chat_id = str(chat_id or "").strip()
        self.access_token = (access_token or "").strip()
        self.base_url = (base_url or "https://platform-api2.max.ru").rstrip("/")
        self.ca_bundle = (ca_bundle or "").strip()
        self.dry_run = bool(dry_run)
        self.timeout = timeout
        self.transport = transport

    def _verify_tls(self) -> bool | str:
        if self.ca_bundle and os.path.exists(self.ca_bundle):
            return self.ca_bundle
        return True

    def _client(self) -> httpx.Client:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": self.access_token,
        }
        return httpx.Client(
            timeout=self.timeout,
            verify=self._verify_tls(),
            headers=headers,
            transport=self.transport,
        )

    @staticmethod
    def _payload(post: FormattedPost) -> dict[str, Any]:
        attachments: list[dict[str, Any]] = []
        if post.link_url:
            attachments.append({
                "type": "inline_keyboard",
                "payload": {
                    "buttons": [[{
                        "type": "link",
                        "text": post.button_label or "Читать на сайте",
                        "url": post.link_url,
                    }]],
                },
            })
        return {
            "text": post.text,
            "format": "markdown",
            "attachments": attachments,
        }

    @staticmethod
    def _extract_mid(body: dict[str, Any]) -> str:
        msg = body.get("message") if isinstance(body.get("message"), dict) else body
        inner = msg.get("body") if isinstance(msg.get("body"), dict) else {}
        mid = inner.get("mid") or msg.get("mid") or msg.get("message_id") or body.get("mid")
        if not mid:
            raise CrosspostError(f"MAX API не вернул идентификатор сообщения (mid): {body}")
        return str(mid)

    def publish(self, pub, post: FormattedPost) -> ConnectorResult:
        cid = self.chat_id or "dry"
        if self.dry_run:
            mid = f"max.mid.{pub.pk}"
            return ConnectorResult(
                external_id=mid,
                external_url=f"https://max.ru/chats/{cid}/{mid}",
                raw_response={"dry_run": True, "mid": mid},
            )
        if not self.chat_id or not self.access_token:
            raise CrosspostError("MaxConnector: не заданы chat_id или access_token.")
        with self._client() as client:
            resp = client.post(
                f"{self.base_url}/messages",
                params={"chat_id": self.chat_id, "access_token": self.access_token},
                json=self._payload(post),
            )
            if resp.status_code >= 400:
                raise CrosspostError(f"MAX API POST /messages HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
        mid = self._extract_mid(data)
        ext_url = data.get("url") or f"https://max.ru/chats/{self.chat_id}/{mid}"
        return ConnectorResult(external_id=mid, external_url=ext_url, raw_response=data)

    def update(self, sync_record, pub, post: FormattedPost) -> ConnectorResult:
        mid = (sync_record.external_id or "").strip()
        if not mid:
            raise CrosspostError("MaxConnector.update: пустой external_id.")
        cid = self.chat_id or "dry"
        if self.dry_run:
            return ConnectorResult(
                external_id=mid,
                external_url=sync_record.external_url or f"https://max.ru/chats/{cid}/{mid}",
                raw_response={"dry_run": True, "updated": True, "mid": mid},
            )
        if not self.access_token:
            raise CrosspostError("MaxConnector: не задан access_token.")
        with self._client() as client:
            resp = client.put(
                f"{self.base_url}/messages",
                params={"message_id": mid, "access_token": self.access_token},
                json=self._payload(post),
            )
            if resp.status_code >= 400:
                raise CrosspostError(f"MAX API PUT /messages HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json() if resp.content else {"success": True}
        return ConnectorResult(
            external_id=mid,
            external_url=sync_record.external_url or f"https://max.ru/chats/{cid}/{mid}",
            raw_response=data,
        )

    def delete(self, sync_record) -> dict[str, Any]:
        mid = (sync_record.external_id or "").strip()
        if not mid:
            raise CrosspostError("MaxConnector.delete: пустой external_id.")
        if self.dry_run:
            return {"dry_run": True, "deleted": True, "mid": mid}
        if not self.access_token:
            raise CrosspostError("MaxConnector: не задан access_token.")
        with self._client() as client:
            resp = client.delete(
                f"{self.base_url}/messages",
                params={"message_id": mid, "access_token": self.access_token},
            )
            if resp.status_code >= 400:
                raise CrosspostError(f"MAX API DELETE /messages HTTP {resp.status_code}: {resp.text[:300]}")
            return resp.json() if resp.content else {"success": True}
