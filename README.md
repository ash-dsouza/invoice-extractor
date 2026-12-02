# invoice-extract

Invoice PDF or scan in, validated JSON out. Anything the system isn't sure about goes to a human review queue instead of into the ERP.

Built for the problem: *"our ops team retypes every invoice into the ERP by hand."*

```mermaid
flowchart LR
    A[PDF / scan / photo] --> B[Ingest<br/>magic-byte sniff, PDF to PNG]
    B --> C[Vision LLM<br/>Gemini or Claude, fixed JSON schema]
    C --> D[Normalise + validate<br/>totals, line maths, dates, currency, duplicates]
    D --> E{Route}
    E -->|clean and confident| F[(ERP outbox)]
    E -->|any issue or low-confidence field| G[Review queue UI]
    G -->|human approves / corrects| F
    G -->|reject| H[Rejected]
```

<!-- Add a screenshot of the review screen here: ![Review UI](docs/review.png) -->

## Design decisions

**Transcribe, don't compute.** The model copies values exactly as printed (`"1.234,50 €"`, `"USD $-12.50"`, `"03/04/24"`) with a per-field confidence. Deterministic code (`parsing.py`) turns text into `Decimal` and `date`. LLMs are unreliable at arithmetic and at silently "fixing" typos; this keeps both out of the model's hands.

**Two schemas.** `RawInvoice` (strings + confidence) is what the model must return, so its output always validates. `Invoice` (typed) is what the ERP gets. An unparseable date is a reviewable issue, not a 500.

**Validation is the safety net, confidence is a hint.** Self-reported model confidence isn't calibrated; a model can be confident and wrong. The checks that catch wrong digits are arithmetic: line `qty × price = amount`, lines sum to subtotal, `subtotal − discount + shipping + tax = total`, due date not before invoice date, no future dates, duplicate vendor + invoice number. Money and critical fields use a stricter confidence threshold (0.92) than the rest (0.85).

**Fail toward humans.** Any issue, including warnings such as an ambiguous `03/04/2024` or a bare `$`, routes to review. A needless review costs a minute; a wrong auto-approved payment costs real money. If an invoice has no subtotal or line items, the total can't be cross-checked, so it is reviewed too.

**Provider-agnostic.** The pipeline depends on an `Extractor` interface. `GeminiExtractor` (JSON mode, free tier available) and `ClaudeExtractor` (forced tool use) both validate the model's answer against the same Pydantic schema and retry once. Switch with `INVOICE_PROVIDER`.

**Human corrections are kept.** `raw` (model output) and `reviewed_raw` (what the human submitted) are both stored, giving a labelled dataset for free: diff them to see which fields the model gets wrong and tune thresholds or prompts.

**Safe by construction.** File type is detected from magic bytes, never the filename. The prompt tells the model the document is data, not instructions. Uploads are deduplicated by SHA-256. The ERP push is idempotent per document id. A model or network failure parks the file as `failed` (retryable) instead of losing it.

## Quick start

