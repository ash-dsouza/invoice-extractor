from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Settings


def _pipeline(settings: Settings):
    from .erp import JsonlOutbox
    from .extractor import build_extractor
    from .pipeline import Pipeline
    from .store import Store

    return Pipeline(settings, Store(settings.db_path), build_extractor(settings), JsonlOutbox(settings.outbox_path))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="invoice-extract")
    sub = p.add_subparsers(dest="cmd", required=True)

    proc = sub.add_parser("process", help="extract one or more files and print the outcome")
    proc.add_argument("files", nargs="+", type=Path)

    serve = sub.add_parser("serve", help="run the API and review UI")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    ev = sub.add_parser("eval", help="score extraction against labelled invoices")
    ev.add_argument("directory", type=Path, help="folder of invoice.pdf + invoice.json pairs")

    args = p.parse_args(argv)
    settings = Settings.from_env()

    if args.cmd == "process":
        pl = _pipeline(settings)
        for f in args.files:
            d = pl.process(f.name, f.read_bytes())
            print(json.dumps({"id": d["id"], "file": f.name, "status": d["status"],
                              "flags": [x["message"] for x in d.get("flags") or []],
                              "error": d.get("error")}, indent=2))
        return 0
    if args.cmd == "serve":
        import uvicorn

        uvicorn.run("invoice_extract.api:app_factory", factory=True, host=args.host, port=args.port)
        return 0
    from .evaluate import run_eval

    return run_eval(args.directory, settings)


if __name__ == "__main__":
    sys.exit(main())
