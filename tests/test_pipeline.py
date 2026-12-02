import pytest

from conftest import PNG, fields_of, lines_of, make_raw, outbox_ids
from invoice_extract.pipeline import NotReviewable, ReviewBlocked
from invoice_extract.schema import Status


class Boom:
    def extract(self, pages):
        raise RuntimeError("model unavailable")


def test_clean_invoice_is_auto_approved_and_pushed(make_pipeline, settings):
    doc = make_pipeline().process("a.png", PNG)
    assert doc["status"] == Status.AUTO_APPROVED.value
    assert doc["invoice"]["total"] == "236.00"
    assert outbox_ids(settings) == [doc["id"]]


def test_same_file_twice_is_idempotent(make_pipeline, settings):
    pl = make_pipeline()
    first, second = pl.process("a.png", PNG), pl.process("a.png", PNG)
    assert first["id"] == second["id"]
    assert len(outbox_ids(settings)) == 1


def test_same_invoice_in_a_different_file_is_flagged_as_duplicate(make_pipeline, settings):
    pl = make_pipeline()
    pl.process("a.png", PNG)
    second = pl.process("b.png", PNG + b"-rescan")
    assert second["status"] == Status.NEEDS_REVIEW.value
    assert any(i["code"] == "possible_duplicate" for i in second["issues"])
    assert len(outbox_ids(settings)) == 1  # nothing posted twice


def test_unsupported_file_is_parked_as_failed(make_pipeline):
    doc = make_pipeline().process("notes.txt", b"hello")
    assert doc["status"] == Status.FAILED.value and "Unsupported" in doc["error"]


def test_extractor_outage_fails_the_document_without_losing_it(make_pipeline):
    doc = make_pipeline(extractor=Boom()).process("a.png", PNG)
    assert doc["status"] == Status.FAILED.value and "model unavailable" in doc["error"]


def test_failed_documents_can_be_retried(make_pipeline, settings):
    broken = make_pipeline(extractor=Boom())
    assert broken.process("a.png", PNG)["status"] == "failed"
    fixed = make_pipeline()  # same DB, working extractor
    assert fixed.process("a.png", PNG)["status"] == "auto_approved"


@pytest.fixture
def queued(make_pipeline):
    raw = make_raw(total=("236.00", 0.5))  # low confidence -> review
    pl = make_pipeline(raw)
    doc = pl.process("a.png", PNG)
    assert doc["status"] == "needs_review"
    return pl, doc, raw


def test_human_approval_records_reviewer_and_pushes(queued, settings):
    pl, doc, raw = queued
    out = pl.review(doc["id"], reviewer="priya", fields=fields_of(raw), line_items=lines_of(raw))
    assert out["status"] == "approved" and out["reviewer"] == "priya" and out["forced"] == 0
    assert out["reviewed_raw"] is not None and out["raw"] is not None  # both kept: labelled data
    assert outbox_ids(settings) == [doc["id"]]


def test_human_correction_is_applied(queued):
    pl, doc, raw = queued
    fields = {**fields_of(raw), "vendor_name": "Acme Supplies Private Limited"}
    out = pl.review(doc["id"], reviewer="priya", fields=fields, line_items=lines_of(raw))
    assert out["invoice"]["vendor_name"] == "Acme Supplies Private Limited"


def test_review_with_failing_maths_is_blocked(queued):
    pl, doc, raw = queued
    with pytest.raises(ReviewBlocked) as e:
        pl.review(doc["id"], reviewer="p", fields={**fields_of(raw), "total": "999.00"}, line_items=lines_of(raw))
    assert any(i.code == "total_mismatch" for i in e.value.issues)
    assert pl.store.get(doc["id"])["status"] == "needs_review"


def test_force_requires_a_note_then_is_recorded(queued, settings):
    pl, doc, raw = queued
    bad = {**fields_of(raw), "total": "999.00"}
    with pytest.raises(ValueError):
        pl.review(doc["id"], reviewer="p", fields=bad, line_items=lines_of(raw), force=True)
    out = pl.review(
        doc["id"], reviewer="p", fields=bad, line_items=lines_of(raw), force=True,
        note="Vendor's own invoice is wrong; AP will chase a credit note",
    )
    assert out["status"] == "approved" and out["forced"] == 1


def test_cannot_review_twice(queued):
    pl, doc, raw = queued
    pl.review(doc["id"], reviewer="p", fields=fields_of(raw), line_items=lines_of(raw))
    with pytest.raises(NotReviewable):
        pl.reject(doc["id"], reviewer="p")


def test_reject(queued, settings):
    pl, doc, _ = queued
    out = pl.reject(doc["id"], reviewer="p", note="not an invoice")
    assert out["status"] == "rejected" and outbox_ids(settings) == []
