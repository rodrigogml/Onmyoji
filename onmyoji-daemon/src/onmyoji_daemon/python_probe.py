"""Sonda autônoma. Executada pelo interpretador selecionado com -I -B, inclusive sem MCP."""
from __future__ import annotations

import importlib.metadata as metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import sysconfig


def writable(path):
    directory = Path(path)
    while not directory.exists() and directory.parent != directory:
        directory = directory.parent
    return directory.is_dir() and os.access(directory, os.W_OK | os.X_OK)


def inventory(requirements):
    # Um interpretador recém-instalado pode ter apenas a biblioteca padrão e o pip.
    try:
        from packaging.requirements import Requirement
    except ImportError:
        try:
            from pip._vendor.packaging.requirements import Requirement
        except ImportError:
            Requirement = None

    installed = {}
    for distribution in metadata.distributions():
        try:
            name, version = distribution.metadata["Name"], distribution.version
            if (name and version and re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", name)
                    and re.fullmatch(r"[a-zA-Z0-9_.+!-]{1,80}", version)):
                installed.setdefault(re.sub("[-_.]+", "-", name).lower(), [name, version])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    matches = {}
    for item in requirements:
        matches[item] = None
        if Requirement is not None:
            try:
                requirement = Requirement(item)
                key = re.sub("[-_.]+", "-", requirement.name).lower()
                if key in installed:
                    matches[item] = requirement.specifier.contains(installed[key][1])
            except ValueError:
                continue
    return {"installed": installed, "matches": matches}


def main():
    requirements = json.load(sys.stdin)
    result = {
        "version": ".".join(map(str, sys.version_info[:3])),
        "supported": sys.version_info >= (3, 11),
        "prefix": sys.prefix,
        "base": getattr(sys, "_base_executable", sys.executable),
        "virtual": sys.prefix != sys.base_prefix,
        "writable": all(writable(sysconfig.get_path(key)) for key in ("purelib", "platlib", "scripts")),
        "pip": importlib.util.find_spec("pip") is not None,
        "venv": importlib.util.find_spec("venv") is not None,
        "ensurepip": importlib.util.find_spec("ensurepip") is not None,
    }
    if requirements:
        result.update(inventory(requirements))
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
