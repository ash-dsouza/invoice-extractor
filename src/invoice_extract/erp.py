"""ERP hand-off. Swap JsonlOutbox for a real adapter (SAP, NetSuite, Tally, Zoho...)."""
from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol


class ErpSink(Protocol):
    def push(self, doc_id: str, invoice: dict) -> None: ...


class JsonlOutbox:
    """Append-only outbox, idempotent per document id. A real adapter should also use
    ``doc_id`` as its idempotency key so a retry can never double-post an invoice."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def _seen(self) -> set[str]:
        if not self.path.exists():
            return set()
        return {json.loads(line)["doc_id"] for line in self.path.read_text().splitlines() if line}

    def push(self, doc_id: str, invoice: dict) -> None:
        with self._lock:
            if doc_id in self._seen():
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "doc_id": doc_id,
                "pushed_at": datetime.now(UTC).isoformat(),
                "invoice": invoice,
            }
            with self.path.open("a") as f:
                f.write(json.dumps(record) + "\n")
