"""Lightweight stdlib-only OAuth 2.1 + PKCE (S256) provider for Velpane's MCP server.

Implements the MCP Authorization discovery and handshake stack so clients like
the Gemini web app (Custom Connectors) can connect over ngrok or a reverse proxy:
  - RFC 9728 Protected Resource Metadata (/.well-known/oauth-protected-resource/mcp)
  - RFC 8414 Authorization Server Metadata (/.well-known/oauth-authorization-server)
  - RFC 7591 Dynamic Client Registration (/oauth/register) with client cap & rate limit
  - RFC 8707 Resource Indicator validation & audience-bound short-lived tokens (1h TTL)
  - OAuth 2.1 Authorization Code + PKCE S256 (/oauth/authorize, /oauth/token)
  - RFC 9207 Authorization Server Issuer Identification (iss pinned to trusted base URL)

Public issuer/resource identity is pinned exclusively to the trusted configured
tunnel URL (or 127.0.0.1:<port> locally) — untrusted X-Forwarded-Host/Host headers
are never accepted. Consent approval uses a short-lived, single-use local pairing
code (5-minute TTL, max 5 attempts) displayed locally by Velpane.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit, urlunsplit

_PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")
_PAIRING_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # unambiguous Base32-like chars

ACCESS_TOKEN_TTL_SEC = 3600  # 1 hour (short-lived per MCP security guidance)
REFRESH_TOKEN_TTL_SEC = 86400 * 14  # 14 days (single-use rotating refresh tokens)
AUTH_CODE_TTL_SEC = 300  # 5 minutes
PAIRING_TTL_SEC = 300  # 5 minutes
PAIRING_MAX_ATTEMPTS = 5
MAX_REGISTERED_CLIENTS = 32
MAX_REGISTRATIONS_PER_HOUR = 10
MAX_PENDING_CONSENTS = 5
MAX_PAIRINGS_PER_10M = 10
SUPPORTED_TOKEN_AUTH_METHODS = ("none", "client_secret_post", "client_secret_basic")
SUPPORTED_SCOPES = ("coaching",)


def normalize_public_base(url: str) -> str:
    """Validate and normalize a trusted scheme://host[:port] public base URL, or return ''."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        return ""
    raw = url.strip()
    if any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in raw):
        return ""
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return ""
    if parts.fragment or parts.query:
        return ""
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return ""
    if port is not None and not (1 <= port <= 65535):
        return ""
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host:
        return ""
    if scheme == "https":
        return f"https://{parts.netloc.lower()}"
    if scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return f"http://{parts.netloc.lower()}"
    return ""


def sanitize_public_base(
    _headers: Mapping[str, str],
    fallback_port: int,
    *,
    pinned_public_base: str = "",
) -> str:
    """Return the trusted pinned public base URL or localhost fallback.

    Never trusts arbitrary incoming Host or X-Forwarded-Host headers.
    """
    pinned = normalize_public_base(pinned_public_base)
    if pinned:
        return pinned
    return f"http://127.0.0.1:{int(fallback_port)}"


def canonical_mcp_resource(public_base: str) -> str:
    """Return the canonical RFC 8707 resource identifier for this MCP endpoint."""
    return f"{public_base.rstrip('/')}/mcp"


def normalize_resource_uri(uri: str) -> str:
    """Normalize a resource URI (RFC 8707) or return '' if malformed/invalid."""
    if not isinstance(uri, str) or not uri or len(uri) > 2048:
        return ""
    if any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in uri):
        return ""
    try:
        parts = urlsplit(uri)
        port = parts.port
    except ValueError:
        return ""
    if parts.fragment or parts.query:
        return ""
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return ""
    if port is not None and not (1 <= port <= 65535):
        return ""
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        return ""
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/") or ""
    return urlunsplit((scheme, netloc, path, "", ""))


