"""Resolve document dependencies once and group root causes by material."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Callable

from extractors import (
    MultipleRequiredDocumentsError, RequiredDocumentNotFoundError,
    get_extractor_spec, select_input_documents,
)


def check_materials(parsed: Path, item_ids: list[str], is_parse_failed: Callable[[str], bool]):
    groups: dict[str, dict] = {}
    blocked: dict[str, list[str]] = {}
    cache: dict[tuple, tuple[str, list[str]]] = {}
    severity = {"available": 0, "missing": 1, "parse_failed": 2, "ambiguous": 3}
    for item_id in item_ids:
        spec = get_extractor_spec(item_id)
        for keywords, suffixes in zip(spec.document_requirements, spec.document_requirement_file_suffixes, strict=True):
            label = "、".join(Path(k).stem if Path(k).suffix in {".md", ".json"} else k for k in keywords)
            key = (keywords, suffixes, spec.input_mode)
            if key not in cache:
                try:
                    if spec.input_mode == "unit_directory":
                        paths = tuple(parsed / name for name in keywords if (parsed / name).is_file())
                        if len(paths) != len(keywords):
                            raise RequiredDocumentNotFoundError("材料缺失", requirement=label)
                    else:
                        single = replace(spec, document_name_contains=keywords, file_suffixes=suffixes,
                                         additional_document_name_groups=(), additional_document_file_suffix_groups=())
                        paths = select_input_documents(single, parsed)
                    state, files = "available", [str(p.relative_to(parsed)) for p in paths]
                except RequiredDocumentNotFoundError:
                    state, files = ("parse_failed" if is_parse_failed(label) else "missing"), []
                except MultipleRequiredDocumentsError:
                    state, files = "ambiguous", []
                cache[key] = state, files
            state, files = cache[key]
            group = groups.setdefault(label, {"material": label, "status": "available", "files": [], "affected_items": [], "blocked_items": []})
            if severity[state] > severity[group["status"]]:
                group["status"] = state
            group["files"] = sorted(set(group["files"]) | set(files))
            if item_id not in group["affected_items"]:
                group["affected_items"].append(item_id)
            if state != "available":
                blocked.setdefault(item_id, []).append(label)
                if item_id not in group["blocked_items"]:
                    group["blocked_items"].append(item_id)
    messages = {"available": "材料可用", "missing": "材料缺失或未被识别", "parse_failed": "原始材料解析失败", "ambiguous": "匹配到多份材料，需人工确认"}
    for group in groups.values():
        group["message"] = messages[group["status"]]
    return list(groups.values()), blocked
