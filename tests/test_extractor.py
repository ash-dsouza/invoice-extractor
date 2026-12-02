import json
from types import SimpleNamespace

import pytest

from conftest import PNG, make_raw
from invoice_extract.extractor import ExtractionError, GeminiExtractor
from invoice_extract.ingest import PageImage


class FakeGemini:
    def __init__(self, *texts):
        self.texts, self.calls = list(texts), 0
        self.models = SimpleNamespace(generate_content=self._gen)

    def _gen(self, **kwargs):
        self.calls += 1
        return SimpleNamespace(text=self.texts.pop(0))


PAGES = [PageImage("image/png", PNG)]


def test_gemini_extractor_parses_valid_json(settings):
    raw = make_raw()
    out = GeminiExtractor(settings, client=FakeGemini(raw.model_dump_json())).extract(PAGES)
    assert out.total.value == "236.00"


def test_gemini_extractor_tolerates_code_fences(settings):
    fenced = "```json\n" + make_raw().model_dump_json() + "\n```"
    assert GeminiExtractor(settings, client=FakeGemini(fenced)).extract(PAGES).invoice_number.value == "INV-1001"


def test_gemini_extractor_retries_once_then_succeeds(settings):
    client = FakeGemini(json.dumps({"nope": 1}), make_raw().model_dump_json())
    GeminiExtractor(settings, client=client).extract(PAGES)
    assert client.calls == 2


def test_gemini_extractor_gives_up_after_two_bad_answers(settings):
    with pytest.raises(ExtractionError):
        GeminiExtractor(settings, client=FakeGemini("not json", "")).extract(PAGES)
