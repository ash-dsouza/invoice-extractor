import pytest
from fastapi.testclient import TestClient

from conftest import PNG, fields_of, lines_of, make_raw
from invoice_extract.api import create_app


@pytest.fixture
def client(make_pipeline):
    raw = make_raw(total=("236.00", 0.5))
    app = create_app(make_pipeline(raw))
    c = TestClient(app)
    c.raw = raw
    return c


def upload(client, data=PNG, name="inv.png"):
    return client.post("/documents", files={"file": (name, data, "image/png")})


def test_ui_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "Invoice review" in r.text


def test_upload_rejects_non_invoice_files(client):
    r = client.post("/documents", files={"file": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 415


def test_upload_queue_review_roundtrip(client):
    created = upload(client)
    assert created.status_code == 201 and created.json()["status"] == "needs_review"
    doc_id = created.json()["id"]

    queue = client.get("/documents", params={"status": "needs_review"}).json()
    assert [d["id"] for d in queue] == [doc_id] and queue[0]["flag_count"] >= 1

    detail = client.get(f"/documents/{doc_id}").json()
    assert any(f["field"] == "total" for f in detail["flags"])
    assert client.get(f"/documents/{doc_id}/file").content == PNG

    bad = client.post(f"/documents/{doc_id}/review", json={
        "reviewer": "priya", "fields": {**fields_of(client.raw), "total": "1.00"},
        "line_items": lines_of(client.raw)})
    assert bad.status_code == 422 and bad.json()["issues"]

    ok = client.post(f"/documents/{doc_id}/review", json={
        "reviewer": "priya", "fields": fields_of(client.raw), "line_items": lines_of(client.raw)})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    assert client.get("/documents", params={"status": "needs_review"}).json() == []

    again = client.post(f"/documents/{doc_id}/reject", json={"reviewer": "priya"})
    assert again.status_code == 409


def test_unknown_document_is_404(client):
    assert client.get("/documents/nope").status_code == 404
