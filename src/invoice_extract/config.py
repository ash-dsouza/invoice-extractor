from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

DEFAULT_MODELS = {"gemini": "gemini-2.5-flash", "anthropic": "claude-sonnet-5-5"}


@dataclass(frozen=True)
class Settings:
    provider: str = "gemini"  # "gemini" or "anthropic"
    model: str = "gemini-2.5-flash"
    data_dir: Path = Path("data")
    confidence_threshold: float = 0.85
    strict_confidence_threshold: float = 0.92  # money + critical fields
    date_order: str = "DMY"  # or "MDY"
    amount_tolerance: Decimal = Decimal("0.02")
    render_dpi: int = 150
    max_pages: int = 10
    max_upload_mb: int = 20

    @classmethod
    def from_env(cls) -> Settings:
        from dotenv import find_dotenv, load_dotenv

        # Pick up .env from the folder you run the command in; real env vars take precedence.
        load_dotenv(find_dotenv(usecwd=True))
        d = cls()
        provider = os.getenv("INVOICE_PROVIDER", d.provider).lower()
        if provider not in DEFAULT_MODELS:
            raise ValueError("INVOICE_PROVIDER must be 'gemini' or 'anthropic'")
        order = os.getenv("DATE_ORDER", d.date_order).upper()
        if order not in {"DMY", "MDY"}:
            raise ValueError("DATE_ORDER must be DMY or MDY")
        return cls(
            provider=provider,
            model=os.getenv("INVOICE_MODEL", DEFAULT_MODELS[provider]),
            data_dir=Path(os.getenv("DATA_DIR", str(d.data_dir))),
            confidence_threshold=float(os.getenv("CONFIDENCE_THRESHOLD", d.confidence_threshold)),
            strict_confidence_threshold=float(
                os.getenv("STRICT_CONFIDENCE_THRESHOLD", d.strict_confidence_threshold)
            ),
            date_order=order,
        )

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "invoices.db"

    @property
    def outbox_path(self) -> Path:
        return self.data_dir / "erp_outbox.jsonl"
