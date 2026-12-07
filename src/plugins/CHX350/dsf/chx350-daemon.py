#!/usr/bin/env python3
"""CHX 350 operator UI - DSF SBC backend.

Registers HTTP endpoints under ``/machine/CHX350/`` that the built-in DWC plugin
uses for things the browser cannot get from the object model:

- ``GET status``                   health probe
- ``GET fileinfo?name=<sd path>``  slicer settings from the tail of a job file
- ``GET history?limit=<n>``        job history parsed from the firmware event log
- ``GET diagnostics``              daemon + event log tail

and intercepts ``M23`` and ``M32``: a job file that does not fit the machine is neither
selected nor started, see ``chx350_jobcheck.py``.

Targets DSF 3.7 / dsf-python 3.7 on Python >= 3.11. No third-party dependencies
besides dsf-python.
"""

from __future__ import annotations

import json
import logging
import os
import select
import signal
import socket
import sys
import threading
import time
import traceback
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from chx350_eventlog import EventLogHistory  # noqa: E402
from chx350_gcode import file_info  # noqa: E402
from chx350_jobcheck import check_job, machine_tools, slicer_meta, virtual_path  # noqa: E402

PLUGIN_ID = "CHX350"
API_NAMESPACE = "CHX350"
EVENT_LOG_VIRTUAL = "0:/sys/eventlog.log"


def _read_version() -> str:
    """Version from the installed manifest, which the package build sets to the DWC version.
    DSF (and the image seed) put it next to the plugin directory: <plugins>/CHX350.json beside
    <plugins>/CHX350/dsf/<this file>"""
    plugin_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    manifest = os.path.join(os.path.dirname(plugin_dir), f"{PLUGIN_ID}.json")
    try:
        with open(manifest, "r", encoding="utf-8-sig") as handle:
            return str(json.load(handle).get("version") or "unknown")
    except (OSError, ValueError):
        return "unknown"


VERSION = _read_version()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [CHX350] %(levelname)s %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("chx350")

# --- dsf-python: robust server greeting ---------------------------------------
# dsf-python reads the DSF greeting with a fixed socket.recv(50); DSF 3.7 sends a
# longer greeting, which truncates the JSON. Read until a complete object arrived.
try:
    import socket as _socket

    from dsf.connections.base_connection import BaseConnection as _BaseConnection
    from dsf.connections.exceptions import IncompatibleVersionException as _Incompatible
    from dsf.connections.init_messages.server_init_message import ServerInitMessage as _ServerInit

    def _json_end(buffer: str) -> int:
        depth = 0
        in_str = False
        escape = False
        for index, char in enumerate(buffer):
            if in_str:
                if escape:
                    escape = False
                elif char == "\\":
                    escape = True
                elif char == '"':
                    in_str = False
            elif char == '"':
                in_str = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return index + 1
        return -1

    def _read_json_object(recv, timeout: float) -> Tuple[str, str]:
        buffer = ""
        start = time.monotonic()
        while True:
            end = _json_end(buffer)
            if end > 0:
                return buffer[:end], buffer[end:]
            if timeout and time.monotonic() - start > timeout:
                raise TimeoutError("Timeout while waiting for the DSF greeting")
            chunk = recv(4096)
            if not chunk:
                raise ConnectionError("Connection closed before the DSF greeting arrived")
            buffer += chunk.decode("utf8") if isinstance(chunk, (bytes, bytearray)) else chunk

    def _patched_connect(self, init_message, socket_file):
        self.socket = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        self.socket.connect(socket_file)
        self.socket.settimeout(self.timeout if self.timeout > 0 else None)
        json_string, leftover = _read_json_object(self.socket.recv, self.timeout)
        self.input = leftover
        server_init = _ServerInit.from_json(json.loads(json_string))
        if not server_init.is_compatible():
            raise _Incompatible(
                f"Incompatible API version (need {server_init.PROTOCOL_VERSION}, got {server_init.version})"
            )
        self.id = server_init.id
        self.send(init_message)
        response = self.receive_response()
        if not getattr(response, "success", True):
            raise Exception(
                f"Could not set connection type {init_message.mode} "
                f"({response.error_type}: {response.error_message})"
            )

    for _name in ("connect", "_connect"):
        if hasattr(_BaseConnection, _name):
            setattr(_BaseConnection, _name, _patched_connect)
except Exception:  # noqa: BLE001 - never fatal; the stock connect may just work
    pass

