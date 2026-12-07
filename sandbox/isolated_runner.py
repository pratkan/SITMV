import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from hashlib import sha256
from pathlib import Path
from typing import Any


def file_sha256(path: str | Path) -> str:
    return sha256(Path(path).read_bytes()).hexdigest()


class IsolatedCandidateRunner:
    """Executes untrusted candidate code in a separate subprocess with a stripped env and temp CWD."""

    def __init__(self, script_path: str | Path, timeout_sec: float = 2.0) -> None:
        self.script_path = Path(script_path).resolve()
        if not self.script_path.exists():
            raise FileNotFoundError(f"Candidate script not found: {self.script_path}")
        self.timeout_sec = timeout_sec
        self.script_sha256 = file_sha256(self.script_path)
        self._jail_dir = Path(tempfile.mkdtemp(prefix="sitmv_jail_"))
        self._proc: subprocess.Popen[str] | None = None
        self._out_queue: queue.Queue[str] = queue.Queue()
        self._start_worker()

    def _sanitized_env(self) -> dict[str, str]:
        keep = ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP")
        env = {k: os.environ[k] for k in keep if k in os.environ}
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def _reader_loop(self, stream: Any) -> None:
        try:
            for line in stream:
                self._out_queue.put(line)
        except Exception:
            pass

    def _start_worker(self) -> None:
        self._proc = subprocess.Popen(
            [sys.executable, "-I", str(self.script_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self._jail_dir),
            env=self._sanitized_env(),
            bufsize=1,
        )
        self._out_queue = queue.Queue()
        t = threading.Thread(
            target=self._reader_loop, args=(self._proc.stdout,), daemon=True
        )
        t.start()

    def _restart_worker(self) -> None:
        self._terminate_worker()
        self._start_worker()

    def _terminate_worker(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
                self._proc.wait(timeout=2.0)
            except Exception:
                pass
            self._proc = None

    def __call__(self, packet: dict[str, Any]) -> dict[str, Any]:
        if self._proc is None or self._proc.poll() is not None:
            self._restart_worker()

        assert self._proc is not None and self._proc.stdin is not None
        try:
            self._proc.stdin.write(json.dumps(packet) + "\n")
            self._proc.stdin.flush()
            raw = self._out_queue.get(timeout=self.timeout_sec)
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                return {"status": "error", "reason": "non_dict_response"}
            return parsed
        except queue.Empty:
            self._restart_worker()
            return {"status": "timeout", "reason": f"exceeded_{self.timeout_sec}s"}
        except Exception as exc:
            self._restart_worker()
            return {"status": "error", "reason": type(exc).__name__}

    def close(self) -> None:
        self._terminate_worker()
        shutil.rmtree(self._jail_dir, ignore_errors=True)

    def __enter__(self) -> "IsolatedCandidateRunner":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()
