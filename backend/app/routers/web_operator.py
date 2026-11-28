"""API router allowing Mark 1's AI Operator to safely inspect public web URLs."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.services.web_inspector import fetch_and_inspect_webpage

router = APIRouter(prefix="/api/web-operator", tags=["web-operator"])


class InspectUrlRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=500)


@router.post("/inspect-url")
async def inspect_public_url(body: InspectUrlRequest, request: Request) -> dict[str, Any]:
    """Inspect a public HTTPS webpage and return headings, summary snippets, and navigable links."""
    shared_http = getattr(request.app.state, "http_client", None)
    try:
        if shared_http is not None:
            snapshot = await fetch_and_inspect_webpage(body.url, shared_http)
        else:
            async with httpx.AsyncClient() as temp_client:
                snapshot = await fetch_and_inspect_webpage(body.url, temp_client)
        return {"ok": snapshot.blocked_reason is None, **asdict(snapshot)}
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to fetch target URL: {exc}",
        ) from exc
