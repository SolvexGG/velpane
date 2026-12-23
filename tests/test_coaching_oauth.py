"""Unit and integration tests for Velpane Coaching MCP OAuth 2.1 + PKCE + RFC 8707."""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dashboard.config import AppPaths  # noqa: E402
from dashboard.modules.coaching_engine import CoachingEngine  # noqa: E402
from dashboard.modules.coaching_mcp import CoachingMcpServer  # noqa: E402
from dashboard.modules.coaching_oauth import (  # noqa: E402
    ACCESS_TOKEN_TTL_SEC,
    MAX_PENDING_CONSENTS,
    MAX_REGISTRATIONS_PER_HOUR,
    CoachingOAuthStore,
    is_valid_redirect_uri,
    normalize_public_base,
    normalize_resource_uri,
    sanitize_public_base,
)


def _make_paths(tmp: str) -> AppPaths:
    root = Path(tmp)
    dirs = [root / name for name in ("config", "data", "cache", "runtime")]
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)
    return AppPaths(*dirs)


def _pkce_pair(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class TestCoachingMcpOAuth21(unittest.TestCase):
    def test_sanitize_public_base_ignores_untrusted_forwarded_headers(self):
        # Untrusted X-Forwarded-Host must NEVER override unpinned localhost base
        self.assertEqual(
            sanitize_public_base(
                {"X-Forwarded-Host": "attacker.example", "X-Forwarded-Proto": "https"},
                17421,
            ),
            "http://127.0.0.1:17421",
        )
        # Pinned trusted public_base_url always wins even if attacker sends spoofed headers
        self.assertEqual(
            sanitize_public_base(
                {"X-Forwarded-Host": "attacker.example", "X-Forwarded-Proto": "https"},
                17421,
                pinned_public_base="https://demo.ngrok-free.dev",
            ),
            "https://demo.ngrok-free.dev",
        )

    def test_malformed_uris_handled_cleanly_without_raising(self):
        self.assertFalse(is_valid_redirect_uri("https://[::bad/callback"))
        self.assertEqual(normalize_resource_uri("https://[::bad/mcp"), "")
        self.assertEqual(normalize_public_base("https://[::bad"), "")

    def test_redirect_uri_strict_validation(self):
        self.assertTrue(is_valid_redirect_uri("https://oauth-redirect.googleusercontent.com/r/abc"))
        self.assertTrue(is_valid_redirect_uri("http://127.0.0.1:8080/callback"))
        self.assertFalse(is_valid_redirect_uri("https://user:pass@example.com/cb"))
        self.assertFalse(is_valid_redirect_uri("https://example.com:99999/cb"))
        self.assertFalse(is_valid_redirect_uri("https://example.com/cb\r\nX-Test: 1"))
        self.assertFalse(is_valid_redirect_uri("https://example.com/cb#frag"))
        self.assertFalse(is_valid_redirect_uri("http://example.com/cb"))

    def test_private_state_file_enforces_0600_even_with_preexisting_0644_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _make_paths(tmp)
            state_path = paths.data_dir / "coaching_oauth_state.json"
            legacy_tmp = paths.data_dir / "coaching_oauth_state.json.tmp"
            state_path.write_text("{}", encoding="utf-8")
            legacy_tmp.write_text("{}", encoding="utf-8")
            os.chmod(state_path, 0o644)
            os.chmod(legacy_tmp, 0o644)

            store = CoachingOAuthStore(state_path, "master-secret")
            if os.name == "posix":
                self.assertEqual(state_path.stat().st_mode & 0o777, 0o600)
            status, _ = store.register_client(
                {"redirect_uris": ["https://oauth-redirect.googleusercontent.com/r/perm"]}
            )
            self.assertEqual(status, 201)
            self.assertEqual(state_path.stat().st_mode & 0o777, 0o600)

    def test_full_gemini_oauth21_resource_bound_pairing_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _make_paths(tmp)
            engine = CoachingEngine(paths)
            master_token = "velpane-master-secret-xyz-123"
            announced: list[tuple[str, str, int]] = []
            trusted_base = "https://unison-test.ngrok-free.dev"
            expected_resource = f"{trusted_base}/mcp"

            srv = CoachingMcpServer(
                engine,
                port=0,
                auth_token=master_token,
                public_base_url=trusted_base,
                on_pairing_code=lambda name, code, ttl: announced.append((name, code, ttl)),
            )
            srv.start()
            try:
                port = srv.bound_port
                # Deliberately send spoofed X-Forwarded-Host to verify server ignores it
                spoof_headers = {
                    "X-Forwarded-Host": "attacker.example",
                    "X-Forwarded-Proto": "https",
                }
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

                # 0. Existing companion userscript still resolves from src/dashboard/
                conn.request("GET", "/coaching/companion.user.js")
                resp = conn.getresponse()
                js_body = resp.read().decode("utf-8")
                self.assertEqual(resp.status, 200)
                self.assertIn(f'RAW_PORT = "{port}"', js_body)

                # 1. HEAD /mcp without auth returns 401 + pinned trusted resource_metadata
                conn.request("HEAD", "/mcp", headers=spoof_headers)
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 401)
                www_auth = resp.getheader("WWW-Authenticate") or ""
                self.assertIn(
                    f'resource_metadata="{trusted_base}/.well-known/oauth-protected-resource/mcp"',
                    www_auth,
                )

                # 2. Protected Resource Metadata (RFC 9728) & OAuth AS Metadata (RFC 8414)
                conn.request("GET", "/.well-known/oauth-protected-resource/mcp", headers=spoof_headers)
                resp = conn.getresponse()
                prm = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertEqual(prm["resource"], expected_resource)

                conn.request("GET", "/.well-known/oauth-authorization-server", headers=spoof_headers)
                resp = conn.getresponse()
                asm = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertEqual(asm["issuer"], trusted_base)
                self.assertTrue(asm["authorization_response_iss_parameter_supported"])

                # Misleading OIDC discovery alias must NOT exist
                conn.request("GET", "/.well-known/openid-configuration", headers=spoof_headers)
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 404)

                # 3. Dynamic Client Registration rejects unsupported auth methods
                redirect_uri = "https://oauth-redirect.googleusercontent.com/r/velpane-test"
                bad_auth_reg = json.dumps(
                    {
                        "redirect_uris": [redirect_uri],
                        "token_endpoint_auth_method": "private_key_jwt",
                    }
                ).encode("utf-8")
                conn.request(
                    "POST",
                    "/oauth/register",
                    body=bad_auth_reg,
                    headers={"Content-Type": "application/json", **spoof_headers},
                )
                resp = conn.getresponse()
                err_reg = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 400)
                self.assertEqual(err_reg["error"], "invalid_client_metadata")

                # Register valid public PKCE client with XSS attempt in client_name
                good_reg = json.dumps(
                    {
                        "client_name": "Gemini <script>alert(1)</script>",
                        "redirect_uris": [redirect_uri],
                        "token_endpoint_auth_method": "none",
                    }
                ).encode("utf-8")
                conn.request(
                    "POST",
                    "/oauth/register",
                    body=good_reg,
                    headers={"Content-Type": "application/json", **spoof_headers},
                )
                resp = conn.getresponse()
                reg = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 201)
                client_id = reg["client_id"]

                # 4. GET /oauth/authorize rejects mismatched RFC 8707 resource
                verifier = "v" * 64
                challenge = _pkce_pair(verifier)
                bad_res_q = urlencode(
                    {
                        "client_id": client_id,
                        "redirect_uri": redirect_uri,
                        "response_type": "code",
                        "code_challenge": challenge,
                        "code_challenge_method": "S256",
                        "resource": "https://other-host.example.com/mcp",
                        "state": "st-1",
                    }
                )
                conn.request("GET", f"/oauth/authorize?{bad_res_q}", headers=spoof_headers)
                resp = conn.getresponse()
                bad_res_body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 400)
                self.assertEqual(bad_res_body["error"], "invalid_target")

                # Valid GET /oauth/authorize uses local pairing code & displays Scope
                good_q = urlencode(
                    {
                        "client_id": client_id,
                        "redirect_uri": redirect_uri,
                        "response_type": "code",
                        "code_challenge": challenge,
                        "code_challenge_method": "S256",
                        "resource": expected_resource,
                        "state": "st-123",
                        "scope": "coaching",
                    }
                )
                conn.request("GET", f"/oauth/authorize?{good_q}", headers=spoof_headers)
                resp = conn.getresponse()
                html_body = resp.read().decode("utf-8")
                self.assertEqual(resp.status, 200)
                self.assertNotIn("<script>alert(1)</script>", html_body)
                self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_body)
                self.assertNotIn("velpane_token", html_body)
                self.assertIn("Scope: coaching", html_body)
                self.assertEqual(len(announced), 1)
                pairing_code = announced[0][1]
                self.assertRegex(pairing_code, r"^[A-Z0-9]{4}-[A-Z0-9]{4}$")

                m = re.search(r"name='consent_id' value='([^']+)'", html_body)
                self.assertIsNotNone(m)
                consent_id = m.group(1)

                # 5. Submitting the master Bearer token into pairing field fails (403)
                wrong_form = urlencode(
                    {
                        "consent_id": consent_id,
                        "pairing_code": master_token,
                        "decision": "approve",
                    }
                ).encode("utf-8")
                conn.request(
                    "POST",
                    "/oauth/authorize",
                    body=wrong_form,
                    headers={"Content-Type": "application/x-www-form-urlencoded", **spoof_headers},
                )
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 403)

                # Valid pairing code approves -> 302 with pinned trusted iss
                ok_form = urlencode(
                    {
                        "consent_id": consent_id,
                        "pairing_code": pairing_code.lower().replace("-", ""),
                        "decision": "approve",
                    }
                ).encode("utf-8")
                conn.request(
                    "POST",
                    "/oauth/authorize",
                    body=ok_form,
                    headers={"Content-Type": "application/x-www-form-urlencoded", **spoof_headers},
                )
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 302)
                loc_qs = parse_qs(urlsplit(resp.getheader("Location") or "").query)
                self.assertEqual(loc_qs.get("state"), ["st-123"])
                self.assertEqual(loc_qs.get("iss"), [trusted_base])
                auth_code = loc_qs["code"][0]

                # 6. POST /oauth/token exchanges code for short-lived (1h) audience-bound token
                good_tok = urlencode(
                    {
                        "grant_type": "authorization_code",
                        "client_id": client_id,
                        "code": auth_code,
                        "redirect_uri": redirect_uri,
                        "code_verifier": verifier,
                        "resource": expected_resource,
                    }
                ).encode("utf-8")
                conn.request(
                    "POST",
                    "/oauth/token",
                    body=good_tok,
                    headers={"Content-Type": "application/x-www-form-urlencoded", **spoof_headers},
                )
                resp = conn.getresponse()
                tok_data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertEqual(tok_data["expires_in"], ACCESS_TOKEN_TTL_SEC)
                self.assertEqual(ACCESS_TOKEN_TTL_SEC, 3600)
                access_token = tok_data["access_token"]
                refresh_token = tok_data["refresh_token"]

                # 7. Access token works on bound resource
                rpc = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}).encode("utf-8")
                conn.request(
                    "POST",
                    "/mcp",
                    body=rpc,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {access_token}",
                        **spoof_headers,
                    },
                )
                resp = conn.getresponse()
                mcp_res = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertGreaterEqual(len(mcp_res["result"]["tools"]), 14)

                # Changing server's pinned public URL rejects old-audience token -> 401
                srv.set_public_base_url("https://different-tunnel.ngrok-free.dev")
                conn.request(
                    "POST",
                    "/mcp",
                    body=rpc,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {access_token}",
                    },
                )
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 401)
                srv.set_public_base_url(trusted_base)

                # 8. Refresh token validates resource and rotates tokens
                ref_body = urlencode(
                    {
                        "grant_type": "refresh_token",
                        "client_id": client_id,
                        "refresh_token": refresh_token,
                        "resource": expected_resource,
                    }
                ).encode("utf-8")
                conn.request(
                    "POST",
                    "/oauth/token",
                    body=ref_body,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                resp = conn.getresponse()
                ref_data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertTrue(
                    srv.oauth.is_valid_access_token(
                        ref_data["access_token"],
                        expected_resource=expected_resource,
                    )
                )

                # 9. Master token rotation immediately invalidates issued OAuth tokens
                rotated_store = CoachingOAuthStore(
                    paths.data_dir / "coaching_oauth_state.json",
                    "rotated-new-master-token",
                )
                self.assertFalse(
                    rotated_store.is_valid_access_token(
                        ref_data["access_token"],
                        expected_resource=expected_resource,
                    )
                )
                conn.close()
            finally:
                srv.stop()

    def test_scope_required_resource_strict_client_auth_rate_limits_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = _make_paths(tmp)
            engine = CoachingEngine(paths)
            trusted_base = "https://v4.ngrok-free.dev"
            res_uri = f"{trusted_base}/mcp"
            redir = "https://oauth-redirect.googleusercontent.com/r/v4"
            srv = CoachingMcpServer(engine, port=0, auth_token="master-tok-v4", public_base_url=trusted_base)
            srv.start()
            try:
                port = srv.bound_port
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

                # Register confidential client using client_secret_basic
                reg_body = json.dumps(
                    {
                        "client_name": "Basic Client",
                        "redirect_uris": [redir],
                        "token_endpoint_auth_method": "client_secret_basic",
                    }
                ).encode("utf-8")
                conn.request("POST", "/oauth/register", body=reg_body, headers={"Content-Type": "application/json"})
                resp = conn.getresponse()
                reg = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 201)
                cid = reg["client_id"]
                csec = reg["client_secret"]

                verifier = "z" * 64
                challenge = _pkce_pair(verifier)

                # Missing resource on /oauth/authorize -> 400 invalid_target
                q_no_res = urlencode(
                    {
                        "client_id": cid,
                        "redirect_uri": redir,
                        "response_type": "code",
                        "code_challenge": challenge,
                        "code_challenge_method": "S256",
                        "scope": "coaching",
                    }
                )
                conn.request("GET", f"/oauth/authorize?{q_no_res}")
                resp = conn.getresponse()
                self.assertEqual(resp.status, 400)
                self.assertEqual(json.loads(resp.read().decode("utf-8"))["error"], "invalid_target")

                # Unsupported scope on /oauth/authorize -> 400 invalid_scope
                q_bad_scope = urlencode(
                    {
                        "client_id": cid,
                        "redirect_uri": redir,
                        "response_type": "code",
                        "code_challenge": challenge,
                        "code_challenge_method": "S256",
                        "scope": "coaching admin",
                        "resource": res_uri,
                    }
                )
                conn.request("GET", f"/oauth/authorize?{q_bad_scope}")
                resp = conn.getresponse()
                self.assertEqual(resp.status, 400)
                self.assertEqual(json.loads(resp.read().decode("utf-8"))["error"], "invalid_scope")

                # Strict client auth matrix on /oauth/token
                code1 = srv.oauth.create_authorization_code(
                    client_id=cid,
                    redirect_uri=redir,
                    code_challenge=challenge,
                    scope="coaching",
                    resource=res_uri,
                )
                basic_hdr = "Basic " + base64.b64encode(f"{cid}:{csec}".encode("utf-8")).decode("ascii")

                # Missing resource -> 400 invalid_target
                tok_no_res = urlencode(
                    {"grant_type": "authorization_code", "code": code1, "redirect_uri": redir, "code_verifier": verifier}
                ).encode("utf-8")
                conn.request(
                    "POST",
                    "/oauth/token",
                    body=tok_no_res,
                    headers={"Content-Type": "application/x-www-form-urlencoded", "Authorization": basic_hdr},
                )
                resp = conn.getresponse()
                self.assertEqual(resp.status, 400)
                self.assertEqual(json.loads(resp.read().decode("utf-8"))["error"], "invalid_target")

                # Body secret for basic client -> 401
                tok_post_wrong = urlencode(
                    {
                        "grant_type": "authorization_code",
                        "client_id": cid,
                        "client_secret": csec,
                        "code": code1,
                        "redirect_uri": redir,
                        "code_verifier": verifier,
                        "resource": res_uri,
                    }
                ).encode("utf-8")
                conn.request(
                    "POST",
                    "/oauth/token",
                    body=tok_post_wrong,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 401)

                # Both Basic + body secret -> 400
                conn.request(
                    "POST",
                    "/oauth/token",
                    body=tok_post_wrong,
                    headers={"Content-Type": "application/x-www-form-urlencoded", "Authorization": basic_hdr},
                )
                resp = conn.getresponse()
                resp.read()
                self.assertEqual(resp.status, 400)

                # Proper Basic auth succeeds
                tok_ok = urlencode(
                    {
                        "grant_type": "authorization_code",
                        "code": code1,
                        "redirect_uri": redir,
                        "code_verifier": verifier,
                        "resource": res_uri,
                    }
                ).encode("utf-8")
                conn.request(
                    "POST",
                    "/oauth/token",
                    body=tok_ok,
                    headers={"Content-Type": "application/x-www-form-urlencoded", "Authorization": basic_hdr},
                )
                resp = conn.getresponse()
                ok_data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertEqual(ok_data["scope"], "coaching")

                # Fail-closed persistence rollback
                with mock.patch(
                    "dashboard.modules.coaching_oauth._atomic_write_private_json",
                    side_effect=OSError("disk full"),
                ):
                    status, err_payload = srv.oauth.register_client(
                        {"redirect_uris": [redir], "token_endpoint_auth_method": "none"}
                    )
                    self.assertEqual(status, 500)
                    self.assertEqual(err_payload["error"], "server_error")

                    t_status, t_err = srv.oauth.exchange_token(
                        grant_type="refresh_token",
                        expected_resource=res_uri,
                        basic_client_id=cid,
                        basic_client_secret=csec,
                        refresh_token=ok_data["refresh_token"],
                        resource=res_uri,
                    )
                    self.assertEqual(t_status, 500)
                    self.assertEqual(t_err["error"], "server_error")

                # Rate limiting on consent sessions (MAX_PENDING_CONSENTS)
                for _ in range(MAX_PENDING_CONSENTS):
                    c_stat, _, _ = srv.oauth.create_consent_session(
                        client_id=cid,
                        client_name="Basic Client",
                        redirect_uri=redir,
                        state="s",
                        code_challenge=challenge,
                        scope="coaching",
                        resource=res_uri,
                        issuer=trusted_base,
                    )
                    self.assertEqual(c_stat, 200)
                c_stat_over, _, _ = srv.oauth.create_consent_session(
                    client_id=cid,
                    client_name="Basic Client",
                    redirect_uri=redir,
                    state="s",
                    code_challenge=challenge,
                    scope="coaching",
                    resource=res_uri,
                    issuer=trusted_base,
                )
                self.assertEqual(c_stat_over, 429)

                # Rate limiting on dynamic client registration (MAX_REGISTRATIONS_PER_HOUR)
                for _ in range(MAX_REGISTRATIONS_PER_HOUR - 1):
                    r_stat, _ = srv.oauth.register_client({"redirect_uris": [redir]})
                    self.assertEqual(r_stat, 201)
                r_stat_over, r_err = srv.oauth.register_client({"redirect_uris": [redir]})
                self.assertEqual(r_stat_over, 429)
                self.assertEqual(r_err["error"], "too_many_requests")
                conn.close()
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
