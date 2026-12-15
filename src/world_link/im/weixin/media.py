"""Persist iLink attachments before acknowledging delivery."""

import base64
import hashlib
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

_CDN = "https://novac2c.cdn.weixin.qq.com"
_LIMIT = 128 * 1024 * 1024


async def receive(http: httpx.AsyncClient, item: Mapping, root: Path) -> str:
    media = item.get("media")
    if not isinstance(media, Mapping):
        raise ValueError("missing media")  # noqa: TRY004 - malformed remote payload
    param = media.get("encrypt_query_param")
    if param:
        url = _CDN + "/c2c/download"
        params = {"encrypted_query_param": param}
    else:
        url = media.get("full_url")
        if (
            not isinstance(url, str)
            or not url.startswith(_CDN + "/")
            or urlsplit(url).fragment
        ):
            raise ValueError("unsupported media location")
        params = None
    decrypt = unpad = None
    if item.get("aeskey") or media.get("aes_key"):
        key = (
            bytes.fromhex(item["aeskey"])
            if item.get("aeskey")
            else base64.b64decode(media["aes_key"], validate=True)
        )
        if len(key) == 32:
            key = bytes.fromhex(key.decode("ascii"))
        if len(key) != 16:
            raise ValueError("invalid media key")
        decrypt = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
        unpad = PKCS7(128).unpadder()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    async with http.stream(
        "GET", url, params=params, follow_redirects=False, timeout=60
    ) as response:
        if response.status_code in {400, 403, 404, 410}:
            raise ValueError("media unavailable")
        response.raise_for_status()
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as output:
            tmp = Path(output.name)
        try:
            with tmp.open("wb") as stream:  # noqa: ASYNC230 - bounded streaming writes
                async for chunk in response.aiter_bytes(65536):
                    size += len(chunk)
                    if size > _LIMIT:
                        raise ValueError("media size limit")
                    if decrypt and unpad:
                        chunk = unpad.update(decrypt.update(chunk))
                    digest.update(chunk)
                    stream.write(chunk)
                if decrypt and unpad:
                    tail = unpad.update(decrypt.finalize()) + unpad.finalize()
                    digest.update(tail)
                    stream.write(tail)
                if not stream.tell():
                    raise ValueError("empty media")
                stream.flush()
                os.fsync(stream.fileno())
            name = digest.hexdigest()
            tmp.replace(root / name)
            return "weixin:sha256:" + name
        finally:
            tmp.unlink(missing_ok=True)
