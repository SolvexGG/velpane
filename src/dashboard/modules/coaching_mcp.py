"""Built-in localhost MCP server (Streamable HTTP / JSON-RPC 2.0) for Velpane Coaching Mode.

Zero external dependencies: uses Python's ThreadingHTTPServer bound strictly to
127.0.0.1:<mcp_port>, protected by a mandatory per-install Bearer token
(constant-time hmac.compare_digest) so it is safe to expose via ngrok or a
custom reverse proxy.
"""

from __future__ import annotations

import base64
import hmac
import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from ..config import AppPaths, load_config
from .coaching_engine import CoachingEngine, ensure_mcp_auth_token
from .coaching_oauth import (
    PAIRING_TTL_SEC,
    CoachingOAuthStore,
    canonical_mcp_resource,
    normalize_public_base,
    render_authorize_html,
    sanitize_public_base,
)
from .coaching_tunnel import CoachingTunnelManager

MCP_PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {
    "name": "velpane-coaching-mcp",
    "version": "1.0.0",
}

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_coaching_session",
        "description": "Read active Coaching Mode session (mode, chapter, stage, scope), live Study Mode focus/break state, and local PYQ folder permissions.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "show_pyq_capture_button",
        "description": "Non-blocking: spawn the top-right floating green checkmark overlay so the user can paste text or drag-select a PYQ region without timing out MCP.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Short instruction shown on the capture overlay."}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_captured_pyq",
        "description": "Retrieve the latest confirmed PYQ capture (pasted text, stitched PNG image, and/or local tesseract OCR text).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "format": {
                    "type": "string",
                    "enum": ["auto", "text_only", "image_only"],
                    "description": "Optional payload override for text-only vs vision models.",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "hide_pyq_capture_button",
        "description": "Dismiss the floating top-right green checkmark capture overlay once the PYQ batch is complete.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "save_pyq_to_markdown",
        "description": "Append a cleaned/OCR'd PYQ question to the local Markdown session archive.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "chapter": {"type": "string"},
                "question_id": {"type": "string"},
                "text": {"type": "string"},
                "status": {"type": "string", "default": "attempted"},
                "notes": {"type": "string", "default": ""},
            },
            "required": ["chapter", "question_id", "text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_local_pyq_folder",
        "description": "Search inside the user-approved local PYQ PDF/Markdown folder (strictly sandboxed; returns permission_denied if not opted in).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 25, "default": 8},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_due_coaching_tasks",
        "description": "Return today's due 1-3-5-7 spaced-repetition tasks (anti-pileup capped), any due Weekly Diagnostic Test, difficulty tiers, and active error summaries.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "Optional ISO date YYYY-MM-DD (defaults to today)."}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "log_coaching_error",
        "description": "Log a missed PYQ or Weekly Test error into Velpane's local regimen state and human-readable Markdown error log.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "chapter": {"type": "string"},
                "subtopic": {"type": "string"},
                "question_ref": {"type": "string", "default": ""},
                "error_category": {
                    "type": "string",
                    "enum": [
                        "concept_gap",
                        "formula_mixup",
                        "sign_or_unit_slip",
                        "calculation_error",
                        "misread_question",
                        "approach_stuck",
                    ],
                    "default": "concept_gap",
                },
                "user_mental_trace": {"type": "string", "default": ""},
                "fix_rule": {"type": "string", "default": ""},
            },
            "required": ["chapter", "subtopic"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_error_log",
        "description": "Read active or historical local error-log entries for targeted daily drills and Weekly Test root-cause correlation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "chapter": {"type": "string"},
                "only_active": {"type": "boolean", "default": True},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "record_session_result",
        "description": "Record accuracy for a completed drill or Weekly Test, auto-scheduling 1-3-5-7 checkpoints and applying adaptive difficulty/frequency rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "default": ""},
                "chapter": {"type": "string"},
                "total_q": {"type": "integer", "minimum": 1},
                "correct_q": {"type": "integer", "minimum": 0},
                "missed_subtopics": {"type": "array", "items": {"type": "string"}},
                "is_weekly_test": {"type": "boolean", "default": False},
                "session_date": {"type": "string"},
            },
            "required": ["chapter", "total_q", "correct_q"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_youtube_lecture_context",
        "description": "Concept Mode: fetch YouTube metadata, chapters, description timestamps, and available subtitles locally via yt-dlp.",
        "inputSchema": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
            "additionalProperties": False,
        },
    },
    {
        "name": "set_lecture_segment_map",
        "description": "Concept Mode: push ordered topic segments and Topic Wall timestamps to Velpane for Brave/mpv playback enforcement.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "segments": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string"},
                            "title": {"type": "string"},
                            "start_sec": {"type": "number"},
                            "end_sec": {"type": "number"},
                            "skip_before": {"type": "boolean"},
                        },
                        "required": ["title", "start_sec", "end_sec"],
                    },
                },
            },
            "required": ["url", "segments"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_lecture_playback_state",
        "description": "Concept Mode: read active YouTube URL, current playback timestamp, active segment ID, and whether playback is paused at a Topic Wall.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_lecture_board_snapshot",
        "description": "Concept Mode fallback: retrieve the latest smart board/slide-change keyframe or manual video snapshot when transcripts are broken/missing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["auto_slide_change", "manual"],
                    "default": "auto_slide_change",
                }
            },
            "additionalProperties": False,
        },
    },
]


