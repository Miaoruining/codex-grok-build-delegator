#!/usr/bin/env python3
"""Install Grok Build Delegator into Codex and Grok homes."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from installer_core import InstallerError, install


def main() -> int:
    parser = argparse.ArgumentParser(description="Install Grok Build Delegator")
    parser.add_argument("--codex-home", default=os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    parser.add_argument("--grok-home", default=os.environ.get("GROK_HOME", str(Path.home() / ".grok")))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        result = install(Path(__file__).resolve().parents[1], Path(args.codex_home), Path(args.grok_home), args.dry_run)
    except InstallerError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

