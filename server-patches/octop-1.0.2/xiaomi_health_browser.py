"""Refresh Xiaomi Health credentials from a logged-in Chromium session."""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
import websocket

LOGIN_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/159.0.0.0 Safari/537.36"
)
LOGIN_URL = "https://account.xiaomi.com/pass/serviceLogin"


def _cookie_header(cookies: dict[str, str]) -> str:
    return "; ".join(f"{name}={value}" for name, value in cookies.items())


def _cdp_cookies(cdp_url: str) -> list[dict[str, Any]]:
    pages = httpx.get(f"{cdp_url.rstrip('/')}/json", timeout=5.0).json()
    page = next(
        (
            item
            for item in pages
            if item.get("type") == "page"
            and "account.xiaomi.com" in str(item.get("url") or "")
        ),
        None,
    )
    if page is None:
        raise RuntimeError("no logged-in account.xiaomi.com page found")
    connection = websocket.create_connection(
        page["webSocketDebuggerUrl"],
        timeout=10.0,
    )
    try:
        connection.send(
            json.dumps(
                {
                    "id": 1,
                    "method": "Network.getAllCookies",
                    "params": {},
                }
            )
        )
        while True:
            message = json.loads(connection.recv())
            if message.get("id") == 1:
                return message.get("result", {}).get("cookies", [])
    finally:
        connection.close()


def refresh_health_session(
    cdp_url: str | None = None,
) -> dict[str, str]:
    """Return fresh Mi Health session fields from the server browser."""
    cdp_url = cdp_url or os.environ.get("OCTOP_XIAOMI_BROWSER_CDP")
    if not cdp_url:
        raise RuntimeError("OCTOP_XIAOMI_BROWSER_CDP is not configured")

    cookies = {
        str(cookie["name"]): str(cookie["value"])
        for cookie in _cdp_cookies(cdp_url)
        if cookie.get("domain") == ".account.xiaomi.com"
        and cookie.get("name")
        and cookie.get("value") is not None
        and cookie.get("name") not in {"serviceToken", "pass_ua"}
    }
    if not cookies.get("passToken") or not cookies.get("deviceId"):
        raise RuntimeError("browser session is missing passToken or deviceId")

    header = _cookie_header(cookies)
    with httpx.Client(follow_redirects=False, timeout=25.0) as client:
        login = client.get(
            LOGIN_URL,
            params={"_json": "true", "sid": "miothealth"},
            headers={
                "User-Agent": LOGIN_USER_AGENT,
                "Cookie": header,
            },
        )
        login.raise_for_status()
        text = login.text
        if text.startswith("&&&START&&&"):
            text = text[len("&&&START&&&"):]
        payload = json.loads(text)
        if (
            payload.get("code") != 0
            or not payload.get("ssecurity")
            or not payload.get("userId")
            or not payload.get("cUserId")
            or not payload.get("location")
        ):
            raise RuntimeError(
                "Xiaomi browser session did not return a full health login"
            )

        redirect = client.get(
            str(payload["location"]),
            headers={
                "User-Agent": LOGIN_USER_AGENT,
                "Cookie": header,
            },
        )
        redirect.raise_for_status()

    service_token = ""
    for value in redirect.headers.get_list("set-cookie"):
        name, separator, cookie_value = value.split(";", 1)[0].partition("=")
        if separator and name.strip() == "serviceToken" and cookie_value:
            service_token = cookie_value.strip()
            break
    if not service_token:
        raise RuntimeError("Xiaomi STS did not return a serviceToken")

    return {
        "xiaomi_user_id": str(payload["userId"]),
        "c_user_id": str(payload["cUserId"]),
        "service_token": service_token,
        "ssecurity": str(payload["ssecurity"]),
    }
