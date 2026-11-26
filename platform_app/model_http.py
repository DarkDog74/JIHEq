"""Bound a complete model HTTP exchange, including heartbeat-only SSE streams."""
from __future__ import annotations

import asyncio
from typing import Mapping

import httpx


MAX_RESPONSE_BYTES = 4 * 1024 * 1024


async def _post_stream(url: str, body: bytes, headers: Mapping[str, str], seconds: float) -> httpx.Response:
    # asyncio cancellation closes the response/socket. A read timeout alone resets
    # on every heartbeat and cannot bound the overall operation.
    async with asyncio.timeout(seconds):
        async with httpx.AsyncClient(timeout=httpx.Timeout(seconds, connect=min(10.0, seconds)),
                                     follow_redirects=False) as client:
            async with client.stream("POST", url, content=body, headers=headers) as response:
                lines: list[str] = []
                size = 0
                async for line in response.aiter_lines():
                    size += len(line.encode("utf-8")) + 1
                    if size > MAX_RESPONSE_BYTES:
                        raise httpx.DecodingError("Model response exceeds size limit")
                    lines.append(line)
                    if line.startswith("data:") and line[5:].strip() == "[DONE]":
                        lines.append("")
                        break
                return httpx.Response(response.status_code,
                                      headers={"content-type": response.headers.get("content-type", "text/event-stream")},
                                      content=("\n".join(lines) + "\n").encode("utf-8"),
                                      request=response.request)


def post_stream(url: str, body: bytes, headers: Mapping[str, str], seconds: float) -> httpx.Response:
    """Synchronous worker entry point; no detached network threads survive timeout."""
    try:
        return asyncio.run(_post_stream(url, body, headers, seconds))
    except TimeoutError as error:
        raise httpx.ReadTimeout("Model request exceeded total deadline") from error


async def _post_json(url: str, headers: Mapping[str, str], payload: dict, seconds: float) -> httpx.Response:
    async with asyncio.timeout(seconds):
        async with httpx.AsyncClient(timeout=httpx.Timeout(seconds, connect=min(10.0, seconds)),
                                     follow_redirects=False) as client:
            return await client.post(url, headers=headers, json=payload)


def post_json(url: str, *, headers: Mapping[str, str], json: dict, timeout: float) -> httpx.Response:
    try:
        return asyncio.run(_post_json(url, headers, json, timeout))
    except TimeoutError as error:
        raise httpx.ReadTimeout("Model request exceeded total deadline") from error
