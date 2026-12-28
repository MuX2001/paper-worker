"""Zotero v3 transport for local and web libraries, including stored child PDFs."""

import hashlib
import re
import uuid
from contextlib import contextmanager
from pathlib import Path

import httpx

from .config import ZoteroConfig

LOCAL = "http://127.0.0.1:23119/api/"
WEB = "https://api.zotero.org/"


@contextmanager
def connect(config: ZoteroConfig, log=print):
    local = config.mode == "local"
    if not config.enabled or (not config.library_id and config.library_type == "group"):
        raise ValueError("请检查 Zotero 资料库 ID 和访问凭据")
    library_id = config.library_id or "0"
    if not library_id.isdecimal():
        raise ValueError("Zotero 资料库 ID 必须为数字")
    library = f"{config.library_type}s/{library_id}"
    with httpx.Client(base_url=LOCAL if local else WEB, timeout=45, trust_env=not local) as client:
        if local:
            response = client.get("", timeout=4).raise_for_status()
            server_id = response.headers.get("Zotero-Server-ID")
            if not server_id:
                raise RuntimeError("本地写入需要 Zotero 10 或更高版本")
            client.headers["Zotero-Server-ID"] = server_id
        yield ZoteroAPI(client, library, config, log)


class ZoteroAPI:
    def __init__(self, client, library, config, log):
        self.client = client
        self.library = library
        self.local = config.mode == "local"
        self.key = "" if self.local else config.api_key.get_secret_value()
        self.log = log

    def get(self, path, **params):
        headers = {} if self.local else {"Zotero-API-Key": self.key}
        return (
            self.client.get(f"{self.library}/{path}", params=params, headers=headers)
            .raise_for_status()
            .json()
        )

    def pages(self, path, **params):
        start = 0
        while True:
            items = self.get(path, limit=100, start=start, **params)
            yield from items
            if len(items) < 100:
                return
            start += len(items)

    def _write_key(self):
        if self.key:
            return self.key
        self.log("请在 Zotero 中允许 Paper Worker 写入")
        response = self.client.post(
            "local/authorize", json={"appName": "paper-worker"}, timeout=300
        )
        if response.status_code == 403:
            raise RuntimeError("Zotero 拒绝了写入请求")
        auth = response.raise_for_status().json()
        if auth.get("remember"):
            self.key = auth["key"]
        return auth["key"]

    def write(self, method, path, headers, **kwargs):
        for attempt in range(2):
            response = self.client.request(
                method,
                f"{self.library}/{path}",
                headers={**headers, "Zotero-API-Key": self._write_key()},
                **kwargs,
            )
            # Only retry a rejected authorization. A timed-out write may have succeeded.
            if self.local and response.status_code == 401 and not attempt:
                self.key = ""
                continue
            return response.raise_for_status()

    def create(self, item):
        response = self.write(
            "POST", "items", {"Zotero-Write-Token": uuid.uuid4().hex}, json=[item]
        )
        result = response.json()
        if result.get("failed"):
            raise RuntimeError(f"Zotero 拒绝写入：{result['failed']}")
        key = result.get("success", {}).get("0") or result.get("successful", {}).get("0", {}).get(
            "key"
        )
        if not key:
            raise RuntimeError("Zotero 未返回条目编号，请重新执行以核对书目")
        return key

    def add_collection(self, item, collection):
        current = item["data"].get("collections", [])
        if collection not in current:
            self.write(
                "PATCH",
                f"items/{item['key']}",
                {"If-Unmodified-Since-Version": str(item["version"])},
                json={"collections": [*current, collection]},
            )

    def store_pdf(self, parent: str, pdf: Path) -> tuple[str, str]:
        content = pdf.read_bytes()
        if b"%PDF-" not in content[:1024]:
            raise ValueError("Zotero 附件不是 PDF")
        digest = hashlib.sha256(content).hexdigest()
        md5 = hashlib.md5(content, usedforsecurity=False).hexdigest()
        filename = f"paper-worker-{digest[:16]}.pdf"
        key = None
        for child in self.pages(f"items/{parent}/children"):
            data = child["data"]
            if data.get("linkMode") not in {"imported_file", "imported_url"}:
                continue
            if data.get("md5") == md5:
                self.log("Zotero 已有相同的 PDF 附件")
                return child["key"], digest
            # Resume our own interrupted upload, never replace a different file.
            if data.get("filename") == filename and not data.get("md5"):
                key = child["key"]
        self.log("保存 PDF 到 Zotero")
        if not key:
            key = self.create(
                {
                    "itemType": "attachment",
                    "parentItem": parent,
                    "linkMode": "imported_file",
                    "title": "PDF",
                    "filename": filename,
                    "contentType": "application/pdf",
                }
            )
        path = f"items/{key}/file"
        headers = {"If-None-Match": "*"}
        info = self.write(
            "POST",
            path,
            headers,
            data={
                "md5": md5,
                "filename": filename,
                "filesize": len(content),
                "mtime": pdf.stat().st_mtime_ns // 1_000_000,
                "contentType": "application/pdf",
            },
        ).json()
        if not info.get("exists"):
            upload = info["uploadKey"]
            url = httpx.URL(info["url"])
            if self.local:
                if not re.fullmatch(r"[a-zA-Z0-9]+", upload) or url != httpx.URL(
                    f"{LOCAL}local/uploads/{upload}"
                ):
                    raise RuntimeError("Zotero 本地附件上传地址无效")
            elif url.scheme != "https":
                raise RuntimeError("Zotero 上传地址必须使用 HTTPS")
            body = info["prefix"].encode() + content + info["suffix"].encode()
            # Upload credentials are in the upload grant. Never forward a library API key.
            response = self.client.post(
                url, content=body, headers={"Content-Type": info["contentType"]}, timeout=180
            )
            if response.status_code != 201:
                raise RuntimeError(f"Zotero 附件传输失败（HTTP {response.status_code}），请重试")
            self.write("POST", path, headers, data={"upload": upload})
        saved = self.get(f"items/{key}")["data"]
        if saved.get("md5") != md5 or saved.get("parentItem") != parent:
            raise RuntimeError("Zotero 附件校验失败，请重新同步")
        return key, digest


def list_collections(config: ZoteroConfig) -> dict[str, str]:
    """Return full display paths mapped to keys. Identical paths remain distinguishable."""
    with connect(config) as api:
        rows = {row["key"]: row["data"] for row in api.pages("collections")}
    labels = {}
    for key in rows:
        seen = set()
        names = []
        node = key
        while node:
            if node in seen or node not in rows:
                raise ValueError("Zotero 分类路径不完整，请刷新")
            seen.add(node)
            names.append(rows[node]["name"])
            node = rows[node].get("parentCollection")
        path = "  /  ".join(reversed(names))
        labels.setdefault(path, []).append(key)
    return {
        (label if len(keys) == 1 else f"{label}  [{key}]"): key
        for label, keys in sorted(labels.items(), key=lambda pair: pair[0].casefold())
        for key in keys
    }


def require_collection(config: ZoteroConfig) -> str:
    if not re.fullmatch(r"[A-Za-z0-9]{8}", config.collection_key):
        raise ValueError("请选择 Zotero 目标分类，或设置 zotero.collection_key")
    return config.collection_key
