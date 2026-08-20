#!/usr/bin/env python3
"""Safely uninstall Grok Build Delegator managed files."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from installer_core import InstallerError, uninstall


def main() -> int:
    parser = argparse.ArgumentParser(description="Uninstall Grok Build Delegator")
    parser.add_argument("--codex-home", default=os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    parser.add_argument("--grok-home", default=os.environ.get("GROK_HOME", str(Path.home() / ".grok")))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--purge-data", action="store_true")
    args = parser.parse_args()
    try:
        result = uninstall(Path(args.codex_home), Path(args.grok_home), args.dry_run, args.purge_data)
    except InstallerError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
