"""The server answers only this computer: requests must name a local host (or one the user allowed)
and unsafe methods must come from the page itself. See `refusal`."""

from __future__ import annotations

import os

from fastapi import Request

# Names this server answers to. Anything else is refused, so a web page can't
# reach it through a DNS name pointed at 127.0.0.1 ("DNS rebinding").
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def host_name(netloc: str) -> str:
    """'localhost:8000' -> 'localhost', '[::1]:8000' -> '[::1]' (lower case)."""
    netloc = netloc.strip().lower()
    if netloc.startswith("["):
        return netloc.split("]", 1)[0] + "]"
    return netloc.rsplit(":", 1)[0] if netloc.count(":") == 1 else netloc


def env_hosts() -> set[str]:
    """Extra host names from APPLYPILOT_ALLOWED_HOSTS (comma-separated), e.g. a Codespaces address."""
    raw = os.environ.get("APPLYPILOT_ALLOWED_HOSTS", "")
    return {host_name(h) for h in raw.split(",") if h.strip()}


def refusal(request: Request, allowed_hosts: set[str]) -> str | None:
    """Why a request must be refused, or None.

    The server can read your resume and profile, change settings and drive a
    browser, and it has no login. Any web page you visit can send requests to
    http://localhost, so: only answer to local host names, and only accept
    changes (POST etc.) from this app's own page, not from another site.
    """
    host = request.headers.get("host", "")
    if host_name(host) not in allowed_hosts:
        return "This address isn't allowed. Open the app at http://localhost (see APPLYPILOT_ALLOWED_HOSTS)."
    if request.method not in UNSAFE_METHODS:
        return None
    origin = request.headers.get("origin")
    if origin is not None:
        from urllib.parse import urlsplit
        if origin == "null" or urlsplit(origin).netloc.lower() != host.lower():
            return "Request from another site refused"
    elif request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        return "Request from another site refused"
    return None