def is_valid_redirect_uri(uri: str) -> bool:
    """Strictly validate redirect URIs (no control chars, userinfo, invalid ports, fragments, or bad IPv6)."""
    if not isinstance(uri, str) or not uri or len(uri) > 2048:
        return False
    if any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in uri):
        return False
    try:
        parts = urlsplit(uri)
        port = parts.port
    except ValueError:
        return False
    if parts.fragment:
        return False
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if not host:
        return False
    if scheme == "https":
        return True
    if scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return True
    return False


def validate_requested_scope(raw_scope: str) -> tuple[bool, str]:
    """Validate requested OAuth scope against SUPPORTED_SCOPES.

    Empty scope defaults to 'coaching'. Any unsupported scope token is rejected.
    """
    text = str(raw_scope or "").strip()
    if not text:
        return True, "coaching"
    tokens = text.split()
    accepted: list[str] = []
    for tok in tokens:
        if tok not in SUPPORTED_SCOPES:
            return False, f"Unsupported scope {tok!r}. Supported scopes: {' '.join(SUPPORTED_SCOPES)}"
        if tok not in accepted:
            accepted.append(tok)
    return True, " ".join(accepted)


def verify_pkce_s256(code_verifier: str, code_challenge: str) -> bool:
    """Verify RFC 7636 S256 PKCE code_verifier against code_challenge."""
    if not code_verifier or not code_challenge:
        return False
    if not _PKCE_VERIFIER_RE.match(code_verifier):
        return False
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return hmac.compare_digest(computed, code_challenge)


