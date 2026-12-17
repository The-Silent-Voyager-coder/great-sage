"""Loopback-only HTTP control plane.

This is a presentation/control surface, not a new execution path: agent runs
go through ``AgentService`` and every tool call still crosses the Phase 4
security pipeline. Mutating API calls require a per-server token; the default
bind is loopback only.
"""

from __future__ import annotations

import html
import ipaddress
import json
import logging
import re
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlparse

from greatsage.control.errors import (
    ControlBusyError,
    ControlNotFoundError,
    ControlUnavailableError,
    ControlValidationError,
)
from greatsage.control.state import ControlState
from greatsage.control.web import INDEX_HTML

log = logging.getLogger("greatsage.control.server")

MAX_BODY_BYTES = 64 * 1024
_APPROVAL_PATH = re.compile(r"^/api/approvals/([A-Za-z0-9_-]+)/(approve|reject)$")
_MEMORY_PATH = re.compile(r"^/api/memories/([A-Za-z0-9_-]+)$")
_MEMORY_UPDATE_PATH = re.compile(r"^/api/memories/([A-Za-z0-9_-]+)/update$")
_MEMORY_DELETE_PATH = re.compile(r"^/api/memories/([A-Za-z0-9_-]+)/delete$")
_PLAN_PATH = re.compile(r"^/api/plans/([A-Za-z0-9_-]+)$")
_PLAN_APPROVE_PATH = re.compile(r"^/api/plans/([A-Za-z0-9_-]+)/approve$")
_PLAN_RUN_PATH = re.compile(r"^/api/plans/([A-Za-z0-9_-]+)/run$")
_RUN_PATH = re.compile(r"^/api/runs/([A-Za-z0-9_-]+)$")
_TASK_PATH = re.compile(r"^/api/tasks/([A-Za-z0-9_-]+)$")
_TASK_CANCEL_PATH = re.compile(r"^/api/tasks/([A-Za-z0-9_-]+)/cancel$")
_TASK_RESUME_PATH = re.compile(r"^/api/tasks/([A-Za-z0-9_-]+)/resume$")
_DELEGATION_CANCEL_PATH = re.compile(
    r"^/api/delegation/([A-Za-z0-9_-]+)/cancel$"
)
_CHAT_SESSION_PATH = re.compile(r"^/api/chat/sessions/([A-Za-z0-9_-]+)$")
_CHAT_SESSION_DELETE_PATH = re.compile(
    r"^/api/chat/sessions/([A-Za-z0-9_-]+)/delete$"
)


class ControlServer:
    """A local HTTP server bound to loopback by default."""

    def __init__(
        self,
        runtime: Any,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        token: str | None = None,
    ) -> None:
        if not _is_loopback(host):
            raise ControlValidationError(
                "the control plane only binds to loopback (127.0.0.1 or localhost)"
            )
        if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
            raise ControlValidationError("port must be an integer 0..65535")
        self.state = ControlState(runtime, token=token or secrets.token_urlsafe(32))
        self._httpd = _ControlHTTPServer((host, port), _Handler, self.state)
        self.host = str(self._httpd.server_address[0])
        self.port = int(self._httpd.server_address[1])
        self._serving = False

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/"

    @property
    def token(self) -> str:
        return self.state.token

    def serve_forever(self) -> None:
        self._serving = True
        try:
            self._httpd.serve_forever(poll_interval=0.2)
        finally:
            self._serving = False

    def stop(self) -> None:
        try:
            if self._serving:
                self._httpd.shutdown()
        finally:
            try:
                self._httpd.server_close()
            finally:
                self.state.close()


