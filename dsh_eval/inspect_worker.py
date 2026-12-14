"""One serial, lazily started Node inspector for an offline evaluation scope."""
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import subprocess
from threading import Lock
import time

from .formats import parse_json, validate_inspection


_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "inspect-worker.js"
_REQUEST_LIMIT = 1024 * 1024
_RESPONSE_LIMIT = 16 * 1024 * 1024
_MAX_ID = 2**53 - 1
_CLEANUP_ERROR = "Could not confirm inspect worker cleanup"


class InspectWorkerError(RuntimeError):
    """A transport failure, distinct from a recording outcome."""


def _exchange(process, request, deadline):
    # Python 3.12 supports nonblocking pipes on Windows too. Read before
    # writing so an unsolicited frame cannot become the next reply.
    source, sink = process.stdout.fileno(), process.stdin.fileno()
    pending = memoryview(request)
    response = bytearray()
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise InspectWorkerError("Inspect worker exited")
        try:
            chunk = os.read(source, min(65536, _RESPONSE_LIMIT - len(response)))
        except BlockingIOError:
            chunk = None
        if chunk is not None:
            if not chunk or pending:
                raise InspectWorkerError("Unexpected inspect worker output")
            response.extend(chunk)
            end = chunk.find(b"\n")
            if end != -1:
                if end != len(chunk) - 1:
                    raise InspectWorkerError("Unexpected inspect worker output")
                return response
            if len(response) == _RESPONSE_LIMIT:
                raise InspectWorkerError("Inspect worker response too large")
            continue
        if pending:
            try:
                written = os.write(sink, pending)
            except BlockingIOError:
                pass
            else:
                if not written:
                    raise InspectWorkerError("Cannot write inspect request")
                pending = pending[written:]
                continue
        time.sleep(0.0005)
    raise InspectWorkerError("Inspect worker timed out")


class InspectorWorker:
    def __init__(self, timeout=30):
        if type(timeout) not in (float, int) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Expected a finite positive inspect timeout")
        self._timeout = timeout
        self._lock = Lock()
        self._process = None
        self._cleanup_failed = False
        self._starts = 0
        self._request_id = 0

    @property
    def starts(self):
        return self._starts

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.close()
        except InspectWorkerError:
            if exc is None:
                raise

    def _start(self):
        self._process = subprocess.Popen(
            ["node", str(_SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        self._starts += 1
        os.set_blocking(self._process.stdin.fileno(), False)
        os.set_blocking(self._process.stdout.fileno(), False)

    def inspect(self, run_dir):
        with self._exclusive():
            return self._inspect(run_dir)

    @contextmanager
    def _exclusive(self):
        if not self._lock.acquire(blocking=False):
            raise InspectWorkerError("Inspect worker is busy")
        try:
            yield
        finally:
            self._lock.release()

    def _inspect(self, run_dir):
        if self._cleanup_failed:
            raise InspectWorkerError(_CLEANUP_ERROR)
        try:
            deadline = time.monotonic() + self._timeout
            # Match inspect.js argument checks before abspath can turn "" into cwd.
            directory = os.fspath(run_dir)
            if not isinstance(directory, str) or not directory or directory.startswith("--") or "\0" in directory:
                raise InspectWorkerError("Invalid inspect directory")
            directory = os.path.abspath(directory)
            if self._request_id == _MAX_ID:
                self._stop(force=False)
            request_id = self._request_id + 1
            request = {"inspectProtocolVersion": 1, "requestId": request_id, "runDir": directory}
            line = (json.dumps(request, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
            if len(line) > _REQUEST_LIMIT:
                raise InspectWorkerError("Inspect request too large")
            if self._process is None:
                self._start()
            raw = _exchange(self._process, line, deadline)
            reply = parse_json(raw.decode("utf-8"))
            if (not isinstance(reply, dict) or reply.keys() != {"inspectProtocolVersion", "requestId", "report"}
                    or type(reply["inspectProtocolVersion"]) is not int or reply["inspectProtocolVersion"] != 1
                    or type(reply["requestId"]) is not int or reply["requestId"] != request_id):
                raise InspectWorkerError("Invalid inspect worker reply")
            validate_inspection(reply["report"], directory)
            # A full frame can hide a trailing byte, and parsing can outlast the worker.
            # Reject faults already visible without waiting for another request or EOF.
            if self._process.poll() is not None:
                raise InspectWorkerError("Inspect worker exited")
            try:
                os.read(self._process.stdout.fileno(), 1)
            except BlockingIOError:
                pass
            else:
                raise InspectWorkerError("Unexpected inspect worker output")
            if time.monotonic() >= deadline:
                raise InspectWorkerError("Inspect worker timed out")
            self._request_id = request_id
            return reply["report"]
        except BaseException as error:
            try:
                self._stop(force=True)
            except InspectWorkerError as cleanup_error:
                if isinstance(error, Exception):
                    raise cleanup_error from None
            if isinstance(error, (OSError, subprocess.SubprocessError)):
                raise InspectWorkerError("Cannot communicate with inspect worker") from None
            if isinstance(error, (ValueError, TypeError, RecursionError)):
                raise InspectWorkerError("Invalid inspect worker data") from None
            raise

    def close(self):
        with self._exclusive():
            self._stop(force=self._cleanup_failed)

    def _stop(self, *, force):
        process = self._process
        if process is None:
            return
        interrupted = None
        clean = force
        if not force:
            try:
                if process.poll() is None:
                    process.stdin.close()
                    clean = process.wait(timeout=1) == 0 and os.read(process.stdout.fileno(), 1) == b""
            except (OSError, subprocess.TimeoutExpired):
                pass
            except KeyboardInterrupt as error:
                interrupted = error

        # Keep ownership and forbid a replacement until exit and both pipe
        # closures are confirmed. A later close() may retry failed cleanup.
        self._cleanup_failed = True
        for _ in range(2):
            for stream in (process.stdin, process.stdout):
                try:
                    stream.close()
                except OSError:
                    pass
                except KeyboardInterrupt as error:
                    interrupted = error
            try:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=1)
                if not process.stdin.closed or not process.stdout.closed:
                    continue
                self._process = None
                self._cleanup_failed = False
                self._request_id = 0
                break
            except (OSError, subprocess.TimeoutExpired):
                pass
            except KeyboardInterrupt as error:
                interrupted = error
        if interrupted:
            raise interrupted
        if self._cleanup_failed:
            raise InspectWorkerError(_CLEANUP_ERROR)
        if not clean:
            raise InspectWorkerError("Inspect worker did not shut down cleanly")
