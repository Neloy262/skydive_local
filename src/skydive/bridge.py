"""Typed Python wrapper around the native Swift macOS bridge binary."""

from __future__ import annotations

import hashlib
import json
import os
import select
import shlex
import shutil
import subprocess
import threading
import weakref
from pathlib import Path
from typing import Any, Callable


class BridgeError(RuntimeError):
    """Raised when the macOS bridge binary fails to compile or execute."""


def _terminate_daemon_proc(proc: subprocess.Popen[str] | None) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None and proc.stdin is not None:
            try:
                proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
            try:
                proc.stdin.close()
            except OSError:
                pass
        if proc.poll() is None:
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=0.5)
    except OSError:
        pass
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


class MacBridge:
    def __init__(
        self,
        binary_path: Path,
        source_path: Path,
        ssh_target: str | None = None,
        remote_binary_rel: str = ".skydive/mac_bridge",
        use_daemon: bool | None = None,
    ) -> None:
        self.binary_path = Path(binary_path)
        self.source_path = Path(source_path)
        cleaned_target = ssh_target.strip() if isinstance(ssh_target, str) else ""
        self.ssh_target: str | None = cleaned_target or None
        self.remote_binary_rel = remote_binary_rel
        self.use_daemon: bool = (
            bool(use_daemon)
            if use_daemon is not None
            else (os.getenv("SKYDIVE_BRIDGE_DAEMON", "1") != "0")
        )
        self._synced_remote_hash: str | None = None
        self._remote_home: str | None = None
        self._remote_binary_abs: str | None = None
        self._daemon_proc: subprocess.Popen[str] | None = None
        self._daemon_lock = threading.Lock()
        self._daemon_supported = True
        self._closed = False
        self._finalizer = weakref.finalize(self, _terminate_daemon_proc, None)

    @property
    def is_remote(self) -> bool:
        return bool(self.ssh_target)

    def _ssh_base_args(self) -> list[str]:
        return [
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=5",
            "-o",
            "ControlMaster=auto",
            "-o",
            "ControlPersist=120",
            "-o",
            "ControlPath=/tmp/skydive-ssh-%C",
        ]

    def run_os_command(
        self,
        argv: list[str],
        *,
        input_text: str | None = None,
        timeout: float = 10.0,
        cwd: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        """Run an OS command locally or inside the configured remote macOS VM via SSH."""
        if not self.is_remote:
            return subprocess.run(
                argv,
                input=input_text,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        assert self.ssh_target is not None
        remote_cmd = " ".join(shlex.quote(str(a)) for a in argv)
        if cwd:
            cd_target = "~" if cwd == "~" else shlex.quote(cwd)
            remote_cmd = f"cd {cd_target} && {remote_cmd}"
        return subprocess.run(
            ["/usr/bin/ssh", *self._ssh_base_args(), self.ssh_target, remote_cmd],
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def get_remote_home(self) -> str:
        """Return $HOME on the remote VM (or local Path.home() when local)."""
        if not self.is_remote:
            return str(Path.home())
        if self._remote_home is not None:
            return self._remote_home
        proc = self.run_os_command(["/bin/sh", "-c", 'printf %s "$HOME"'], timeout=10.0)
        home = proc.stdout.strip()
        if proc.returncode != 0 or not home:
            raise BridgeError(
                f"Failed to query $HOME on {self.ssh_target} (exit {proc.returncode}): {proc.stderr.strip()}"
            )
        self._remote_home = home
        return home

    def get_disk_usage(self) -> tuple[float, float]:
        """Return (free_gb, total_gb) for root volume on local Mac or remote VM."""
        if not self.is_remote:
            disk = shutil.disk_usage("/")
            return round(disk.free / (1024**3), 1), round(disk.total / (1024**3), 1)
        proc = self.run_os_command(["/bin/df", "-k", "/"], timeout=5.0)
        if proc.returncode != 0:
            return 0.0, 0.0
        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        if len(lines) < 2:
            return 0.0, 0.0
        parts = lines[-1].split()
        try:
            total_kb = int(parts[1])
            avail_kb = int(parts[3])
            return round(avail_kb / (1024**2), 1), round(total_kb / (1024**2), 1)
        except (IndexError, ValueError):
            return 0.0, 0.0

    def _source_files(self) -> list[Path]:
        if self.source_path.is_dir():
            return sorted(self.source_path.glob("*.swift"))
        if self.source_path.exists():
            return [self.source_path]
        return []

    def _reset_daemon_locked(self) -> None:
        proc = self._daemon_proc
        self._daemon_proc = None
        self._finalizer.detach()
        _terminate_daemon_proc(proc)

    def close(self) -> None:
        """Terminate any active persistent mac_bridge daemon subprocess."""
        with self._daemon_lock:
            self._closed = True
            self._reset_daemon_locked()

    def __enter__(self) -> MacBridge:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def ensure_compiled(self) -> Path:
        """Compile MacBridge Swift sources to bin/mac_bridge if missing or stale (and sync to VM if remote)."""
        source_files = self._source_files()
        needs_build = not self.binary_path.exists()
        if not needs_build and source_files:
            latest_src_mtime = max(p.stat().st_mtime for p in source_files)
            needs_build = self.binary_path.stat().st_mtime < latest_src_mtime

        if needs_build:
            if not source_files:
                raise BridgeError(f"Swift bridge source not found: {self.source_path}")
            self.binary_path.parent.mkdir(parents=True, exist_ok=True)
            base_cmd = [
                "/usr/bin/swiftc",
                "-O",
                "-swift-version",
                "5",
                "-module-cache-path",
                "/tmp/swift-module-cache",
            ]
            src_args = [str(p) for p in source_files]
            target_cmd = [*base_cmd, "-target", "arm64-apple-macos14.0", *src_args, "-o", str(self.binary_path)]
            proc = subprocess.run(target_cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode != 0:
                fallback_cmd = [*base_cmd, *src_args, "-o", str(self.binary_path)]
                proc = subprocess.run(fallback_cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode != 0:
                raise BridgeError(
                    f"Failed to compile MacBridge Swift sources (exit {proc.returncode}): {proc.stderr.strip()}"
                )
            with self._daemon_lock:
                self._reset_daemon_locked()

        if self.is_remote:
            assert self.ssh_target is not None
            digest = hashlib.sha256(self.binary_path.read_bytes()).hexdigest()
            if self._synced_remote_hash != digest or self._remote_binary_abs is None:
                remote_home = self.get_remote_home()
                remote_abs = f"{remote_home.rstrip('/')}/{self.remote_binary_rel.lstrip('/')}"
                remote_dir = str(Path(remote_abs).parent)
                mk = self.run_os_command(["/bin/mkdir", "-p", remote_dir], timeout=10.0)
                if mk.returncode != 0:
                    raise BridgeError(f"Failed to create remote bridge dir on {self.ssh_target}: {mk.stderr.strip()}")
                scp = subprocess.run(
                    ["/usr/bin/scp", *self._ssh_base_args(), str(self.binary_path), f"{self.ssh_target}:{remote_abs}"],
                    capture_output=True,
                    text=True,
                    timeout=30.0,
                )
                if scp.returncode != 0:
                    raise BridgeError(f"Failed to copy mac_bridge to {self.ssh_target}: {scp.stderr.strip()}")
                ch = self.run_os_command(["/bin/chmod", "+x", remote_abs], timeout=10.0)
                if ch.returncode != 0:
                    raise BridgeError(f"Failed to chmod remote mac_bridge on {self.ssh_target}: {ch.stderr.strip()}")
                self._synced_remote_hash = digest
                self._remote_binary_abs = remote_abs
                with self._daemon_lock:
                    self._reset_daemon_locked()

        return self.binary_path

    def _start_daemon_locked(self, binary: Path) -> subprocess.Popen[str] | None:
        if self._daemon_proc is not None and self._daemon_proc.poll() is None:
            return self._daemon_proc
        self._reset_daemon_locked()
        if self.is_remote:
            assert self.ssh_target is not None
            assert self._remote_binary_abs is not None
            cmd = [
                "/usr/bin/ssh",
                *self._ssh_base_args(),
                self.ssh_target,
                f"{shlex.quote(self._remote_binary_abs)} daemon",
            ]
        else:
            cmd = [str(binary), "daemon"]
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            self._daemon_proc = proc
            self._finalizer.detach()
            self._finalizer = weakref.finalize(self, _terminate_daemon_proc, proc)
            return proc
        except OSError:
            self._daemon_proc = None
            return None

    def _run_json_daemon(self, binary: Path, args: list[str], timeout: float) -> dict[str, Any] | None:
        if not args:
            return None
        payload = json.dumps({"cmd": args[0], "args": args[1:]}, ensure_ascii=False) + "\n"
        with self._daemon_lock:
            if self._closed or not self._daemon_supported:
                return None
            proc = self._start_daemon_locked(binary)
            if proc is None or proc.stdin is None or proc.stdout is None:
                return None
            try:
                proc.stdin.write(payload)
                proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                self._reset_daemon_locked()
                return None

            try:
                ready, _, _ = select.select([proc.stdout], [], [], timeout)
            except (OSError, ValueError):
                self._reset_daemon_locked()
                return None

            if not ready:
                self._reset_daemon_locked()
                return None

            try:
                line = proc.stdout.readline()
            except (OSError, ValueError):
                self._reset_daemon_locked()
                return None

            if not line:
                self._reset_daemon_locked()
                return None

            try:
                parsed = json.loads(line)
            except json.JSONDecodeError:
                self._reset_daemon_locked()
                return None

            if isinstance(parsed, dict):
                err = str(parsed.get("error", ""))
                if parsed.get("ok") is False and err.startswith("unknown_subcommand"):
                    self._daemon_supported = False
                    self._reset_daemon_locked()
                    return None
                return parsed
            return None

    def _run_json_oneshot(self, binary: Path, args: list[str], timeout: float) -> dict[str, Any]:
        if self.is_remote:
            assert self._remote_binary_abs is not None
            proc = self.run_os_command([self._remote_binary_abs, *args], timeout=timeout)
        else:
            proc = subprocess.run(
                [str(binary), *args],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        stdout = proc.stdout.strip()
        if proc.returncode != 0 and not stdout:
            raise BridgeError(
                f"mac_bridge {' '.join(args)} failed (exit {proc.returncode}): {proc.stderr.strip()}"
            )
        try:
            return json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise BridgeError(
                f"Invalid JSON from mac_bridge {' '.join(args)}: {stdout!r} (stderr={proc.stderr.strip()!r})"
            ) from exc

    def _run_json(self, args: list[str], timeout: float = 10.0) -> dict[str, Any]:
        binary = self.ensure_compiled()
        if self.use_daemon and self._daemon_supported and not self._closed:
            daemon_res = self._run_json_daemon(binary, args, timeout)
            if daemon_res is not None:
                return daemon_res
        return self._run_json_oneshot(binary, args, timeout)

    def ping(self) -> dict[str, Any]:
        """Ping the persistent bridge daemon (returns daemon PID if active)."""
        if not self.use_daemon:
            return {"ok": True, "pong": False, "daemon": False}
        binary = self.ensure_compiled()
        res = self._run_json_daemon(binary, ["ping"], timeout=5.0)
        if res is not None:
            return res
        return {"ok": False, "pong": False, "daemon": False}

    def check_permissions(self, prompt: bool = False) -> dict[str, Any]:
        args = ["permissions"]
        if prompt:
            args.append("--prompt")
        return self._run_json(args, timeout=30.0 if prompt else 10.0)

    def check_abort(self) -> dict[str, Any]:
        return self._run_json(["check-abort"], timeout=5.0)

    def is_abort_pressed(self) -> bool:
        try:
            return bool(self.check_abort().get("aborted", False))
        except Exception:
            return False

    def get_state(self) -> dict[str, Any]:
        return self._run_json(["state"], timeout=10.0)

    def get_ui_tree(
        self,
        pid: int | None = None,
        max_elements: int = 60,
        query: str = "",
    ) -> dict[str, Any]:
        args = ["ui-tree", "--max-elements", str(max_elements)]
        if pid is not None:
            args.extend(["--pid", str(pid)])
        if query.strip():
            args.extend(["--query", query.strip()])
        return self._run_json(args, timeout=15.0)

    def click(
        self,
        x: int,
        y: int,
        double: bool = False,
        right: bool = False,
        pid: int | None = None,
        role: str = "",
    ) -> dict[str, Any]:
        args = ["click", "--x", str(int(x)), "--y", str(int(y))]
        if double:
            args.append("--double")
        if right:
            args.append("--right")
        if pid is not None:
            args.extend(["--pid", str(int(pid))])
        if role:
            args.extend(["--role", role])
        return self._run_json(args, timeout=10.0)

    def type_text(
        self,
        text: str,
        submit: bool = False,
        pid: int | None = None,
        method: str = "auto",
    ) -> dict[str, Any]:
        args = ["type", "--text", text]
        if submit:
            args.append("--submit")
        if pid is not None:
            args.extend(["--pid", str(int(pid))])
        if method and method != "auto":
            args.extend(["--method", method])
        return self._run_json(args, timeout=15.0)

    def press_hotkey(self, keys: str, pid: int | None = None) -> dict[str, Any]:
        args = ["hotkey", "--keys", keys]
        if pid is not None:
            args.extend(["--pid", str(int(pid))])
        return self._run_json(args, timeout=10.0)

    def ocr_screen(self, max_items: int = 60) -> dict[str, Any]:
        return self._run_json(
            ["ocr-screen", "--max-items", str(int(max_items))],
            timeout=15.0,
        )

    def scroll(
        self,
        direction: str = "down",
        amount: int = 6,
        pid: int | None = None,
    ) -> dict[str, Any]:
        args = ["scroll", "--direction", direction, "--amount", str(int(amount))]
        if pid is not None:
            args.extend(["--pid", str(int(pid))])
        return self._run_json(args, timeout=10.0)

    def manage_window(
        self,
        action: str,
        pid: int | None = None,
        title: str = "",
    ) -> dict[str, Any]:
        args = ["window", "--action", action]
        if pid is not None:
            args.extend(["--pid", str(int(pid))])
        if title.strip():
            args.extend(["--title", title.strip()])
        return self._run_json(args, timeout=10.0)

    def get_window_frame(self, pid: int | None = None) -> dict[str, Any]:
        return self.manage_window(action="get_frame", pid=pid)

    def list_windows(self, pid: int | None = None) -> dict[str, Any]:
        return self.manage_window(action="list", pid=pid)

    def focus_window(self, title: str = "", pid: int | None = None) -> dict[str, Any]:
        return self.manage_window(action="focus", pid=pid, title=title)

    def set_value(
        self,
        x: int,
        y: int,
        value: str,
        pid: int | None = None,
        role: str = "",
    ) -> dict[str, Any]:
        args = ["set-value", "--x", str(int(x)), "--y", str(int(y)), "--value", str(value)]
        if pid is not None:
            args.extend(["--pid", str(int(pid))])
        if role:
            args.extend(["--role", role])
        return self._run_json(args, timeout=10.0)

    def list_menu_items(
        self,
        pid: int | None = None,
        query: str = "",
        max_items: int = 80,
    ) -> dict[str, Any]:
        args = ["menu-list", "--max-items", str(int(max_items))]
        if pid is not None:
            args.extend(["--pid", str(int(pid))])
        if query.strip():
            args.extend(["--query", query.strip()])
        return self._run_json(args, timeout=12.0)

    def click_menu_item(
        self,
        path: str,
        pid: int | None = None,
    ) -> dict[str, Any]:
        args = ["menu-click", "--path", path]
        if pid is not None:
            args.extend(["--pid", str(int(pid))])
        return self._run_json(args, timeout=12.0)

    def record_utterance(
        self,
        out_path: Path,
        mode: str = "ptt",
        max_seconds: float = 30.0,
        speech_db: float = -35.0,
        silence_db: float = -42.0,
        silence_duration: float = 1.2,
        on_event: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        binary = self.ensure_compiled()
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(binary),
            "record",
            "--out",
            str(out_path),
            "--mode",
            mode,
            "--max-seconds",
            str(max_seconds),
            "--speech-db",
            str(speech_db),
            "--silence-db",
            str(silence_db),
            "--silence-duration",
            str(silence_duration),
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        stderr_lines: list[str] = []
        stdout_chunks: list[str] = []

        def _read_stderr() -> None:
            assert proc.stderr is not None
            while True:
                try:
                    raw_line = proc.stderr.readline()
                except ValueError:
                    break
                if not raw_line:
                    break
                line = raw_line.strip()
                if not line:
                    continue
                stderr_lines.append(line)
                if on_event is not None:
                    try:
                        payload = json.loads(line)
                        event = payload.get("event")
                        if isinstance(event, str):
                            on_event(event)
                    except json.JSONDecodeError:
                        pass

        def _read_stdout() -> None:
            assert proc.stdout is not None
            try:
                data = proc.stdout.read()
                if data:
                    stdout_chunks.append(data)
            except ValueError:
                pass

        reader = threading.Thread(target=_read_stderr, daemon=True)
        stdout_reader = threading.Thread(target=_read_stdout, daemon=True)
        reader.start()
        stdout_reader.start()

        wait_timeout = None if mode == "ptt" else max_seconds + 30.0
        try:
            proc.wait(timeout=wait_timeout)
        except KeyboardInterrupt:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)
            raise
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)
            return {"status": "timeout"}
        finally:
            reader.join(timeout=2.0)
            stdout_reader.join(timeout=2.0)
            if proc.stdout is not None:
                try:
                    proc.stdout.close()
                except OSError:
                    pass
            if proc.stderr is not None:
                try:
                    proc.stderr.close()
                except OSError:
                    pass

        stdout_str = "".join(stdout_chunks).strip()
        if not stdout_str:
            return {
                "status": "error",
                "error": "empty_recorder_output",
                "stderr": "\n".join(stderr_lines),
            }
        try:
            return json.loads(stdout_str)
        except json.JSONDecodeError as exc:
            raise BridgeError(
                f"Invalid JSON from mac_bridge record: {stdout_str!r}"
            ) from exc