class _ControlHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        state: ControlState,
    ) -> None:
        self.state = state
        super().__init__(server_address, handler)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    server_version = "GreatSageControl/1"
    _body = b""

    @property
    def _state(self) -> ControlState:
        return cast(_ControlHTTPServer, self.server).state

    def do_GET(self) -> None:  # noqa: N802 (stdlib handler name)
        if not self._valid_host():
            return
        path = urlparse(self.path).path
        if path == "/":
            page = INDEX_HTML.replace(
                "__GREATSAGE_TOKEN__", html.escape(self._state.token, quote=True)
            )
            self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if path == "/api/state":
            if not self._authorized():
                return
            try:
                payload = self._state.snapshot()
            except Exception as exc:
                log.warning(
                    "control-plane state failed: %s", exc, extra={"component": "control"}
                )
                self._send_json(500, {"error": "state unavailable"})
                return
            self._send_json(200, payload)
            return
        if path in ("/api/plans", "/api/tasks", "/api/runs", "/api/workspaces"):
            if not self._authorized():
                return
            self._handle_list(path)
            return
        if path == "/api/chat/sessions":
            if not self._authorized():
                return
            try:
                data = self._state.chat_sessions()
            except Exception as exc:
                self._send_state_error(exc)
                return
            self._send_json(200, data)
            return
        if path in (
            "/api/activity",
            "/api/logs",
            "/api/tools",
            "/api/system",
            "/api/services",
        ):
            if not self._authorized():
                return
            self._handle_read(path)
            return
        if path == "/api/memories":
            if not self._authorized():
                return
            self._handle_memory_list()
            return
        match = _MEMORY_PATH.match(path)
        if match:
            if not self._authorized():
                return
            self._handle_memory_detail(unquote(match.group(1)))
            return
        match = _RUN_PATH.match(path)
        if match:
            if not self._authorized():
                return
            self._handle_run_detail(unquote(match.group(1)))
            return
        match = _CHAT_SESSION_PATH.match(path)
        if match:
            if not self._authorized():
                return
            try:
                data = self._state.get_chat(unquote(match.group(1)))
            except Exception as exc:
                self._send_state_error(exc)
                return
            self._send_json(200, data)
            return
        match = _PLAN_PATH.match(path)
        if match:
            if not self._authorized():
                return
            self._handle_plan_detail(unquote(match.group(1)))
            return
        match = _TASK_PATH.match(path)
        if match:
            if not self._authorized():
                return
            self._handle_task_detail(unquote(match.group(1)))
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802 (stdlib handler name)
        if not self._valid_host():
            return
        # Drain the body before auth/path checks: closing with unread bytes
        # makes Windows clients see a connection reset instead of our status.
        if not self._read_body():
            return
        if not self._authorized():
            return
        path = urlparse(self.path).path
        if path == "/api/agent":
            self._handle_start()
            return
        if path == "/api/chat":
            self._handle_chat_send()
            return
        if path == "/api/chat/clear":
            self._handle_chat_clear()
            return
        match = _CHAT_SESSION_DELETE_PATH.match(path)
        if match:
            self._handle_chat_delete(unquote(match.group(1)))
            return
        if path == "/api/memories":
            self._handle_memory_add()
            return
        if path == "/api/memories/reindex":
            self._handle_memory_reindex()
            return
        if path == "/api/voice/transcribe":
            self._handle_voice_transcribe()
            return
        if path == "/api/voice/speak":
            self._handle_voice_speak()
            return
        if path == "/api/schedules/tick":
            self._handle_schedule_tick()
            return
        if path == "/api/plans":
            self._handle_plan_create()
            return
        if path == "/api/workspaces/scan":
            self._handle_workspace_scan()
            return
        if path in ("/api/agent/cancel", "/api/run/cancel"):
            self._state.cancel()
            self._send_json(200, self._state.run_snapshot())
            return
        match = _APPROVAL_PATH.match(path)
        if match:
            request_id = unquote(match.group(1))
            approve = match.group(2) == "approve"
            accepted = self._state.decide(request_id, approve=approve)
            if not accepted:
                self._send_json(404, {"error": "approval is not pending"})
                return
            self._send_json(200, self._state.run_snapshot())
            return
        match = _MEMORY_UPDATE_PATH.match(path)
        if match:
            self._handle_memory_update(unquote(match.group(1)))
            return
        match = _MEMORY_DELETE_PATH.match(path)
        if match:
            self._handle_memory_delete(unquote(match.group(1)))
            return
        match = _PLAN_APPROVE_PATH.match(path)
        if match:
            self._handle_plan_approve(unquote(match.group(1)))
            return
        match = _PLAN_RUN_PATH.match(path)
        if match:
            self._handle_plan_run(unquote(match.group(1)))
            return
        match = _TASK_CANCEL_PATH.match(path)
        if match:
            self._handle_task_cancel(unquote(match.group(1)))
            return
        match = _TASK_RESUME_PATH.match(path)
        if match:
            self._handle_task_resume(unquote(match.group(1)))
            return
        match = _DELEGATION_CANCEL_PATH.match(path)
        if match:
            self._handle_delegation_cancel(unquote(match.group(1)))
            return
        self._send_json(404, {"error": "not found"})

    def do_OPTIONS(self) -> None:  # noqa: N802 (stdlib handler name)
        self.send_response(405)
        self.send_header("Allow", "GET, POST")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle_start(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        try:
            run = self._state.start_agent(
                payload.get("prompt"),
                session_id=payload.get("session_id"),
                provider=payload.get("provider"),
                model=payload.get("model"),
                max_steps=payload.get("max_steps"),
            )
        except ControlBusyError as exc:
            self._send_json(409, {"error": str(exc)})
            return
        except ControlValidationError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        except Exception as exc:
            log.warning(
                "control-plane start failed: %s", exc, extra={"component": "control"}
            )
            self._send_json(500, {"error": "could not start agent run"})
            return
        self._send_json(202, run)

    def _handle_list(self, path: str) -> None:
        try:
            if path == "/api/plans":
                self._send_json(200, {"plans": self._state.list_plans()})
            elif path == "/api/workspaces":
                self._send_json(200, {"workspaces": self._state.list_workspaces()})
            elif path == "/api/runs":
                self._send_json(200, {"runs": self._state.list_agent_runs()})
            else:
                self._send_json(200, {"tasks": self._state.list_tasks()})
        except Exception as exc:
            self._send_state_error(exc)

    def _handle_read(self, path: str) -> None:
        query = self._query()
        try:
            if path == "/api/activity":
                data = self._state.activity(
                    query=query.get("query"),
                    event=query.get("event"),
                    source=query.get("source"),
                    limit=query.get("limit"),
                )
            elif path == "/api/logs":
                data = self._state.logs(
                    lines=query.get("lines"),
                    level=query.get("level"),
                )
            elif path == "/api/tools":
                data = self._state.tools()
            elif path == "/api/services":
                data = self._state.services()
            else:
                data = self._state.system()
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, data)

    def _handle_chat_send(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        try:
            data = self._state.send_chat(
                payload.get("message"), session_id=payload.get("session_id")
            )
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, data)

    def _handle_chat_delete(self, session_id: str) -> None:
        if not self._read_confirmed():
            return
        try:
            data = self._state.delete_chat(session_id)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, data)

    def _handle_chat_clear(self) -> None:
        if not self._read_confirmed():
            return
        try:
            data = self._state.clear_chat()
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, data)

    def _handle_plan_create(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        try:
            plan = self._state.create_plan(
                payload.get("goal"),
                workspace_id=payload.get("workspace_id"),
                workspace_root=payload.get("workspace_root"),
            )
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(201, {"plan": plan})

    def _handle_workspace_scan(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        try:
            workspace = self._state.scan_workspace(payload.get("root"))
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, {"workspace": workspace})

    def _handle_run_detail(self, task_id: str) -> None:
        try:
            run = self._state.get_agent_run(task_id)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, {"run": run})

    def _handle_plan_detail(self, plan_id: str) -> None:
        try:
            plan = self._state.get_plan(plan_id)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, {"plan": plan})

    def _handle_task_detail(self, task_id: str) -> None:
        try:
            task = self._state.get_task(task_id)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, {"task": task})

    def _handle_memory_list(self) -> None:
        query = self._query()
        try:
            data = self._state.list_memories(
                query=query.get("query"),
                memory_type=query.get("type"),
                source=query.get("source"),
                provenance=query.get("provenance"),
                minimum_confidence=query.get("min_confidence"),
                semantic=query.get("semantic"),
                limit=query.get("limit"),
                offset=query.get("offset"),
            )
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, data)

    def _handle_memory_detail(self, memory_id: str) -> None:
        query = self._query()
        try:
            memory = self._state.get_memory(
                memory_id,
                reveal=query.get("reveal"),
                include_expired=query.get("include_expired"),
                include_deleted=query.get("include_deleted"),
            )
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, {"memory": memory})

    def _handle_memory_add(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        try:
            memory = self._state.add_memory(
                payload.get("content"),
                memory_type=payload.get("type"),
                source=payload.get("source"),
                provenance=payload.get("provenance"),
                confidence=payload.get("confidence"),
                expires_at=payload.get("expires_at"),
                session_id=payload.get("session_id"),
            )
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(201, {"memory": memory})

    def _handle_memory_update(self, memory_id: str) -> None:
        payload = self._read_json()
        if payload is None:
            return
        changes = {
            key: payload[key]
            for key in ("content", "confidence", "expires_at")
            if key in payload
        }
        try:
            memory = self._state.update_memory(memory_id, **changes)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, {"memory": memory})

    def _handle_memory_delete(self, memory_id: str) -> None:
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("confirm") is not True:
            self._send_json(400, {"error": "explicit confirmation required"})
            return
        try:
            result = self._state.delete_memory(memory_id)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, result)

    def _handle_memory_reindex(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        if payload.get("confirm") is not True:
            self._send_json(400, {"error": "explicit confirmation required"})
            return
        try:
            result = self._state.reindex_memory(limit=payload.get("limit"))
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, result)

    def _handle_plan_approve(self, plan_id: str) -> None:
        if not self._read_approved():
            return
        try:
            plan = self._state.approve_plan(plan_id)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, {"plan": plan})

    def _handle_plan_run(self, plan_id: str) -> None:
        if not self._read_approved():
            return
        try:
            run = self._state.start_task(plan_id)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(202, run)

    def _handle_task_cancel(self, task_id: str) -> None:
        try:
            result = self._state.cancel_task(task_id)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, result)

    def _handle_task_resume(self, task_id: str) -> None:
        if not self._read_approved():
            return
        try:
            run = self._state.start_resume(task_id)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(202, run)

    def _handle_voice_transcribe(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        try:
            transcript = self._state.voice_transcribe(payload.get("text"))
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, {"transcript": transcript})

    def _handle_voice_speak(self) -> None:
        payload = self._read_json()
        if payload is None:
            return
        try:
            speech = self._state.voice_speak(payload.get("text"))
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, {"speech": speech})

    def _handle_schedule_tick(self) -> None:
        if not self._read_confirmed():
            return
        try:
            result = self._state.scheduler_tick()
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, result)

    def _handle_delegation_cancel(self, task_id: str) -> None:
        try:
            result = self._state.cancel_delegation(task_id)
        except Exception as exc:
            self._send_state_error(exc)
            return
        self._send_json(200, result)

    def _read_approved(self) -> bool:
        payload = self._read_json()
        if payload is None:
            return False
        if payload.get("approved") is not True:
            self._send_json(400, {"error": "explicit approval required"})
            return False
        return True

    def _read_confirmed(self) -> bool:
        payload = self._read_json()
        if payload is None:
            return False
        if payload.get("confirm") is not True:
            self._send_json(400, {"error": "explicit confirmation required"})
            return False
        return True

    def _send_state_error(self, exc: Exception) -> None:
        if isinstance(exc, ControlNotFoundError):
            self._send_json(404, {"error": str(exc)})
            return
        if isinstance(exc, ControlBusyError):
            self._send_json(409, {"error": str(exc)})
            return
        if isinstance(exc, ControlUnavailableError):
            self._send_json(503, {"error": str(exc)})
            return
        if isinstance(exc, ControlValidationError):
            self._send_json(400, {"error": str(exc)})
            return
        log.warning(
            "control-plane request failed: %s", exc, extra={"component": "control"}
        )
        self._send_json(500, {"error": "control request failed"})

    def _query(self) -> dict[str, str]:
        """Last value for each query-string parameter (bounded by the URL)."""
        parsed = parse_qs(urlparse(self.path).query)
        return {key: values[-1] for key, values in parsed.items() if values}

    def _read_body(self) -> bool:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._body = b""
            return True
        try:
            length = int(raw_length)
        except ValueError:
            self._send_json(400, {"error": "invalid Content-Length"})
            return False
        if length < 0:
            self._send_json(400, {"error": "invalid Content-Length"})
            return False
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"error": "request body too large"})
            return False
        self._body = self.rfile.read(length) if length else b""
        return True

    def _read_json(self) -> dict[str, Any] | None:
        if not self._body:
            self._send_json(400, {"error": "JSON body required"})
            return None
        try:
            parsed = json.loads(self._body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "invalid JSON"})
            return None
        if not isinstance(parsed, dict):
            self._send_json(400, {"error": "JSON object required"})
            return None
        return parsed

    def _valid_host(self) -> bool:
        # DNS-rebinding defense: only answer requests addressed to this
        # loopback server, not an attacker-controlled name resolving to it.
        port = int(cast(_ControlHTTPServer, self.server).server_address[1])
        supplied = self.headers.get("Host", "")
        allowed = {
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            f"[::1]:{port}",
        }
        if port == 80:
            allowed.update({"127.0.0.1", "localhost", "[::1]"})
        if supplied in allowed:
            return True
        self._send_json(403, {"error": "forbidden host"})
        return False

    def _authorized(self) -> bool:
        supplied = self.headers.get("X-GreatSage-Token")
        if supplied is None or not secrets.compare_digest(
            supplied.encode("utf-8", "replace"),
            self._state.token.encode("utf-8"),
        ):
            self._send_json(403, {"error": "forbidden"})
            return False
        return True

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        if content_type.startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; connect-src 'self'; "
                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
            )
        self.end_headers()
        if body:
            self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        log.debug(
            "control http %s - %s",
            self.address_string(),
            format % args,
            extra={"component": "control"},
        )


def _is_loopback(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
