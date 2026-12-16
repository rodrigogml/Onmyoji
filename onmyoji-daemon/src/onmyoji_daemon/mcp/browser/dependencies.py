"""Prepara os componentes opcionais do navegador sob a conta do daemon."""

from __future__ import annotations

from importlib import invalidate_caches, metadata
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory

from ...config_publication import write_instance_text
from ...runtime import run_with_progress
from ...state_layout import managed_state_path
from ..artifacts import reject_links
from ..runtime import MCP_REQUIREMENT, mcp_runtime_python
from .configuration import BrowserError


PLAYWRIGHT_REQUIREMENT = "playwright>=1.59,<2"
_OVERLAY = re.compile(r"packages-[a-f0-9]{16}")


def chrome_executable() -> Path | None:
    for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        folder = os.environ.get(name)
        if folder:
            path = Path(folder) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if path.is_file():
                return path
    return None


class BrowserDependencies:
    """Utiliza o Python da instância e guarda componentes adicionais em área local."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.directory = managed_state_path(self.root, "mcp", "browser-runtime", legacy=("configs/mcp/browser-runtime",))
        self.browsers = self.directory / "chromium"
        self.record = self.directory / "installed.json"

    def _installed(self) -> dict:
        try:
            if self.record.resolve() != self.record:
                return {}
            result = json.loads(self.record.read_text(encoding="utf-8"))
            return result if isinstance(result, dict) else {}
        except (OSError, ValueError, RecursionError):
            return {}

    def _packages(self, installed: dict | None = None) -> Path | None:
        record = self._installed() if installed is None else installed
        name = record.get("packages")
        if not isinstance(name, str) or not _OVERLAY.fullmatch(name):
            return None
        path = self.directory / name
        return path if path.is_dir() and path.resolve() == path else None

    def _versions(self, installed: dict) -> dict:
        packages = self._packages(installed)
        versions = {}
        for name, minimum, maximum in (("playwright", (1, 59), (2, 0)), ("mcp", (2, 0), (3, 0))):
            try:
                if packages is not None:
                    found = next(metadata.Distribution.discover(name=name, path=[str(packages)]), None)
                else:
                    found = None
                raw = found.version if found else metadata.version(name)
                version = tuple(map(int, raw.split(".")[:2]))
                versions[name] = raw if minimum <= version < maximum else None
            except (metadata.PackageNotFoundError, TypeError, ValueError):
                versions[name] = None
        return versions

    def _browser(self, installed: dict, playwright_version: str | None) -> tuple[Path | None, str | None]:
        chrome = chrome_executable()
        if chrome is not None:
            return chrome, "chrome"
        value = installed.get("browser")
        if playwright_version and installed.get("browser_version") == playwright_version and isinstance(value, str):
            path = self.browsers / value
            resolved = path.resolve()
            if path == resolved and resolved.is_relative_to(self.browsers) and resolved.is_file():
                return resolved, "chromium"
        return None, None

    def inspect(self) -> dict:
        installed = self._installed()
        versions = self._versions(installed)
        _, browser = self._browser(installed, versions["playwright"]) if os.name == "nt" else (None, None)
        return {"windows": os.name == "nt", "playwright": bool(versions["playwright"]),
                "mcp": bool(versions["mcp"]), "chrome": browser is not None, "browser": browser,
                "ready": os.name == "nt" and browser is not None and all(versions.values())}

    def python_path(self) -> str | None:
        path = self._packages()
        return str(path) if path else None

    def load_playwright(self) -> Path:
        installed = self._installed()
        executable, _ = self._browser(installed, self._versions(installed)["playwright"])
        if executable is None:
            raise BrowserError("chrome_unavailable", 503)
        packages = self._packages(installed)
        if packages and "playwright" not in sys.modules:
            path = str(packages)
            if path not in sys.path:
                sys.path.insert(0, path)
            invalidate_caches()
        return executable

    def install(self, announce) -> None:
        """Instala Playwright/MCP e, quando necessário, baixa Chromium para a instância."""
        from ...management import pip_invocation

        if os.name != "nt":
            raise BrowserError("browser_requires_windows", 409)
        installed = self._installed()
        versions = self._versions(installed)
        executable = mcp_runtime_python(self.root)
        scratch = self.root / "tmp" / "browser-install"
        reject_links(scratch)
        reject_links(self.directory)
        scratch.mkdir(parents=True, exist_ok=True)
        self.directory.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="prepare-", dir=scratch) as path:
            stage = Path(path)
            environment = {key: value for key, value in os.environ.items() if key.upper() not in {
                "PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "PIP_TARGET", "PIP_PREFIX", "PIP_USER",
                "PLAYWRIGHT_DOWNLOAD_HOST", "PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST", "NODE_OPTIONS",
            }}
            environment.update(PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", TEMP=path, TMP=path, TMPDIR=path,
                               PLAYWRIGHT_BROWSERS_PATH=str(self.browsers))
            if not all(versions.values()):
                announce("packages")
                destination = stage / "packages"
                command = pip_invocation(executable, [
                    "install", "--disable-pip-version-check", "--no-input", "--no-cache-dir", "--target",
                    str(destination), PLAYWRIGHT_REQUIREMENT, MCP_REQUIREMENT,
                ])
                self._run(command, environment, "browser_packages_failed")
                installed["packages"] = "packages-" + secrets.token_hex(8)
                destination.rename(self.directory / installed["packages"])
                self._save(installed)
                versions = self._versions(installed)
            packages = self._packages(installed)
            if packages:
                environment["PYTHONPATH"] = str(packages)
            if not all(versions.values()):
                raise BrowserError("browser_packages_failed", 503)
            if not self._browser(installed, versions["playwright"])[0]:
                announce("chromium")
                reject_links(self.browsers)
                self._run([str(executable), "-B", "-m", "playwright", "install", "chromium", "--no-shell"],
                          environment, "browser_download_failed")
                probe = ("from playwright.sync_api import sync_playwright; "
                         "p = sync_playwright().start(); print(p.chromium.executable_path); p.stop()")
                try:
                    result = subprocess.run([str(executable), "-B", "-c", probe], env=environment, capture_output=True,
                                            text=True, timeout=20, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
                    binary = Path(result.stdout.strip()).resolve(strict=True)
                    installed["browser"] = str(binary.relative_to(self.browsers))
                    installed["browser_version"] = versions["playwright"]
                except (OSError, ValueError, subprocess.SubprocessError):
                    raise BrowserError("browser_download_failed", 503) from None
                self._save(installed)
            if not self.inspect()["ready"]:
                raise BrowserError("browser_unavailable", 503)

    @staticmethod
    def _run(command: list[str], environment: dict, error: str):
        try:
            code, _ = run_with_progress(command, environment=environment, timeout=600,
                                        stage="Preparando o navegador", progress=None)
        except RuntimeError:
            raise BrowserError(error, 503) from None
        if code:
            raise BrowserError(error, 503)

    def _save(self, installed: dict):
        write_instance_text(self.root, self.record, json.dumps(installed) + "\n")
