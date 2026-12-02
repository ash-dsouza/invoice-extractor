"""Orchestration: ingest -> extract -> validate -> route -> (auto-approve | review queue)."""
from __future__ import annotations

import hashlib
import logging
import uuid

from .config import Settings
from .erp import ErpSink
from .extractor import Extractor
from .ingest import load_pages, sniff
from .routing import route
from .schema import SCALAR_FIELDS, Issue, RawInvoice, Severity, Status
from .store import Store, number_key, vendor_key
from .validation import ValidationResult, validate

log = logging.getLogger(__name__)
_EXT = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}


class ReviewBlocked(Exception):
    """A human submission still has errors and was not forced."""

    def __init__(self, issues: list[Issue]):
        super().__init__("validation errors remain")
        self.issues = issues


class NotReviewable(Exception):
    pass


class Pipeline:
    def __init__(self, settings: Settings, store: Store, extractor: Extractor, sink: ErpSink):
        self.settings, self.store, self.extractor, self.sink = settings, store, extractor, sink
        settings.uploads_dir.mkdir(parents=True, exist_ok=True)

    # ---- automatic path ------------------------------------------------------------------
    def process(self, filename: str, data: bytes) -> dict:
        sha = hashlib.sha256(data).hexdigest()
        if existing := self.store.find_by_hash(sha):
            if existing["status"] != Status.FAILED.value:
                return existing  # same bytes uploaded twice: idempotent
            self.store.delete(existing["id"])  # let failed files be retried

        doc_id = uuid.uuid4().hex[:12]
        kind = sniff(data)
        path = self.settings.uploads_dir / f"{doc_id}{_EXT.get(kind, '.bin')}"
        path.write_bytes(data)
        base = {"id": doc_id, "filename": filename, "sha256": sha, "file_path": str(path)}

        try:
            raw = self.extractor.extract(load_pages(data, self.settings))
        except Exception as e:  # ingest/model/network failure: park it, never lose the file
            log.exception("extraction failed for %s", filename)
            self.store.insert(**base, status=Status.FAILED.value, error=str(e))
            return self.store.get(doc_id)

        result = self._check(raw, doc_id)
        decision = route(raw, result.issues, self.settings)
        self.store.insert(
            **base,
            status=decision.status.value,
            raw=raw.model_dump(mode="json"),
            invoice=result.invoice.model_dump(mode="json"),
            issues=[i.model_dump(mode="json") for i in result.issues],
            flags=[f.model_dump(mode="json") for f in decision.flags],
            vendor_key=vendor_key(result.invoice.vendor_name),
            invoice_number=number_key(result.invoice.invoice_number),
        )
        if decision.status is Status.AUTO_APPROVED:
            self.sink.push(doc_id, result.invoice.model_dump(mode="json"))
        return self.store.get(doc_id)

    def _check(self, raw: RawInvoice, doc_id: str) -> ValidationResult:
        result = validate(raw, self.settings)
        inv = result.invoice
        dup = self.store.find_duplicate(
            vendor_key(inv.vendor_name), number_key(inv.invoice_number), doc_id
        )
        if dup:
            result.issues.append(
                Issue(
                    field="invoice_number",
                    code="possible_duplicate",
                    message=f"Same vendor and invoice number as {dup['filename']} ({dup['id']})",
                    severity=Severity.ERROR,
                )
            )
        return result

    # ---- human path ----------------------------------------------------------------------
    def review(
        self,
        doc_id: str,
        *,
        reviewer: str,
        fields: dict[str, str | None],
        line_items: list[dict[str, str | None]],
        note: str | None = None,
        force: bool = False,
    ) -> dict:
        self._reviewable(doc_id)
        unknown = set(fields) - set(SCALAR_FIELDS)
        if unknown:
            raise ValueError(f"unknown fields: {sorted(unknown)}")
        corrected = RawInvoice.from_values(fields, line_items)  # confidence 1.0: a human said so
        result = self._check(corrected, doc_id)
        if result.has_errors and not force:
            raise ReviewBlocked(result.issues)
        if force and not (note and note.strip()):
            raise ValueError("A note is required when approving with validation errors.")

        self.store.update(
            doc_id,
            status=Status.APPROVED.value,
            invoice=result.invoice.model_dump(mode="json"),
            issues=[i.model_dump(mode="json") for i in result.issues],
            reviewed_raw=corrected.model_dump(mode="json"),
            reviewer=reviewer,
            review_note=note,
            forced=int(force and result.has_errors),
            vendor_key=vendor_key(result.invoice.vendor_name),
            invoice_number=number_key(result.invoice.invoice_number),
        )
        self.sink.push(doc_id, result.invoice.model_dump(mode="json"))
        return self.store.get(doc_id)

    def reject(self, doc_id: str, *, reviewer: str, note: str | None = None) -> dict:
        self._reviewable(doc_id)
        self.store.update(doc_id, status=Status.REJECTED.value, reviewer=reviewer, review_note=note)
        return self.store.get(doc_id)

    def _reviewable(self, doc_id: str) -> dict:
        doc = self.store.get(doc_id)
        if doc is None:
            raise KeyError(doc_id)
        if doc["status"] not in (Status.NEEDS_REVIEW.value, Status.FAILED.value):
            raise NotReviewable(f"Document is already {doc['status']}")
        return doc
