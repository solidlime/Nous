"""アトミックなファイル書き込み。"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from nous.infrastructure.logging.structured import get_logger

logger = get_logger(__name__)


def write_text_atomic(
    path: str | Path,
    text: str,
    *,
    mkdir: bool = False,
    backup: bool = False,
) -> None:
    target = Path(path)
    if mkdir:
        target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        if backup and target.exists():
            try:
                shutil.copyfile(target, target.with_name(target.name + ".bak"))
            except OSError:
                logger.warning("atomic write backup failed path=%s", target, exc_info=True)
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def write_json_atomic(
    path: str | Path,
    data: Any,
    *,
    mkdir: bool = False,
    backup: bool = False,
    indent: int = 2,
) -> None:
    write_text_atomic(
        path,
        json.dumps(data, indent=indent, ensure_ascii=False),
        mkdir=mkdir,
        backup=backup,
    )