from dsf.connections import CommandConnection, InterceptConnection  # noqa: E402
from dsf.connections.init_messages.client_init_messages import InterceptionMode  # noqa: E402
from dsf.http import HttpResponseType  # noqa: E402
from dsf.object_model import HttpEndpointType, LogLevel  # noqa: E402
from dsf.object_model.messages import MessageType  # noqa: E402


def _member(enum, name: str, old_name: str):
    """An enum member by its dsf-python 3.7 name, else by the older name (deprecated in 3.7)"""
    value = getattr(enum, name, None)
    return value if value is not None else getattr(enum, old_name)


MESSAGE_WARNING = _member(MessageType, "WARNING", "Warning")
MESSAGE_ERROR = _member(MessageType, "ERROR", "Error")
LOG_WARN = _member(LogLevel, "WARN", "Warn")
LOG_OFF = _member(LogLevel, "OFF", "Off")

_started = time.monotonic()
_history = EventLogHistory()
_shutdown = False
# dsf-python serves every endpoint from its own thread, but all handlers share one command
# connection, which is not thread-safe: concurrent requests could mix up DSF's replies
_cmd_lock = threading.Lock()


# --- DSF helpers ----------------------------------------------------------------

def resolve_path(cmd: CommandConnection, virtual: str) -> str:
    """``0:/gcodes/x.gcode`` -> real filesystem path via DSF."""
    with _cmd_lock:
        response = cmd.resolve_path(virtual)
    real = getattr(response, "result", response)
    return real if isinstance(real, str) else str(real)


def _query(queries: dict, key: str, default: Optional[str] = None) -> Optional[str]:
    value = queries.get(key, default)
    if isinstance(value, list):
        value = value[0] if value else default
    return unquote(value) if isinstance(value, str) else default


# --- Handlers -------------------------------------------------------------------
# Each handler returns (status, body_dict)

def handle_status(_cmd: CommandConnection, _queries: dict) -> Tuple[int, dict]:
    return 200, {"version": VERSION, "uptime": round(time.monotonic() - _started, 1)}


def handle_fileinfo(cmd: CommandConnection, queries: dict) -> Tuple[int, dict]:
    name = _query(queries, "name")
    if not name or ".." in name:
        return 400, {"error": "missing or invalid 'name' parameter"}
    try:
        real = resolve_path(cmd, name)
    except Exception as exc:  # noqa: BLE001
        return 400, {"error": f"cannot resolve path: {exc}"}
    if not os.path.isfile(real):
        return 404, {"error": "file not found"}
    try:
        return 200, file_info(real, name)
    except Exception as exc:  # noqa: BLE001
        logger.warning("fileinfo failed for %s: %s", name, exc)
        return 500, {"error": str(exc)}


def handle_history(cmd: CommandConnection, queries: dict) -> Tuple[int, dict]:
    try:
        limit = int(_query(queries, "limit", "100") or "100")
    except ValueError:
        limit = 100
    try:
        real = resolve_path(cmd, EVENT_LOG_VIRTUAL)
    except Exception as exc:  # noqa: BLE001
        return 500, {"error": f"cannot resolve event log: {exc}"}
    return 200, {"entries": _history.entries(real, limit), "source": "eventlog"}


def handle_diagnostics(cmd: CommandConnection, _queries: dict) -> Tuple[int, dict]:
    tail = []
    try:
        real = resolve_path(cmd, EVENT_LOG_VIRTUAL)
        with open(real, "r", encoding="utf-8", errors="replace") as handle:
            tail = handle.readlines()[-200:]
    except Exception as exc:  # noqa: BLE001
        tail = [f"(event log not available: {exc})"]
    return 200, {
        "version": VERSION,
        "python": sys.version.split()[0],
        "uptime": round(time.monotonic() - _started, 1),
        "eventlogTail": [line.rstrip("\n") for line in tail],
    }


ENDPOINTS: Dict[str, Callable[[CommandConnection, dict], Tuple[int, dict]]] = {
    "status": handle_status,
    "fileinfo": handle_fileinfo,
    "history": handle_history,
    "diagnostics": handle_diagnostics,
}


def _make_handler(cmd: CommandConnection, func):
    async def _handler(http_conn):
        request = await http_conn.read_request()
        try:
            queries = getattr(request, "queries", {}) or {}
            status, body = func(cmd, queries)
            await http_conn.send_response(status, json.dumps(body), HttpResponseType.JSON)
        except Exception:  # noqa: BLE001
            logger.error("handler error: %s", traceback.format_exc())
            await http_conn.send_response(500, json.dumps({"error": "internal error"}), HttpResponseType.JSON)

    return _handler


