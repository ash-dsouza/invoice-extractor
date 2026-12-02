"""HTTP API + review UI. Run with: invoice-extract serve"""
from __future__ import annotations

from pathlib import Path

from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .config import Settings
from .erp import JsonlOutbox
from .extractor import build_extractor
from .ingest import sniff
from .pipeline import NotReviewable, Pipeline, ReviewBlocked
from .store import Store

STATIC = Path(__file__).parent / "static"


class ReviewIn(BaseModel):
    reviewer: str = Field(min_length=1, max_length=80)
    fields: dict[str, str | None]
    line_items: list[dict[str, str | None]] = []
    note: str | None = Field(default=None, max_length=1000)
    force: bool = False


class RejectIn(BaseModel):
    reviewer: str = Field(min_length=1, max_length=80)
    note: str | None = Field(default=None, max_length=1000)


def _summary(d: dict) -> dict:
    inv = d.get("invoice") or {}
    return {
        "id": d["id"],
        "filename": d["filename"],
        "status": d["status"],
        "created_at": d["created_at"],
        "vendor_name": inv.get("vendor_name"),
        "invoice_number": inv.get("invoice_number"),
        "total": inv.get("total"),
        "currency": inv.get("currency"),
        "flag_count": len(d.get("flags") or []),
        "error": d.get("error"),
    }


def create_app(pipeline: Pipeline | None = None) -> FastAPI:
    if pipeline is None:
        settings = Settings.from_env()
        pipeline = Pipeline(
            settings, Store(settings.db_path), build_extractor(settings), JsonlOutbox(settings.outbox_path)
        )
    pl = pipeline
    app = FastAPI(title="Invoice extraction", version="0.1.0")

    @app.get("/", include_in_schema=False)
    def ui():
        return FileResponse(STATIC / "review.html")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.post("/documents", status_code=201)
    def upload(file: UploadFile = File(...)):
        limit = pl.settings.max_upload_mb * 1024 * 1024
        data = file.file.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"File exceeds {pl.settings.max_upload_mb} MB")
        if not data or sniff(data) is None:
            raise HTTPException(415, "Upload a PDF, PNG, JPEG or WebP file")
        return _summary(pl.process(file.filename or "upload", data))

    @app.get("/documents")
    def list_documents(status: str | None = None):
        return [_summary(d) for d in pl.store.list(status)]

    @app.get("/documents/{doc_id}")
    def get_document(doc_id: str):
        d = pl.store.get(doc_id)
        if d is None:
            raise HTTPException(404, "No such document")
        return d

    @app.get("/documents/{doc_id}/file")
    def get_file(doc_id: str):
        d = pl.store.get(doc_id)
        if d is None:
            raise HTTPException(404, "No such document")
        path = Path(d["file_path"])
        with path.open("rb") as fh:
            media = sniff(fh.read(16)) or "application/octet-stream"
        return FileResponse(path, media_type=media)

    @app.post("/documents/{doc_id}/review")
    def review(doc_id: str, body: ReviewIn):
        try:
            return pl.review(
                doc_id, reviewer=body.reviewer, fields=body.fields,
                line_items=body.line_items, note=body.note, force=body.force,
            )
        except KeyError:
            raise HTTPException(404, "No such document")
        except NotReviewable as e:
            raise HTTPException(409, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))
        except ReviewBlocked as e:
            return JSONResponse(
                status_code=422,
                content={"detail": "Validation errors remain", "issues": [i.model_dump(mode="json") for i in e.issues]},
            )

    @app.post("/documents/{doc_id}/reject")
    def reject(doc_id: str, body: RejectIn = Body(...)):
        try:
            return pl.reject(doc_id, reviewer=body.reviewer, note=body.note)
        except KeyError:
            raise HTTPException(404, "No such document")
        except NotReviewable as e:
            raise HTTPException(409, str(e))

    return app


def app_factory() -> FastAPI:  # uvicorn --factory invoice_extract.api:app_factory
    return create_app()
