"""Adapta operações de Notas ao transporte privado do portal."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from .service import Notes, NotesError


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("action")
    options = parser.parse_args()
    try:
        result = Notes(options.home).execute(options.action, json.load(sys.stdin))
    except NotesError as error:
        reply = {"ok": False, "error": {"code": error.code, "message": str(error), "details": error.details}}
    except (OSError, sqlite3.Error, ImportError, ValueError):
        reply = {"ok": False, "error": {"code": "notes_unavailable", "message": "O armazenamento de Notas está indisponível."}}
    else:
        reply = {"ok": True, "data": result}
    print(json.dumps(reply, ensure_ascii=False))


if __name__ == "__main__":
    main()
