# Copyright (C) 2026 Stefano Natangelo
# SPDX-License-Identifier: AGPL-3.0-only
"""Validate the retained portion of a controlled mixed browser answer."""
from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

from core.fetch.admission.provided_fulltext import unpack_ocr_scan_source_ref


def retained_browser_answer(run_dir: str, items: list[dict], provenance: dict) -> tuple[dict, list[dict], str]:
    """Reconstruct exact retained inputs and verify each controlled attachment."""
    source_records = {item["stored_path"]: item for item in provenance["files"]}
    selected = []
    output = []
    root = Path(os.path.abspath(run_dir))
    for original in items:
        item = dict(original)
        paths = [item["file_path"]] if "file_path" in item else []
        if "url" in item and "#callimachus-scan-attachment=" in item["url"]:
            url, scan_path = unpack_ocr_scan_source_ref(item["url"])
            paths.append(scan_path)
            item["ocr_scan_file_path"] = scan_path
            if item.get("found"):
                item["url"] = url
            else:
                item.pop("url")
        for value in paths:
            path = Path(os.path.abspath(value))
            if (os.path.normcase(os.path.realpath(path)) != os.path.normcase(str(path))
                    or os.path.commonpath((str(root), str(path))) != str(root)):
                raise ValueError("retained browser attachment is outside the run")
            info = os.lstat(path)
            if (not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
                raise ValueError("retained browser attachment is not a regular file")
            relative = path.relative_to(root).as_posix()
            record = source_records.get(relative)
            if record is None or path.stat().st_size != record["byte_count"]:
                raise ValueError("retained browser attachment lacks matching admission provenance")
            digest = hashlib.sha256()
            with open(path, "rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            if digest.hexdigest() != record["sha256"]:
                raise ValueError("retained browser attachment changed since admission")
            if record not in selected:
                selected.append(record)
        output.append(item)
    inline = any(isinstance(item.get("text"), str) and item["text"] for item in output)
    ingress = ("controlled_mixed" if selected and inline else "controlled_file" if selected
               else "controlled_inline" if inline else "controlled_metadata")
    return {"items": output}, selected, ingress
