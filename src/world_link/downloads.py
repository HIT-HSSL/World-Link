"""Verify pinned artifacts before extracting them into a private staging directory."""

import hashlib
import io
import urllib.request
import zipfile


def extract(url, digest, dest):
    request = urllib.request.Request(
        url, headers={"Accept": "application/octet-stream"}
    )
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = response.read(32 * 1024 * 1024)
            break
        except OSError:
            if attempt:
                raise
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Integration checksum mismatch")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(dest)