Requires **Python 3.11+** and a Gemini API key (free tier: [aistudio.google.com](https://aistudio.google.com)) or an Anthropic key.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
cp .env.example .env               # Windows: copy .env.example .env, then edit .env
invoice-extract serve              # review UI at http://127.0.0.1:8000
pytest
```

Windows tip: if PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` first.

Configuration lives in `.env` (see `.env.example`):

| Variable | Default | |
|---|---|---|
| `INVOICE_PROVIDER` | `gemini` | `gemini` or `anthropic` |
| `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` | | key for the chosen provider |
| `INVOICE_MODEL` | `gemini-3.5-flash-lite` / `claude-sonnet-5-5` | model names change often; override here |
| `CONFIDENCE_THRESHOLD` | `0.85` | normal fields |
| `STRICT_CONFIDENCE_THRESHOLD` | `0.92` | money and critical fields |
| `DATE_ORDER` | `DMY` | use `MDY` for US-style `03/04/2024` |
| `DATA_DIR` | `data` | database, uploads, ERP outbox |

Command line: `invoice-extract process a.pdf b.png` (files are processed one after another).
Docker: `docker build -t invoice-extract . && docker run -p 8000:8000 --env-file .env -v "$PWD/data:/app/data" invoice-extract`

## Using the review UI

Upload one invoice at a time. The left panel lists stored invoices filtered by status (it opens on **Needs review**; switch to **Approved** to see auto-approved ones). Selecting an invoice shows the original beside its extracted fields. Flagged fields are highlighted with the reason. Correct anything, then **Approve and send to ERP**, or **Reject invoice**. If the corrected data still fails validation, approval is blocked unless you tick the override box and give a note, which is recorded. **Delete invoice** removes the record and file (it does not recall anything already sent to the ERP).

## Development

```bash
pytest          # no network or API key needed: the model is stubbed
ruff check .
```

CI (`.github/workflows/ci.yml`) runs both on Python 3.11 and 3.12.

## Troubleshooting

| Symptom | Cause |
|---|---|
| An uploaded invoice isn't in the list | The list is filtered by status. Clean invoices go straight to **Approved**; failed ones go to **Could not read**. Switch the dropdown. |
| Re-uploading a file returns the old result | Files are deduplicated by content hash and results are stored. Delete the invoice (or the `data` folder) to re-process it. |
| Same vendor and invoice number, different file | Accepted, but sent to review as a possible duplicate. |
| `Could not read this file: 404 ... model ... no longer available` | Model names change. Set `INVOICE_MODEL` in `.env` to a current model. |
| `Could not read this file` with a 429 / quota message | Free-tier rate limit; wait and re-upload. |
| `requires a different Python` on install | Python 3.11+ is required; recreate the virtualenv with it. |

## What it accepts

PDF, PNG, JPEG and WebP, detected from file contents. Limits: 20 MB per upload, 5 MB per image file, 10 pages per PDF (all pages are read; they are treated as **one** invoice). Word, TIFF and HEIC are not supported; convert to PDF first.

## API

| Method | Path | |
|---|---|---|
| POST | `/documents` | upload one file; runs the pipeline synchronously |
| GET | `/documents?status=needs_review` | list (comma-separate statuses) |
| GET | `/documents/{id}` | raw extraction, normalised invoice, issues, flags |
| GET | `/documents/{id}/file` | original upload |
| POST | `/documents/{id}/review` | human-corrected fields; re-validated; approve |
| POST | `/documents/{id}/reject` | reject |
| DELETE | `/documents/{id}` | delete record and file |

Statuses: `auto_approved`, `needs_review`, `approved` (by a human), `rejected`, `failed`.

## Measuring it

Label a folder of invoices (`acme-001.pdf` + `acme-001.json` with the true values) and run:

```bash
invoice-extract eval ./labelled
```

It reports per-field accuracy and the **auto-approved error rate**: of invoices that skipped review, how many had a wrong field. Raise the thresholds until that is ~0, then watch the review rate to see how much automation you keep. Use it to compare models too.

## Layout

```
src/invoice_extract/
  schema.py      Pydantic contracts (RawInvoice -> Invoice), Issue, Flag, Status
  ingest.py      file sniffing, PDF -> page images (PyMuPDF)
  extractor.py   Gemini / Claude extractors + factory; schema re-validation and retry
  parsing.py     money/date parsing (stdlib only; 1.234,50, 1,23,456.00, USD $-12.50, ambiguity)
  validation.py  arithmetic, date, currency, required-field rules
  routing.py     confidence thresholds + issues -> auto-approve or review
  pipeline.py    orchestration, duplicate detection, review / reject / delete
  store.py       SQLite
  erp.py         ErpSink protocol + idempotent JSONL outbox (swap for a real adapter)
  api.py         FastAPI app, serves the review UI
  static/review.html   single-file review UI
  evaluate.py    labelled-set scoring
tests/           parsing, validation, routing, pipeline, extractor, API (no network)
```

## Known limits and next steps

- **One invoice per file, one file per upload.** A PDF containing several invoices is read as one. Next: multi-file upload, a folder watcher, and a page-splitting step.
- **Synchronous processing.** Fine for tens of invoices; move extraction to a worker queue for volume. The free Gemini tier is rate-limited.
- **No auth.** Put it behind SSO or a reverse proxy; the reviewer name is self-reported.
- **Billing periods** such as `(06/23/2018 - 07/23/2018)` are not due dates and are not extracted; add `period_start` / `period_end` if needed.
- **Vendor-specific rules** (known vendors, PO matching against ERP data, GST/VAT ID checks) are the natural next layer.
- **ERP adapter** is a stub; implement `ErpSink.push` for your system and use `doc_id` as the idempotency key.
- **Data handling:** free-tier model APIs may use submitted content to improve products. Use synthetic or redacted invoices for demos, and a paid tier with suitable data terms for real client data.

## Screenshots
1) Units and total amount not adding up
<img width="1917" height="848" alt="Screenshot 2026-12-02 151754" src="https://github.com/user-attachments/assets/442b16e1-5711-4797-be93-e3e9d261c235" />

2) Currency is not specified
<img width="1917" height="876" alt="Screenshot 2026-12-02 152020" src="https://github.com/user-attachments/assets/96d30c96-22f2-4ce4-b752-ca69c7ce4f07" />

3) Approved (All provided details are correct)
<img width="1891" height="847" alt="Screenshot 2026-12-02 152806" src="https://github.com/user-attachments/assets/1d731a36-cb8d-48b5-b5c1-e43dfe3bb800" />