def register_endpoints(cmd: CommandConnection):
    registered = []
    for path, func in ENDPOINTS.items():
        try:
            endpoint = cmd.add_http_endpoint(HttpEndpointType.GET, API_NAMESPACE, path)
            endpoint.set_endpoint_handler(_make_handler(cmd, func))
            registered.append(endpoint)
            logger.info("registered GET /machine/%s/%s", API_NAMESPACE, path)
        except Exception as exc:  # noqa: BLE001
            logger.error("failed to register %s: %s", path, exc)
    return registered


# --- Job check (M23, M32) -------------------------------------------------------
# Every way to start a job selects its file with M23 (then M24, like OrcaSlicer's "upload and
# print") or M32 (the UI's check page, classic DWC, PanelDue). This interceptor checks the file
# of both (chx350_jobcheck.py) and refuses the code on a finding: DSF then selects nothing, so
# M32 starts nothing and the M24 after an M23 fails with "no file selected". The slicer does not
# show the reply, so a finding also goes to the console and the event log as a warning. A check
# that cannot be done lets the file through, with a warning too. Left alone: M23/M32 of a job
# file, which selects the next job, M37 (simulation) and a code with P1 = "checked already",
# which the UI's check page sends with its M32 (it refuses a blocked job itself; Tim,
# 2026-12-07). RRF and DSF ignore P on M23/M32. P1 works from every client, so it is also the
# way past a finding, e.g. M32 "<file>" P1 from the console. While this daemon does not run,
# DSF selects every file unchecked.

JOB_CHECK_FILTERS = ["M23", "M32"]
_FILE_CHANNELS = ("File", "File2")
# DSF ends an interception connection on which a command fails ("Terminating connection due to
# unexpected exception", seen with GetFileInfo on the lab CHX 350, 2026-12-07) and the code then
# goes on unchecked. dsf-python 3.7.0b1, the image's, never notices a closed connection and spins
# in receive_json at full CPU: the wait for a code below watches the socket itself, and a command
# during a check gives up after this many seconds, so the thread reconnects instead
JOB_CHECK_COMMAND_TIMEOUT = 10


def _code_file_name(code) -> str:
    """The file name of ``M23/M32 "<name>"`` as DSF's Code.GetUnprecedentedString reads it;
    dsf-python's own version does not know the letter '@' of an unprecedented string"""
    params = list(getattr(code, "parameters", None) or [])
    for param in params:
        if param.letter == "@":
            return str(param.string_value)
    return " ".join(f"{param.letter}{param.string_value}" for param in params).strip()


def _checked_already(code) -> bool:
    """``P1``: the file was checked already (the UI's check page, CheckJob.vue)"""
    return any(param.letter == "P" and str(param.string_value).strip() == "1"
               for param in (getattr(code, "parameters", None) or []))


def _object_model(intercept: InterceptConnection) -> dict:
    """The object model. DSF answers GetObjectModel with {"success": true, "result": <model>}
    (IPC/Processors/Command.cs, SuccessResponseStart), and dsf-python's get_serialized_object_model
    hands that over as it is"""
    data = json.loads(intercept.get_serialized_object_model())
    if isinstance(data, dict) and "success" in data and "result" in data:
        if not data["success"]:
            raise RuntimeError(f"GetObjectModel failed: {data.get('errorMessage') or data}")
        return data["result"] or {}
    return data


def _check_selection(intercept: InterceptConnection, name: str) -> Tuple[str, List[str]]:
    """Check the file an M23/M32 selects; returns (virtual path, findings)"""
    if not name or ".." in name:
        raise ValueError(f"ungültiger Dateiname '{name}'")
    model = _object_model(intercept)
    tools = machine_tools(model)
    if not tools:
        raise ValueError("keine Werkzeuge im Objektmodell")
    path = virtual_path(name, (model.get("directories") or {}).get("gCodes"))
    real = intercept.resolve_path(path)
    real = getattr(real, "result", real)
    if not isinstance(real, str) or not os.path.isfile(real):
        raise FileNotFoundError(path)
    # The file's tail only: no further DSF command, each one that fails would end the interception
    # (see JOB_CHECK_COMMAND_TIMEOUT). The filament amounts tell which tools the job uses; without
    # them only the first tool counts as used. DSF's customInfo is not read here
    info = file_info(real, path)
    filament = info.get("filament") or []
    logger.debug("job check %s: slicer data from %s, filament %s, tools %s", path, info.get("source"), filament,
                [(t["number"], t["filament"], t["nozzleDiameter"], t["nozzleType"]) for t in tools])
    return path, check_job(slicer_meta(info["config"], {}, path), tools, filament)


