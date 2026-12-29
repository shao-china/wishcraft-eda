"""Runtime discovery and bridge driver for EasyEDA Pro CLI (lceda-pro / easyeda-pro).

Strictly follows EasyEDA Pro `cli-for-ai.md` specification:
- Never hardcode stale assumptions when live CLI help is available;
- Normalize paths with forward slashes (`C:/...`);
- Always inspect top-level `ok` envelope on JSON responses;
- Cleanly manage and close editor sessions.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

COMMON_WINDOWS_CLI_PATHS = (
    r"D:\english-file\lceda-pro\lceda-pro.exe",
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
    r"C:\Program Files\easyeda-pro\easyeda-pro.exe",
    r"C:\Program Files (x86)\lceda-pro\lceda-pro.exe",
    r"C:\Program Files (x86)\easyeda-pro\easyeda-pro.exe",
    r"D:\Program Files\lceda-pro\lceda-pro.exe",
    r"D:\Program Files\easyeda-pro\easyeda-pro.exe",
)


def to_posix_path(path: str | Path) -> str:
    """Normalize filesystem path to forward-slash representation per cli-for-ai.md."""
    return str(Path(path).resolve()).replace("\\", "/")


def locate_easyeda_cli() -> str | None:
    """Discover lceda-pro or easyeda-pro executable via env vars, PATH, or common install roots."""
    for env_var in ("LCEDA_PRO_PATH", "EASYEDA_PRO_PATH"):
        candidate = os.environ.get(env_var, "").strip()
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())

    for binary in ("lceda-pro", "lceda-pro.exe", "easyeda-pro", "easyeda-pro.exe"):
        resolved = shutil.which(binary)
        if resolved:
            return str(Path(resolved).resolve())

    for raw in COMMON_WINDOWS_CLI_PATHS:
        p = Path(raw)
        if p.is_file():
            return str(p.resolve())

    return None


def read_installed_client_version(exe_path: str | None = None) -> str | None:
    """Read sibling `version` metadata file shipped alongside lceda-pro.exe if available."""
    exe = exe_path or locate_easyeda_cli()
    if not exe:
        return None
    ver_file = Path(exe).parent / "version"
    if ver_file.is_file():
        return ver_file.read_text(encoding="utf-8", errors="replace").strip()
    return None


@dataclass
class CliCapabilities:
    """Runtime-discovered capabilities of the installed EasyEDA Pro client."""

    executable: str | None
    installed_version: str | None
    bridge_reachable: bool = False
    help_header: str = ""
    discovered_commands: list[str] = field(default_factory=list)
    bundled_docs: list[str] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "python_version": sys.version.split()[0],
            "executable": self.executable,
            "installed_version": self.installed_version,
            "bridge_reachable": self.bridge_reachable,
            "help_header": self.help_header,
            "discovered_commands": self.discovered_commands,
            "bundled_docs": self.bundled_docs,
            "error": self.error,
        }


class EasyEdaCliDriver:
    """Driver for EasyEDA Pro CLI bridge commands and live session JavaScript execution."""

    def __init__(self, executable: str | None = None, default_timeout_sec: int = 12) -> None:
        self.executable = executable or locate_easyeda_cli()
        self.default_timeout_sec = default_timeout_sec

    def run_raw(self, args: list[str], timeout_sec: int | None = None) -> dict[str, Any]:
        """Execute CLI command and return normalized envelope checking top-level `ok`."""
        if not self.executable:
            return {
                "ok": False,
                "error": "未找到 lceda-pro / easyeda-pro 可执行文件，请设置 LCEDA_PRO_PATH 环境变量。",
            }

        timeout = timeout_sec if timeout_sec is not None else self.default_timeout_sec
        try:
            proc = subprocess.run(
                [self.executable, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "executable": self.executable,
                "args": args,
                "error": f"CLI 命令超时 ({timeout}s)：请确认嘉立创EDA专业版桌面客户端已启动且允许本地桥接通信。",
            }
        except Exception as exc:
            return {
                "ok": False,
                "executable": self.executable,
                "args": args,
                "error": str(exc),
            }

        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()
        parsed_json: dict[str, Any] | list[Any] | None = None
        if stdout:
            try:
                parsed_json = json.loads(stdout)
            except json.JSONDecodeError:
                parsed_json = None

        if isinstance(parsed_json, dict) and "ok" in parsed_json:
            ok = bool(parsed_json["ok"])
            err = parsed_json.get("error")
        else:
            ok = proc.returncode == 0 and bool(stdout or stderr == "")
            err = stderr or (None if ok else f"Process exited with code {proc.returncode}")

        return {
            "ok": ok,
            "executable": self.executable,
            "args": args,
            "returncode": proc.returncode,
            "data": parsed_json,
            "stdout": stdout if parsed_json is None else None,
            "stderr": stderr or None,
            "error": err,
        }

    def discover_capabilities(self, probe_bridge: bool = False) -> CliCapabilities:
        """Inspect installed binary, bundled AI docs, and optionally probe live editor bridge."""
        ver = read_installed_client_version(self.executable)
        bundled_docs: list[str] = []
        if self.executable:
            docs_dir = Path(self.executable).parent / "docs"
            if docs_dir.is_dir():
                bundled_docs = sorted(p.name for p in docs_dir.glob("*.md"))

        caps = CliCapabilities(
            executable=self.executable,
            installed_version=ver,
            bundled_docs=bundled_docs,
        )
        if not self.executable:
            caps.error = "EasyEDA Pro executable not found on disk."
            return caps

        if not probe_bridge:
            return caps

        help_res = self.run_raw(["--help"], timeout_sec=6)
        if help_res.get("ok") and help_res.get("stdout"):
            lines = str(help_res["stdout"]).splitlines()
            caps.help_header = lines[0] if lines else ""
            for ln in lines[1:]:
                stripped = ln.strip()
                if stripped and not stripped.startswith("-"):
                    token = stripped.split()[0]
                    if token.isalpha() and token.islower() and token not in caps.discovered_commands:
                        caps.discovered_commands.append(token)

        sess_res = self.run_raw(["session", "list"], timeout_sec=6)
        caps.bridge_reachable = bool(sess_res.get("ok"))
        if not caps.bridge_reachable:
            caps.error = sess_res.get("error")
        return caps

    def search_commands(self, keyword: str) -> dict[str, Any]:
        """Run `lceda-pro --search <keyword>` to dynamically find commands."""
        return self.run_raw(["--search", keyword], timeout_sec=6)

    def query_doc(self, sub_args: list[str]) -> dict[str, Any]:
        """Run `lceda-pro doc ...` to inspect live editor API or format fields."""
        return self.run_raw(["doc", *sub_args], timeout_sec=8)

    def open_session(self, project_path: str | Path) -> dict[str, Any]:
        """Open an .eprj3 project in EasyEDA Pro and return session response."""
        return self.run_raw(["open", "--path", to_posix_path(project_path)], timeout_sec=20)

    def list_sessions(self) -> dict[str, Any]:
        """List active editor windows / sessions."""
        return self.run_raw(["session", "list"], timeout_sec=8)

    def close_session(self, session_id: str) -> dict[str, Any]:
        """Close an active editor session cleanly so windows do not pile up."""
        return self.run_raw(["session", "close", "--session", session_id], timeout_sec=10)

    def invoke_js(self, session_id: str, js_code: str, timeout_sec: int = 45) -> dict[str, Any]:
        """Execute JavaScript against `eda.*` extension API inside an open editor session."""
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tmp:
            tmp.write(js_code)
            script_path = to_posix_path(tmp.name)
        try:
            return self.run_raw(
                ["invoke", "--session", session_id, "--code-file", script_path],
                timeout_sec=timeout_sec,
            )
        finally:
            Path(script_path).unlink(missing_ok=True)
