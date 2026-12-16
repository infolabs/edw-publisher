"""VK Wall crossposting connector (``wall.post`` / ``wall.edit`` / ``wall.delete``)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import httpx

from .formatter import FormattedPost


class CrosspostError(RuntimeError):
    """Raised when an external channel API returns an error."""


@dataclass
class ConnectorResult:
    external_id: str
    external_url: str
    raw_response: dict[str, Any]


class VKConnector:
    channel = "vk"
    API_BASE = "https://api.vk.com/method"

    def __init__(
        self,
        *,
        group_id: str | int,
        access_token: str,
        api_version: str = "5.199",
        dry_run: bool = False,
        upload_cover: bool = False,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ):
        raw_gid = str(group_id or "").strip().lstrip("-")
        self.abs_group_id = int(raw_gid) if raw_gid.isdigit() else 0
        self.owner_id = -self.abs_group_id
        self.access_token = (access_token or "").strip()
        self.api_version = api_version or "5.199"
        self.dry_run = bool(dry_run)
        self.upload_cover = bool(upload_cover)
        self.timeout = timeout
        self.transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=self.timeout, transport=self.transport)

    def _call(self, method: str, data: dict[str, Any]) -> dict[str, Any]:
        if not self.abs_group_id or not self.access_token:
            raise CrosspostError("VKConnector: не заданы group_id или access_token.")
        payload = {
            **data,
            "access_token": self.access_token,
            "v": self.api_version,
        }
        with self._client() as client:
            resp = client.post(f"{self.API_BASE}/{method}", data=payload)
            resp.raise_for_status()
            body = resp.json()
        if "error" in body:
            err = body["error"]
            raise CrosspostError(
                f"VK API {method} error {err.get('error_code')}: {err.get('error_msg')}"
            )
        return body.get("response") if isinstance(body.get("response"), dict) else {"result": body.get("response")}

    def _upload_wall_photo(self, image_path: str) -> str | None:
        if not image_path or not os.path.isfile(image_path):
            return None
        srv = self._call("photos.getWallUploadServer", {"group_id": self.abs_group_id})
        upload_url = srv.get("upload_url")
        if not upload_url:
            return None
        with self._client() as client, open(image_path, "rb") as fh:
            up_resp = client.post(upload_url, files={"photo": (os.path.basename(image_path), fh)})
            up_resp.raise_for_status()
            up_json = up_resp.json()
        saved = self._call(
            "photos.saveWallPhoto",
            {
                "group_id": self.abs_group_id,
                "photo": up_json.get("photo", ""),
                "server": up_json.get("server", ""),
                "hash": up_json.get("hash", ""),
            },
        )
        items = saved.get("result") if isinstance(saved.get("result"), list) else []
        if not items:
            return None
        ph = items[0]
        return f"photo{ph['owner_id']}_{ph['id']}"

    def _build_attachments(self, post: FormattedPost) -> str:
        parts: list[str] = []
        if self.upload_cover and not self.dry_run and post.image_path:
            photo_att = self._upload_wall_photo(post.image_path)
            if photo_att:
                parts.append(photo_att)
        if post.link_url:
            parts.append(post.link_url)
        return ",".join(parts)

    @staticmethod
    def _parse_post_id(external_id: str) -> int:
        raw = (external_id or "").strip()
        if "_" in raw:
            raw = raw.rsplit("_", 1)[-1]
        if not raw.lstrip("-").isdigit():
            raise CrosspostError(f"Некорректный VK external_id: {external_id!r}")
        return int(raw)

    def publish(self, pub, post: FormattedPost) -> ConnectorResult:
        gid = self.abs_group_id or 1
        if self.dry_run:
            fake_post_id = 100000 + int(pub.pk)
            ext_id = f"-{gid}_{fake_post_id}"
            return ConnectorResult(
                external_id=ext_id,
                external_url=f"https://vk.com/wall{ext_id}",
                raw_response={"dry_run": True, "post_id": fake_post_id},
            )
        attachments = self._build_attachments(post)
        res = self._call(
            "wall.post",
            {
                "owner_id": self.owner_id,
                "from_group": 1,
                "message": post.text,
                "attachments": attachments,
                "guid": f"edwpub:{pub.pk}",
            },
        )
        post_id = int(res["post_id"])
        ext_id = f"{self.owner_id}_{post_id}"
        return ConnectorResult(
            external_id=ext_id,
            external_url=f"https://vk.com/wall{ext_id}",
            raw_response=res,
        )

    def update(self, sync_record, pub, post: FormattedPost) -> ConnectorResult:
        gid = self.abs_group_id or 1
        post_id = self._parse_post_id(sync_record.external_id)
        if self.dry_run:
            ext_id = f"-{gid}_{post_id}"
            return ConnectorResult(
                external_id=ext_id,
                external_url=f"https://vk.com/wall{ext_id}",
                raw_response={"dry_run": True, "updated": True, "post_id": post_id},
            )
        attachments = self._build_attachments(post)
        res = self._call(
            "wall.edit",
            {
                "owner_id": self.owner_id,
                "post_id": post_id,
                "message": post.text,
                "attachments": attachments,
            },
        )
        ext_id = f"{self.owner_id}_{post_id}"
        return ConnectorResult(
            external_id=ext_id,
            external_url=f"https://vk.com/wall{ext_id}",
            raw_response=res,
        )

    def delete(self, sync_record) -> dict[str, Any]:
        post_id = self._parse_post_id(sync_record.external_id)
        if self.dry_run:
            return {"dry_run": True, "deleted": True, "post_id": post_id}
        return self._call(
            "wall.delete",
            {
                "owner_id": self.owner_id,
                "post_id": post_id,
            },
        )
