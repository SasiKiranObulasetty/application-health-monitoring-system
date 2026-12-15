"""URL safety validation for monitored HTTP health probe targets."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse


BLOCKED_HOSTS = {
    "metadata.google.internal",
    "metadata.goog",
    "169.254.169.254",
}

ALLOWED_SCHEMES = {"http", "https"}


class UnsafeTargetURLError(ValueError):
    """Raised when a target URL violates probe safety policies."""


def validate_target_url(url: str, *, allow_local_targets: bool = True) -> str:
    """Validate and normalize an HTTP(S) probe URL against SSRF rules."""
    cleaned = url.strip()
    if not cleaned:
        raise UnsafeTargetURLError("Target URL must not be empty.")

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeTargetURLError("Target URL must use http or https scheme.")

    if parsed.username or parsed.password:
        raise UnsafeTargetURLError("Target URL must not contain embedded credentials.")

    hostname = (parsed.hostname or "").strip().lower()
    if not hostname:
        raise UnsafeTargetURLError("Target URL must include a valid hostname.")

    if hostname in BLOCKED_HOSTS:
        raise UnsafeTargetURLError(f"Target host '{hostname}' is blocked for safety.")

    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_unspecified:
            raise UnsafeTargetURLError(f"Target IP '{hostname}' is not permitted.")
        if not allow_local_targets and (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved):
            raise UnsafeTargetURLError(
                f"Private or loopback IP '{hostname}' is disabled in this environment."
            )
    else:
        if not allow_local_targets and hostname in {"localhost", "localhost.localdomain"}:
            raise UnsafeTargetURLError("Localhost targets are disabled in this environment.")

    return cleaned
