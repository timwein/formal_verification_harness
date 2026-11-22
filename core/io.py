"""Canonical JSON and hashing, so data files and certificates are reproducible."""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256(obj: Any) -> str:
    data = obj if isinstance(obj, (bytes, bytearray)) else (obj if isinstance(obj, str) else canonical(obj)).encode()
    return hashlib.sha256(data).hexdigest()


def write_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, indent=2, sort_keys=False)
        f.write("\n")


def read_json(path: str) -> Any:
    with open(path) as f:
        return json.load(f)


def write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def read_text(path: str) -> str:
    with open(path) as f:
        return f.read()