def _console_warning(intercept: InterceptConnection, text: str, event_log: bool) -> None:
    """A warning in the console; in the event log too unless DSF logs the code's error reply there itself"""
    try:
        intercept.write_message(MESSAGE_WARNING, text, True, LOG_WARN if event_log else LOG_OFF)
    except Exception as exc:  # noqa: BLE001 - the code is answered all the same
        logger.warning("console message failed: %s", exc)


def _wait_for_code(intercept: InterceptConnection) -> bool:
    """Wait until DSF sends the next code; False on shutdown. Raises ConnectionError when DSF has
    closed the connection, which dsf-python 3.7.0b1 would read forever (JOB_CHECK_COMMAND_TIMEOUT)"""
    if getattr(intercept, "input", ""):
        return True  # already received
    sock = intercept.socket
    while not _shutdown:
        readable, _, _ = select.select([sock], [], [], 1.0)
        if readable:
            if sock.recv(1, socket.MSG_PEEK) == b"":
                raise ConnectionError("DSF closed the interception connection")
            return True
    return False


def _serve_job_checks(intercept: InterceptConnection) -> None:
    while not _shutdown:
        if not _wait_for_code(intercept):
            return
        intercept.timeout = 0
        code = intercept.receive_code()
        intercept.timeout = JOB_CHECK_COMMAND_TIMEOUT
        if str(getattr(code.channel, "value", code.channel)) in _FILE_CHANNELS:
            intercept.ignore_code()
            continue
        name = _code_file_name(code)
        if _checked_already(code):
            logger.info("job check %s: checked already (P1)", name)
            intercept.ignore_code()
            continue
        try:
            path, findings = _check_selection(intercept, name)
        except (TimeoutError, ConnectionError):
            raise  # the connection is gone (JOB_CHECK_COMMAND_TIMEOUT): reconnect, DSF passed the code on
        except Exception as exc:  # noqa: BLE001 - every code must be answered, or its channel hangs
            logger.debug("job check of %s failed: %s", name, exc)
            _console_warning(intercept, f"Druckdatei {name} nicht geprüft ({exc}), Auswahl zugelassen", True)
            intercept.ignore_code()
            continue
        if not findings:
            logger.info("job check %s: passed", path)
            intercept.ignore_code()
            continue
        text = f"Druckdatei {path} abgelehnt: " + "; ".join(findings)
        logger.debug("job check: %s", text)
        _console_warning(intercept, text, False)
        intercept.resolve_code(MESSAGE_ERROR, text)


def run_job_check_interceptor() -> None:
    """Thread: intercept M23/M32 and check the file, reconnecting after a lost connection"""
    while not _shutdown:
        intercept = InterceptConnection(InterceptionMode.PRE, filters=JOB_CHECK_FILTERS)
        try:
            intercept.connect()
            logger.info("intercepting %s (job check)", ", ".join(JOB_CHECK_FILTERS))
            _serve_job_checks(intercept)
        except Exception as exc:  # noqa: BLE001
            if not _shutdown:
                logger.warning("job check interceptor: %s - reconnecting", exc)
                time.sleep(2)
        finally:
            try:
                intercept.close()
            except Exception:  # noqa: BLE001
                pass


def _signal_handler(_signum, _frame):
    global _shutdown
    _shutdown = True


def main() -> None:
    signal.signal(signal.SIGTERM, _signal_handler)
    signal.signal(signal.SIGINT, _signal_handler)

    cmd = CommandConnection()
    last_error = None
    for attempt in range(1, 11):
        try:
            cmd.connect()
            last_error = None
            break
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            logger.warning("DSF connection attempt %d/10 failed: %s", attempt, exc)
            time.sleep(2)
    if last_error is not None:
        logger.error("giving up: %s", last_error)
        sys.exit(1)

    endpoints = register_endpoints(cmd)
    threading.Thread(target=run_job_check_interceptor, name="job-check", daemon=True).start()
    logger.info("ready - version %s, %d endpoints", VERSION, len(endpoints))

    try:
        while not _shutdown:
            time.sleep(1)
    finally:
        for endpoint in endpoints:
            try:
                endpoint.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            cmd.close()
        except Exception:  # noqa: BLE001
            pass
        logger.info("stopped")


if __name__ == "__main__":
    main()