def _dispatch_tool(engine: CoachingEngine, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "get_coaching_session":
        return engine.get_coaching_session()
    if name == "show_pyq_capture_button":
        return engine.show_pyq_capture_button(prompt=str(args.get("prompt", "")))
    if name == "get_captured_pyq":
        return engine.get_captured_pyq(fmt=str(args.get("format", "auto")))
    if name == "hide_pyq_capture_button":
        return engine.hide_pyq_capture_button()
    if name == "save_pyq_to_markdown":
        return engine.save_pyq_to_markdown(
            chapter=str(args["chapter"]),
            question_id=str(args["question_id"]),
            text=str(args["text"]),
            status=str(args.get("status", "attempted")),
            notes=str(args.get("notes", "")),
        )
    if name == "search_local_pyq_folder":
        return engine.search_local_pyq_folder(
            query=str(args["query"]),
            max_results=int(args.get("max_results", 8)),
        )
    if name == "get_due_coaching_tasks":
        return engine.get_due_coaching_tasks(target_date=args.get("date"))
    if name == "log_coaching_error":
        return engine.log_coaching_error(
            chapter=str(args["chapter"]),
            subtopic=str(args["subtopic"]),
            question_ref=str(args.get("question_ref", "")),
            error_category=str(args.get("error_category", "concept_gap")),
            user_mental_trace=str(args.get("user_mental_trace", "")),
            fix_rule=str(args.get("fix_rule", "")),
        )
    if name == "get_error_log":
        return engine.get_error_log(
            chapter=args.get("chapter"),
            only_active=bool(args.get("only_active", True)),
        )
    if name == "record_session_result":
        return engine.record_session_result(
            task_id=str(args.get("task_id", "")),
            chapter=str(args["chapter"]),
            total_q=int(args["total_q"]),
            correct_q=int(args["correct_q"]),
            missed_subtopics=args.get("missed_subtopics"),
            is_weekly_test=bool(args.get("is_weekly_test", False)),
            session_date=args.get("session_date"),
        )
    if name == "get_youtube_lecture_context":
        return engine.get_youtube_lecture_context(url=str(args["url"]))
    if name == "set_lecture_segment_map":
        return engine.set_lecture_segment_map(
            url=str(args["url"]),
            segments=list(args.get("segments") or []),
        )
    if name == "get_lecture_playback_state":
        return engine.get_lecture_playback_state()
    if name == "get_lecture_board_snapshot":
        return engine.get_lecture_board_snapshot(mode=str(args.get("mode", "auto_slide_change")))
    raise KeyError(f"Unknown MCP tool: {name}")


def _format_mcp_tool_result(result: dict[str, Any]) -> dict[str, Any]:
    """Convert a tool return dict into MCP content blocks (including inline image if present)."""
    image_b64 = ""
    clean_payload = dict(result)
    if isinstance(clean_payload.get("image_base64"), str) and clean_payload["image_base64"]:
        image_b64 = clean_payload.pop("image_base64")
        clean_payload["has_image"] = True

    content: list[dict[str, Any]] = [
        {"type": "text", "text": json.dumps(clean_payload, ensure_ascii=False)}
    ]
    if image_b64:
        content.append({"type": "image", "data": image_b64, "mimeType": "image/png"})
    return {"content": content, "isError": False}


class CoachingMcpServer:
    """Localhost Streamable HTTP MCP server with mandatory Bearer token auth."""

    def __init__(
        self,
        engine: CoachingEngine,
        *,
        port: int = 17421,
        auth_token: str = "",
        public_base_url: str = "",
        on_pairing_code: Callable[[str, str, int], None] | None = None,
    ) -> None:
        self.engine = engine
        self.port = int(port)
        self.auth_token = auth_token or ensure_mcp_auth_token(engine.paths)
        self.on_pairing_code = on_pairing_code
        self._base_lock = threading.Lock()
        self._public_base_url = normalize_public_base(public_base_url)
        self.oauth = CoachingOAuthStore(
            engine.paths.data_dir / "coaching_oauth_state.json",
            self.auth_token,
        )
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def public_base_url(self) -> str:
        with self._base_lock:
            return self._public_base_url

    def set_public_base_url(self, url: str) -> str:
        normalized = normalize_public_base(url)
        with self._base_lock:
            self._public_base_url = normalized
        return normalized

    def _announce_pairing_code(self, client_name: str, pairing_code: str) -> None:
        if self.on_pairing_code is not None:
            try:
                self.on_pairing_code(client_name, pairing_code, PAIRING_TTL_SEC)
            except Exception:  # noqa: BLE001
                pass
            return
        notify_bin = shutil.which("notify-send")
        if notify_bin:
            try:
                subprocess.Popen(
                    [
                        notify_bin,
                        "Velpane MCP Approval Code",
                        f"{client_name}: {pairing_code} (valid {PAIRING_TTL_SEC // 60} min)",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:  # noqa: BLE001
                pass

    @property
    def bound_port(self) -> int:
        if self._httpd is not None:
            return int(self._httpd.server_address[1])
        return self.port

    @property
    def local_endpoint(self) -> str:
        return f"http://127.0.0.1:{self.bound_port}/mcp"

    def start(self) -> dict[str, Any]:
        if self._httpd is not None:
            return {"ok": True, "local_endpoint": self.local_endpoint, "port": self.bound_port}

        engine = self.engine
        expected_token = self.auth_token
        oauth = self.oauth
        server_ref = self
        allowed_yt_origins = ('https://www.youtube.com', 'https://m.youtube.com')

        def _append_query_params(url: str, extra: dict[str, str]) -> str:
            parts = urlsplit(url)
            existing = parse_qs(parts.query, keep_blank_values=True)
            merged: list[tuple[str, str]] = []
            for k, vals in existing.items():
                if k in extra:
                    continue
                for v in vals:
                    merged.append((k, v))
            for k, v in extra.items():
                if v != "":
                    merged.append((k, v))
            return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(merged), ""))

        class _McpHandler(BaseHTTPRequestHandler):
            def _public_base(self) -> str:
                return sanitize_public_base(
                    self.headers,
                    server_ref.bound_port,
                    pinned_public_base=server_ref.public_base_url,
                )

            def _expected_resource(self) -> str:
                return canonical_mcp_resource(self._public_base())

            def _send_json(
                self,
                code: int,
                payload: dict[str, Any],
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Pragma", "no-cache")
                if extra_headers:
                    for hk, hv in extra_headers.items():
                        self.send_header(hk, hv)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_html(self, code: int, html_text: str) -> None:
                body = html_text.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'",
                )
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_redirect(self, location: str) -> None:
                self.send_response(302)
                self.send_header("Location", location)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _www_authenticate_header(self) -> str:
                base = self._public_base()
                return (
                    f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource/mcp", '
                    'scope="coaching"'
                )

            def _send_unauthorized_mcp(self, *, head_only: bool = False) -> None:
                www_auth = self._www_authenticate_header()
                if head_only:
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", www_auth)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._send_json(
                    401,
                    {"error": "Unauthorized: valid Bearer or OAuth 2.1 token required"},
                    extra_headers={"WWW-Authenticate": www_auth},
                )

            def _is_authorized(self) -> bool:
                auth_header = str(self.headers.get("Authorization") or "").strip()
                if not auth_header.startswith("Bearer "):
                    return False
                supplied = auth_header[7:].strip()
                if not supplied:
                    return False
                if hmac.compare_digest(supplied, expected_token):
                    return True
                return oauth.is_valid_access_token(
                    supplied,
                    expected_resource=self._expected_resource(),
                )

            def _is_localhost_client(self) -> bool:
                host = str(self.client_address[0] if self.client_address else "")
                return host in ("127.0.0.1", "::1")

            def _validated_youtube_origin(self) -> str | None:
                origin = str(self.headers.get("Origin") or "").strip()
                return origin if origin in allowed_yt_origins else None

            def _send_cors_json(self, code: int, payload: dict[str, Any], origin: str) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path in ("/coaching/youtube-sync", "/coaching/wall-action"):
                    origin = self._validated_youtube_origin()
                    if not self._is_localhost_client() or origin is None:
                        self._send_json(403, {"error": "Forbidden origin"})
                        return
                    self.send_response(204)
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                    self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
                    self.send_header("Access-Control-Allow-Headers", "Content-Type")
                    self.end_headers()
                    return
                self.send_response(404)
                self.end_headers()

            def do_HEAD(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path in ("/mcp", "/mcp/"):
                    if not self._is_authorized():
                        self._send_unauthorized_mcp(head_only=True)
                        return
                    self.send_response(200)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if path == "/health":
                    self.send_response(200)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self) -> None:  # noqa: N802
                parts = urlsplit(self.path)
                path = parts.path
                if path == "/health":
                    self._send_json(200, {"ok": True, "server": SERVER_INFO["name"]})
                    return
                if path in (
                    "/.well-known/oauth-protected-resource/mcp",
                    "/.well-known/oauth-protected-resource/mcp/",
                    "/.well-known/oauth-protected-resource",
                ):
                    self._send_json(200, oauth.protected_resource_metadata(self._public_base()))
                    return
                if path == "/.well-known/oauth-authorization-server":
                    self._send_json(200, oauth.authorization_server_metadata(self._public_base()))
                    return
                if path == "/oauth/authorize":
                    q = {k: (v[0] if v else "") for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
                    issuer = self._public_base()
                    ok, err_code, err_desc, client, bound_resource, granted_scope = oauth.validate_authorize_request(
                        client_id=q.get("client_id", ""),
                        redirect_uri=q.get("redirect_uri", ""),
                        response_type=q.get("response_type", ""),
                        code_challenge=q.get("code_challenge", ""),
                        code_challenge_method=q.get("code_challenge_method", ""),
                        scope=q.get("scope", ""),
                        resource=q.get("resource", ""),
                        expected_resource=canonical_mcp_resource(issuer),
                    )
                    if not ok or client is None:
                        self._send_json(400, {"error": err_code, "error_description": err_desc})
                        return
                    client_name = str(client.get("client_name") or "MCP Client")
                    c_status, consent_id_or_err, pairing_code = oauth.create_consent_session(
                        client_id=q.get("client_id", ""),
                        client_name=client_name,
                        redirect_uri=q.get("redirect_uri", ""),
                        state=q.get("state", ""),
                        code_challenge=q.get("code_challenge", ""),
                        scope=granted_scope,
                        resource=bound_resource,
                        issuer=issuer,
                    )
                    if c_status != 200:
                        self._send_json(
                            c_status,
                            {"error": "too_many_requests", "error_description": consent_id_or_err},
                        )
                        return
                    consent_id = consent_id_or_err
                    server_ref._announce_pairing_code(client_name, pairing_code)
                    page = render_authorize_html(
                        client_name=client_name,
                        consent_id=consent_id,
                        resource=bound_resource,
                        scope=granted_scope,
                    )
                    self._send_html(200, page)
                    return
                if path == "/coaching/companion.user.js" and self._is_localhost_client():
                    script_path = Path(__file__).resolve().parents[1] / "velpane_concept_companion.user.js"
                    if script_path.is_file():
                        rendered = script_path.read_text(encoding="utf-8").replace(
                            "__VELPANE_MCP_PORT__", str(server_ref.bound_port)
                        )
                        body = rendered.encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/javascript; charset=utf-8")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    self._send_json(404, {"error": "Companion userscript not found"})
                    return
                if path in ("/mcp", "/mcp/"):
                    if not self._is_authorized():
                        self._send_unauthorized_mcp()
                        return
                    self._send_json(405, {"error": "Use POST /mcp with JSON-RPC 2.0."})
                    return
                self._send_json(404, {"error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802
                path = self.path.split("?", 1)[0]
                if path in ("/coaching/youtube-sync", "/coaching/wall-action"):
                    origin = self._validated_youtube_origin()
                    ctype = str(self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                    if not self._is_localhost_client() or origin is None or ctype != "application/json":
                        self._send_json(403, {"error": "Forbidden: requires localhost, YouTube Origin, and application/json"})
                        return
                    try:
                        length = int(self.headers.get("Content-Length") or 0)
                    except ValueError:
                        length = 0
                    if length <= 0:
                        self._send_cors_json(400, {"ok": False, "error": "Invalid request body length"}, origin)
                        return
                    if length > 262144:
                        self._send_cors_json(413, {"ok": False, "error": "Request body too large"}, origin)
                        return
                    try:
                        body = json.loads(self.rfile.read(length).decode("utf-8"))
                    except Exception:
                        self._send_cors_json(400, {"ok": False, "error": "Invalid JSON"}, origin)
                        return
                    if not isinstance(body, dict):
                        self._send_cors_json(400, {"ok": False, "error": "JSON object required"}, origin)
                        return
                    if path == "/coaching/youtube-sync":
                        res = engine.evaluate_youtube_sync(
                            url=str(body.get("url") or ""),
                            current_sec=float(body.get("current_sec") or 0.0),
                            paused=bool(body.get("paused", False)),
                            title=str(body.get("title") or ""),
                        )
                        self._send_cors_json(200, res, origin)
                        return
                    res = engine.handle_wall_action(
                        action=str(body.get("action") or ""),
                        segment_id=str(body.get("segment_id") or ""),
                    )
                    self._send_cors_json(200, res, origin)
                    return
                if path == "/oauth/register":
                    try:
                        length = int(self.headers.get("Content-Length") or 0)
                        if length <= 0 or length > 65536:
                            raise ValueError("Invalid body length")
                        body = json.loads(self.rfile.read(length).decode("utf-8"))
                        if not isinstance(body, dict):
                            raise ValueError("Expected JSON object")
                    except Exception:
                        self._send_json(400, {"error": "invalid_client_metadata", "error_description": "Invalid JSON body"})
                        return
                    code, payload = oauth.register_client(body)
                    self._send_json(code, payload)
                    return

                if path == "/oauth/authorize":
                    try:
                        length = int(self.headers.get("Content-Length") or 0)
                        if length <= 0 or length > 32768:
                            raise ValueError("Invalid body length")
                        raw_form = self.rfile.read(length).decode("utf-8")
                        form = {k: (v[0] if v else "") for k, v in parse_qs(raw_form, keep_blank_values=True).items()}
                    except Exception:
                        self._send_json(400, {"error": "invalid_request", "error_description": "Invalid form submission"})
                        return

                    consent_id = form.get("consent_id", "")
                    outcome, sess, msg = oauth.verify_consent_decision(
                        consent_id=consent_id,
                        decision=form.get("decision", ""),
                        supplied_pairing_code=form.get("pairing_code", ""),
                    )
                    if outcome in ("expired", "locked") or sess is None:
                        self._send_json(403, {"error": "access_denied", "error_description": msg})
                        return

                    iss = str(sess.get("issuer") or "")
                    if outcome == "denied":
                        self._send_redirect(
                            _append_query_params(
                                str(sess["redirect_uri"]),
                                {"error": "access_denied", "state": str(sess.get("state") or ""), "iss": iss},
                            )
                        )
                        return

                    if outcome == "retry":
                        self._send_html(
                            403,
                            render_authorize_html(
                                client_name=str(sess.get("client_name") or "MCP Client"),
                                consent_id=consent_id,
                                resource=str(sess.get("resource") or ""),
                                scope=str(sess.get("scope") or "coaching"),
                                error_message=msg,
                            ),
                        )
                        return

                    auth_code = oauth.create_authorization_code(
                        client_id=str(sess["client_id"]),
                        redirect_uri=str(sess["redirect_uri"]),
                        code_challenge=str(sess["code_challenge"]),
                        scope=str(sess.get("scope") or "coaching"),
                        resource=str(sess["resource"]),
                    )
                    self._send_redirect(
                        _append_query_params(
                            str(sess["redirect_uri"]),
                            {"code": auth_code, "state": str(sess.get("state") or ""), "iss": iss},
                        )
                    )
                    return

                if path == "/oauth/token":
                    try:
                        length = int(self.headers.get("Content-Length") or 0)
                        if length <= 0 or length > 65536:
                            raise ValueError("Invalid body length")
                        raw_body = self.rfile.read(length).decode("utf-8")
                        ctype = str(self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
                        if ctype == "application/json":
                            parsed = json.loads(raw_body)
                            params_map = {str(k): str(v) for k, v in (parsed.items() if isinstance(parsed, dict) else [])}
                        else:
                            params_map = {k: (v[0] if v else "") for k, v in parse_qs(raw_body, keep_blank_values=True).items()}
                    except Exception:
                        self._send_json(400, {"error": "invalid_request", "error_description": "Invalid token request body"})
                        return

                    body_client_id = params_map.get("client_id", "")
                    body_client_secret = params_map.get("client_secret", "")
                    basic_client_id: str | None = None
                    basic_client_secret: str | None = None
                    auth_hdr = str(self.headers.get("Authorization") or "").strip()
                    if auth_hdr:
                        if not auth_hdr.startswith("Basic "):
                            self._send_json(
                                401,
                                {"error": "invalid_client", "error_description": "Unsupported Authorization header scheme"},
                            )
                            return
                        try:
                            decoded = base64.b64decode(auth_hdr[6:].strip(), validate=True).decode("utf-8")
                            if ":" not in decoded:
                                raise ValueError("Missing colon in Basic credentials")
                            basic_client_id, basic_client_secret = decoded.split(":", 1)
                        except Exception:
                            self._send_json(
                                401,
                                {"error": "invalid_client", "error_description": "Malformed HTTP Basic Authorization header"},
                            )
                            return

                    code, payload = oauth.exchange_token(
                        grant_type=params_map.get("grant_type", ""),
                        expected_resource=self._expected_resource(),
                        body_client_id=body_client_id,
                        body_client_secret=body_client_secret,
                        basic_client_id=basic_client_id,
                        basic_client_secret=basic_client_secret,
                        code=params_map.get("code", ""),
                        redirect_uri=params_map.get("redirect_uri", ""),
                        code_verifier=params_map.get("code_verifier", ""),
                        refresh_token=params_map.get("refresh_token", ""),
                        resource=params_map.get("resource", ""),
                    )
                    self._send_json(code, payload)
                    return

                if path not in ("/mcp", "/mcp/"):
                    self._send_json(404, {"error": "Not found"})
                    return
                if not self._is_authorized():
                    self._send_unauthorized_mcp()
                    return

                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = 0
                if length <= 0 or length > 10 * 1024 * 1024:
                    self._send_json(400, {"error": "Invalid request body length"})
                    return

                raw = self.rfile.read(length)
                try:
                    req = json.loads(raw.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    self._send_json(
                        400,
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                    )
                    return

                req_id = req.get("id")
                method = str(req.get("method") or "")
                params = req.get("params") or {}

                if method == "initialize":
                    self._send_json(
                        200,
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {
                                "protocolVersion": MCP_PROTOCOL_VERSION,
                                "capabilities": {"tools": {"listChanged": False}},
                                "serverInfo": SERVER_INFO,
                            },
                        },
                    )
                    return

                if method == "notifications/initialized":
                    self.send_response(202)
                    self.end_headers()
                    return

                if method == "tools/list":
                    self._send_json(
                        200,
                        {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}},
                    )
                    return

                if method == "tools/call":
                    tool_name = str(params.get("name") or "")
                    tool_args = params.get("arguments") or {}
                    if not isinstance(tool_args, dict):
                        tool_args = {}
                    try:
                        tool_out = _dispatch_tool(engine, tool_name, tool_args)
                        self._send_json(
                            200,
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "result": _format_mcp_tool_result(tool_out),
                            },
                        )
                    except KeyError as exc:
                        self._send_json(
                            200,
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "error": {"code": -32601, "message": str(exc)},
                            },
                        )
                    except Exception as exc:  # noqa: BLE001
                        self._send_json(
                            200,
                            {
                                "jsonrpc": "2.0",
                                "id": req_id,
                                "result": {
                                    "content": [
                                        {"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}
                                    ],
                                    "isError": True,
                                },
                            },
                        )
                    return

                self._send_json(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    },
                )

            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

        class _ReuseServer(ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._httpd = _ReuseServer(("127.0.0.1", self.port), _McpHandler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return {"ok": True, "local_endpoint": self.local_endpoint, "port": self.bound_port}

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:  # noqa: BLE001
                pass
            self._httpd = None
            self._thread = None


class CoachingService:
    """Unified controller combining CoachingEngine, CoachingMcpServer, and CoachingTunnelManager."""

    def __init__(self, paths: AppPaths) -> None:
        self.paths = paths
        self.engine = CoachingEngine(paths)
        self.tunnel = CoachingTunnelManager()
        self.mcp: CoachingMcpServer | None = None

    def start(self, *, start_tunnel: bool = True) -> dict[str, Any]:
        cfg = load_config(self.paths).get("study", {}).get("coaching", {})
        port = int(cfg.get("mcp_port", 17421))
        token = ensure_mcp_auth_token(self.paths)
        self.mcp = CoachingMcpServer(self.engine, port=port, auth_token=token)
        mcp_info = self.mcp.start()

        tunnel_info: dict[str, Any] = {"ok": True, "provider": "none", "public_url": "", "mcp_endpoint": ""}
        if start_tunnel:
            provider = str(cfg.get("tunnel_provider", "ngrok"))
            tunnel_info = self.tunnel.start(
                port=self.mcp.bound_port,
                provider=provider,
                custom_cmd=str(cfg.get("tunnel_custom_cmd", "")),
                static_public_url=str(cfg.get("tunnel_public_url", "")),
            )
            if tunnel_info.get("ok") and tunnel_info.get("public_url"):
                self.mcp.set_public_base_url(str(tunnel_info["public_url"]))
        return {
            "ok": True,
            "local_mcp_endpoint": mcp_info["local_endpoint"],
            "auth_token": token,
            "tunnel": tunnel_info,
        }

    def stop(self) -> None:
        self.tunnel.stop()
        if self.mcp is not None:
            self.mcp.stop()
            self.mcp = None