def _generate_pairing_code() -> str:
    raw = "".join(secrets.choice(_PAIRING_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def _normalize_pairing_input(code: str) -> str:
    cleaned = re.sub(r"[\s\-]+", "", str(code or "").strip().upper())
    if len(cleaned) == 8:
        return f"{cleaned[:4]}-{cleaned[4:]}"
    return cleaned


def _master_hash(master_token: str) -> str:
    return hashlib.sha256(master_token.encode("utf-8")).hexdigest()


def _atomic_write_private_json(path: Path, payload: dict[str, Any]) -> None:
    """Atomically write private JSON with a unique 0600 temp file and explicit fchmod(0600)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
            fh.flush()
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    os.replace(str(tmp_path), str(path))


class CoachingOAuthStore:
    """Thread-safe OAuth 2.1 state manager persisted atomically with 0600 permissions."""

    def __init__(self, state_path: Path, master_token: str) -> None:
        self.state_path = Path(state_path)
        self.pending_code_path = self.state_path.with_name("coaching_oauth_pending.json")
        self.master_token = master_token
        self._lock = threading.Lock()
        self._pending_consents: dict[str, dict[str, Any]] = {}
        self._auth_codes: dict[str, dict[str, Any]] = {}
        self._clients: dict[str, dict[str, Any]] = {}
        self._access_tokens: dict[str, dict[str, Any]] = {}
        self._refresh_tokens: dict[str, dict[str, Any]] = {}
        self._registration_timestamps: list[float] = []
        self._pairing_timestamps: list[float] = []
        self._load()

    def _load(self) -> None:
        if not self.state_path.is_file():
            return
        # Secure pre-existing state files immediately, including files written by older versions.
        if os.name == "posix":
            os.chmod(self.state_path, 0o600)
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return
        if not isinstance(raw, dict):
            return
        self._clients = dict(raw.get("clients") or {})
        self._access_tokens = dict(raw.get("access_tokens") or {})
        self._refresh_tokens = dict(raw.get("refresh_tokens") or {})
        self._prune_expired_locked()

    def _save_locked(self) -> None:
        """Persist OAuth state atomically; raises OSError on write failure."""
        self._prune_expired_locked()
        payload = {
            "clients": self._clients,
            "access_tokens": self._access_tokens,
            "refresh_tokens": self._refresh_tokens,
        }
        _atomic_write_private_json(self.state_path, payload)

    def _prune_expired_locked(self) -> None:
        now = time.time()
        self._pending_consents = {
            k: v for k, v in self._pending_consents.items() if float(v.get("exp", 0)) > now
        }
        self._auth_codes = {k: v for k, v in self._auth_codes.items() if float(v.get("exp", 0)) > now}
        self._access_tokens = {k: v for k, v in self._access_tokens.items() if float(v.get("exp", 0)) > now}
        self._refresh_tokens = {k: v for k, v in self._refresh_tokens.items() if float(v.get("exp", 0)) > now}
        self._registration_timestamps = [ts for ts in self._registration_timestamps if now - ts < 3600.0]
        self._pairing_timestamps = [ts for ts in self._pairing_timestamps if now - ts < 600.0]

    def protected_resource_metadata(self, public_base: str) -> dict[str, Any]:
        return {
            "resource": canonical_mcp_resource(public_base),
            "authorization_servers": [public_base],
            "bearer_methods_supported": ["header"],
            "scopes_supported": list(SUPPORTED_SCOPES),
        }

    def authorization_server_metadata(self, public_base: str) -> dict[str, Any]:
        return {
            "issuer": public_base,
            "authorization_endpoint": f"{public_base}/oauth/authorize",
            "token_endpoint": f"{public_base}/oauth/token",
            "registration_endpoint": f"{public_base}/oauth/register",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": list(SUPPORTED_TOKEN_AUTH_METHODS),
            "scopes_supported": list(SUPPORTED_SCOPES),
            "authorization_response_iss_parameter_supported": True,
        }

    def register_client(self, req: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        redirect_uris = req.get("redirect_uris")
        if not isinstance(redirect_uris, list) or not redirect_uris:
            return 400, {
                "error": "invalid_client_metadata",
                "error_description": "redirect_uris must be a non-empty list",
            }
        clean_uris: list[str] = []
        for uri in redirect_uris:
            if not isinstance(uri, str) or not is_valid_redirect_uri(uri):
                return 400, {
                    "error": "invalid_redirect_uri",
                    "error_description": f"Invalid redirect_uri: {uri!r}",
                }
            if uri not in clean_uris:
                clean_uris.append(uri)

        if "token_endpoint_auth_method" in req and req["token_endpoint_auth_method"] is not None:
            auth_method = str(req["token_endpoint_auth_method"]).strip()
            if auth_method not in SUPPORTED_TOKEN_AUTH_METHODS:
                return 400, {
                    "error": "invalid_client_metadata",
                    "error_description": (
                        f"Unsupported token_endpoint_auth_method: {auth_method!r}. "
                        f"Supported: {', '.join(SUPPORTED_TOKEN_AUTH_METHODS)}"
                    ),
                }
        else:
            auth_method = "none"

        client_name = str(req.get("client_name") or "MCP Client").strip()[:120]
        client_id = f"velpane_{secrets.token_urlsafe(18)}"
        client_secret = secrets.token_urlsafe(32) if auth_method != "none" else ""
        now_f = time.time()
        now = int(now_f)

        record: dict[str, Any] = {
            "client_id": client_id,
            "client_name": client_name,
            "redirect_uris": clean_uris,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": auth_method,
            "client_id_issued_at": now,
        }
        if client_secret:
            record["client_secret"] = client_secret
            record["client_secret_expires_at"] = 0

        with self._lock:
            self._prune_expired_locked()
            if len(self._clients) >= MAX_REGISTERED_CLIENTS:
                return 429, {
                    "error": "too_many_requests",
                    "error_description": "Maximum number of registered OAuth clients reached",
                }
            if len(self._registration_timestamps) >= MAX_REGISTRATIONS_PER_HOUR:
                return 429, {
                    "error": "too_many_requests",
                    "error_description": "Dynamic client registration rate limit exceeded",
                }

            self._clients[client_id] = record
            try:
                self._save_locked()
            except OSError:
                self._clients.pop(client_id, None)
                return 500, {
                    "error": "server_error",
                    "error_description": "Failed to persist registered OAuth client",
                }
            self._registration_timestamps.append(now_f)
        return 201, dict(record)

    def get_client(self, client_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._clients.get(client_id)
            return dict(rec) if rec is not None else None

    def validate_authorize_request(
        self,
        *,
        client_id: str,
        redirect_uri: str,
        response_type: str,
        code_challenge: str,
        code_challenge_method: str,
        scope: str,
        resource: str,
        expected_resource: str,
    ) -> tuple[bool, str, str, dict[str, Any] | None, str, str]:
        """Validate /oauth/authorize inputs including scope & required RFC 8707 resource."""
        client = self.get_client(client_id)
        if client is None:
            return False, "invalid_request", "Unknown client_id. Register via /oauth/register first.", None, "", ""
        if redirect_uri not in (client.get("redirect_uris") or []):
            return False, "invalid_request", "redirect_uri does not match registered client redirect_uris.", None, "", ""
        if response_type != "code":
            return False, "unsupported_response_type", "Only response_type=code is supported.", None, "", ""
        if not code_challenge or code_challenge_method != "S256":
            return False, "invalid_request", "PKCE S256 code_challenge is required.", None, "", ""

        scope_ok, scope_or_err = validate_requested_scope(scope)
        if not scope_ok:
            return False, "invalid_scope", scope_or_err, None, "", ""

        canonical_expected = normalize_resource_uri(expected_resource)
        if not canonical_expected:
            return False, "server_error", "Invalid server resource configuration.", None, "", ""

        if not resource:
            return (
                False,
                "invalid_target",
                f"Missing required resource parameter (expected {canonical_expected}).",
                None,
                "",
                "",
            )
        norm_req = normalize_resource_uri(resource)
        if not norm_req or not hmac.compare_digest(norm_req, canonical_expected):
            return (
                False,
                "invalid_target",
                f"Requested resource does not match this MCP server ({canonical_expected}).",
                None,
                "",
                "",
            )

        return True, "", "", client, norm_req, scope_or_err

    def create_consent_session(
        self,
        *,
        client_id: str,
        client_name: str,
        redirect_uri: str,
        state: str,
        code_challenge: str,
        scope: str,
        resource: str,
        issuer: str,
    ) -> tuple[int, str, str]:
        """Create a rate-limited consent session + single-use local pairing code.

        Returns (status_code, consent_id_or_error, pairing_code).
        """
        now_f = time.time()
        exp = now_f + PAIRING_TTL_SEC
        with self._lock:
            self._prune_expired_locked()
            if (
                len(self._pending_consents) >= MAX_PENDING_CONSENTS
                or len(self._pairing_timestamps) >= MAX_PAIRINGS_PER_10M
            ):
                return 429, "Too many pending authorization requests. Try again shortly.", ""

            consent_id = secrets.token_urlsafe(24)
            pairing_code = _generate_pairing_code()
            self._pending_consents[consent_id] = {
                "client_id": client_id,
                "client_name": client_name,
                "redirect_uri": redirect_uri,
                "state": state,
                "code_challenge": code_challenge,
                "scope": scope or "coaching",
                "resource": resource,
                "issuer": issuer,
                "pairing_code": pairing_code,
                "attempts": 0,
                "exp": exp,
            }
            self._pairing_timestamps.append(now_f)
            try:
                _atomic_write_private_json(
                    self.pending_code_path,
                    {
                        "client_name": client_name,
                        "pairing_code": pairing_code,
                        "scope": scope or "coaching",
                        "expires_at": int(exp),
                    },
                )
            except OSError:
                pass
        return 200, consent_id, pairing_code

    def _clear_pending_code_file(self) -> None:
        try:
            self.pending_code_path.unlink(missing_ok=True)
        except OSError:
            pass

    def verify_consent_decision(
        self,
        *,
        consent_id: str,
        decision: str,
        supplied_pairing_code: str,
    ) -> tuple[str, dict[str, Any] | None, str]:
        """Evaluate consent POST."""
        with self._lock:
            self._prune_expired_locked()
            sess = self._pending_consents.get(consent_id)
            if sess is None:
                return "expired", None, "Approval session expired. Restart the connection from your MCP client."

            if decision == "deny":
                popped = self._pending_consents.pop(consent_id, None)
                if not self._pending_consents:
                    self._clear_pending_code_file()
                return "denied", popped, ""

            expected_code = str(sess.get("pairing_code") or "")
            supplied_norm = _normalize_pairing_input(supplied_pairing_code)
            if supplied_norm and hmac.compare_digest(supplied_norm, expected_code):
                popped = self._pending_consents.pop(consent_id, None)
                if not self._pending_consents:
                    self._clear_pending_code_file()
                return "approved", popped, ""

            sess["attempts"] = int(sess.get("attempts", 0)) + 1
            if sess["attempts"] >= PAIRING_MAX_ATTEMPTS:
                self._pending_consents.pop(consent_id, None)
                if not self._pending_consents:
                    self._clear_pending_code_file()
                return "locked", None, "Too many invalid pairing code attempts. Restart the connection."

            remaining = PAIRING_MAX_ATTEMPTS - sess["attempts"]
            return (
                "retry",
                dict(sess),
                f"Invalid one-time pairing code ({remaining} attempts remaining). Check Velpane Study Mode.",
            )

    def create_authorization_code(
        self,
        *,
        client_id: str,
        redirect_uri: str,
        code_challenge: str,
        scope: str,
        resource: str,
    ) -> str:
        code = secrets.token_urlsafe(32)
        with self._lock:
            self._prune_expired_locked()
            self._auth_codes[code] = {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "code_challenge": code_challenge,
                "scope": scope or "coaching",
                "resource": normalize_resource_uri(resource),
                "exp": time.time() + AUTH_CODE_TTL_SEC,
            }
        return code

    def _authenticate_token_client(
        self,
        *,
        body_client_id: str,
        body_client_secret: str,
        basic_client_id: str | None,
        basic_client_secret: str | None,
    ) -> tuple[int, dict[str, Any] | None, str]:
        """Strictly enforce the client's registered token_endpoint_auth_method (RFC 6749 §2.3)."""
        has_basic = basic_client_id is not None
        has_body_secret = bool(body_client_secret)

        if has_basic and has_body_secret:
            return 400, None, "Multiple client authentication methods provided"

        if has_basic and body_client_id and not hmac.compare_digest(basic_client_id, body_client_id):
            return 401, None, "Basic auth username does not match client_id"

        effective_id = basic_client_id if has_basic else body_client_id
        if not effective_id:
            return 401, None, "Missing client_id"

        client = self._clients.get(effective_id)
        if client is None:
            return 401, None, "Unknown client_id"

        auth_method = str(client.get("token_endpoint_auth_method") or "none")
        expected_secret = str(client.get("client_secret") or "")

        if auth_method == "none":
            if has_basic or has_body_secret:
                return 401, None, "Client registered with token_endpoint_auth_method=none must not send a secret"
            return 200, client, effective_id

        if auth_method == "client_secret_basic":
            if not has_basic or basic_client_secret is None:
                return 401, None, "Client requires HTTP Basic authentication"
            if not expected_secret or not hmac.compare_digest(basic_client_secret, expected_secret):
                return 401, None, "Invalid client_secret"
            return 200, client, effective_id

        if auth_method == "client_secret_post":
            if has_basic:
                return 401, None, "Client requires client_secret_post, not HTTP Basic"
            if not has_body_secret or not expected_secret or not hmac.compare_digest(body_client_secret, expected_secret):
                return 401, None, "Invalid client_secret"
            return 200, client, effective_id

        return 401, None, "Unsupported registered authentication method"

    def exchange_token(
        self,
        *,
        grant_type: str,
        expected_resource: str,
        body_client_id: str = "",
        body_client_secret: str = "",
        basic_client_id: str | None = None,
        basic_client_secret: str | None = None,
        code: str = "",
        redirect_uri: str = "",
        code_verifier: str = "",
        refresh_token: str = "",
        resource: str = "",
    ) -> tuple[int, dict[str, Any]]:
        canonical_expected = normalize_resource_uri(expected_resource)
        if not canonical_expected:
            return 500, {"error": "server_error", "error_description": "Invalid server resource"}

        if not resource:
            return 400, {
                "error": "invalid_target",
                "error_description": f"Missing required resource parameter (expected {canonical_expected})",
            }
        norm_req_resource = normalize_resource_uri(resource)
        if not norm_req_resource or not hmac.compare_digest(norm_req_resource, canonical_expected):
            return 400, {
                "error": "invalid_target",
                "error_description": f"Requested resource does not match this MCP server ({canonical_expected})",
            }

        with self._lock:
            self._prune_expired_locked()
            auth_status, client, client_id_or_err = self._authenticate_token_client(
                body_client_id=body_client_id,
                body_client_secret=body_client_secret,
                basic_client_id=basic_client_id,
                basic_client_secret=basic_client_secret,
            )
            if auth_status != 200 or client is None:
                err_code = "invalid_request" if auth_status == 400 else "invalid_client"
                return auth_status, {"error": err_code, "error_description": client_id_or_err}

            client_id = client_id_or_err
            mhash = _master_hash(self.master_token)
            now = time.time()
            popped_refresh_key: str | None = None
            popped_refresh_val: dict[str, Any] | None = None

            if grant_type == "authorization_code":
                code_rec = self._auth_codes.pop(code, None)
                if code_rec is None:
                    return 400, {"error": "invalid_grant", "error_description": "Invalid or expired authorization code"}
                if code_rec.get("client_id") != client_id or code_rec.get("redirect_uri") != redirect_uri:
                    return 400, {"error": "invalid_grant", "error_description": "client_id or redirect_uri mismatch"}
                if not verify_pkce_s256(code_verifier, str(code_rec.get("code_challenge") or "")):
                    return 400, {"error": "invalid_grant", "error_description": "PKCE S256 verification failed"}
                bound_aud = str(code_rec.get("resource") or "")
                if not bound_aud or not hmac.compare_digest(bound_aud, norm_req_resource):
                    return 400, {
                        "error": "invalid_target",
                        "error_description": "Token resource does not match authorization resource",
                    }
                scope = str(code_rec.get("scope") or "coaching")
            elif grant_type == "refresh_token":
                ref_rec = self._refresh_tokens.get(refresh_token)
                if ref_rec is None or ref_rec.get("client_id") != client_id:
                    return 400, {"error": "invalid_grant", "error_description": "Invalid or expired refresh_token"}
                if ref_rec.get("master_hash") != mhash:
                    self._refresh_tokens.pop(refresh_token, None)
                    try:
                        self._save_locked()
                    except OSError:
                        pass
                    return 400, {"error": "invalid_grant", "error_description": "Refresh token revoked"}
                bound_aud = str(ref_rec.get("aud") or "")
                if not bound_aud or not hmac.compare_digest(bound_aud, norm_req_resource):
                    return 400, {
                        "error": "invalid_target",
                        "error_description": "Requested resource does not match refresh token audience",
                    }
                scope = str(ref_rec.get("scope") or "coaching")
                popped_refresh_key = refresh_token
                popped_refresh_val = self._refresh_tokens.pop(refresh_token, None)
            else:
                return 400, {
                    "error": "unsupported_grant_type",
                    "error_description": f"Unsupported grant_type: {grant_type}",
                }

            new_access = f"vpoa_{secrets.token_urlsafe(32)}"
            new_refresh = f"vpor_{secrets.token_urlsafe(32)}"
            self._access_tokens[new_access] = {
                "client_id": client_id,
                "scope": scope,
                "aud": bound_aud,
                "master_hash": mhash,
                "exp": now + ACCESS_TOKEN_TTL_SEC,
            }
            self._refresh_tokens[new_refresh] = {
                "client_id": client_id,
                "scope": scope,
                "aud": bound_aud,
                "master_hash": mhash,
                "exp": now + REFRESH_TOKEN_TTL_SEC,
            }
            try:
                self._save_locked()
            except OSError:
                self._access_tokens.pop(new_access, None)
                self._refresh_tokens.pop(new_refresh, None)
                if popped_refresh_key is not None and popped_refresh_val is not None:
                    self._refresh_tokens[popped_refresh_key] = popped_refresh_val
                return 500, {
                    "error": "server_error",
                    "error_description": "Failed to persist OAuth tokens",
                }

            return 200, {
                "access_token": new_access,
                "token_type": "Bearer",
                "expires_in": ACCESS_TOKEN_TTL_SEC,
                "refresh_token": new_refresh,
                "scope": scope,
            }

    def is_valid_access_token(self, token: str, *, expected_resource: str) -> bool:
        if not token:
            return False
        canonical_expected = normalize_resource_uri(expected_resource)
        if not canonical_expected:
            return False
        mhash = _master_hash(self.master_token)
        now = time.time()
        with self._lock:
            rec = self._access_tokens.get(token)
            if rec is None:
                return False
            if float(rec.get("exp", 0)) <= now or rec.get("master_hash") != mhash:
                self._access_tokens.pop(token, None)
                try:
                    self._save_locked()
                except OSError:
                    pass
                return False
            aud = str(rec.get("aud") or "")
            if not aud or not hmac.compare_digest(aud, canonical_expected):
                return False
            return True


def render_authorize_html(
    *,
    client_name: str,
    consent_id: str,
    resource: str,
    scope: str,
    error_message: str = "",
) -> str:
    """Render a minimal, XSS-safe local pairing-code approval form."""
    e = lambda v: html.escape(str(v or ""), quote=True)  # noqa: E731
    err_block = f'<div class="err">{e(error_message)}</div>' if error_message else ""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Approve Velpane MCP Connection</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;background:#0f172a;color:#e2e8f0;"
        "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:16px}"
        ".card{background:#1e293b;border:1px solid #334155;border-radius:14px;padding:24px;max-width:440px;width:100%;"
        "box-shadow:0 20px 50px rgba(0,0,0,.45)}"
        "h1{font-size:18px;margin:0 0 8px;color:#f8fafc}"
        "p{font-size:13px;line-height:1.5;color:#cbd5e1;margin:0 0 14px}"
        ".meta{font-family:monospace;font-size:12px;color:#94a3b8;background:#0f172a;padding:8px 10px;"
        "border-radius:8px;word-break:break-all;margin-bottom:14px;line-height:1.6}"
        "label{display:block;font-size:12px;font-weight:600;color:#94a3b8;margin-bottom:6px}"
        "input[type=text]{width:100%;box-sizing:border-box;padding:10px 12px;border-radius:8px;"
        "border:1px solid #475569;background:#0f172a;color:#f8fafc;font-size:16px;letter-spacing:2px;"
        "text-transform:uppercase;font-family:monospace;margin-bottom:16px}"
        ".row{display:flex;gap:10px;justify-content:flex-end}"
        "button{border:none;border-radius:8px;padding:10px 16px;font-size:14px;font-weight:600;cursor:pointer}"
        ".ok{background:#22c55e;color:#052e16}.deny{background:#334155;color:#e2e8f0}"
        ".err{background:#7f1d1d;color:#fecaca;border:1px solid #ef4444;border-radius:8px;padding:10px 12px;"
        "font-size:13px;margin-bottom:14px}"
        "</style></head><body><div class='card'>"
        "<h1>Connect to Velpane Coaching MCP</h1>"
        f"<p><strong>{e(client_name)}</strong> is requesting access to your Velpane Coaching tools. "
        "Enter the one-time 8-character pairing code shown in your local Velpane Study Mode window "
        "(or desktop notification).</p>"
        f"<div class='meta'>Resource: {e(resource)}<br>Scope: {e(scope)}</div>"
        f"{err_block}"
        "<form method='POST' action='/oauth/authorize'>"
        f"<input type='hidden' name='consent_id' value='{e(consent_id)}'>"
        "<label for='code'>One-Time Pairing Code (valid 5 min)</label>"
        "<input id='code' name='pairing_code' type='text' placeholder='XXXX-XXXX' autocomplete='off' required autofocus>"
        "<div class='row'>"
        "<button class='deny' type='submit' name='decision' value='deny' formnovalidate>Deny</button>"
        "<button class='ok' type='submit' name='decision' value='approve'>Approve Connection</button>"
        "</div></form></div></body></html>"
    )
