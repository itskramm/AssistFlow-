import asyncio

import httpx

from app.main import app


async def preflight(origin):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.options("/api/me", headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        })


def test_local_origin_preflight_is_allowed():
    response = asyncio.run(preflight("http://localhost:3000"))
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_unknown_origin_preflight_is_denied():
    response = asyncio.run(preflight("https://untrusted.example"))
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers
