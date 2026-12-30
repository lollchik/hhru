"""Own resume PDF: offline synthetic contract only; real adapter disabled."""

from __future__ import annotations

import argparse
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..resume_pdf import PDFBlocked, verify_fixture
from ..resume_pdf_fixture import sample


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "resume-pdf",
        help="Проверить офлайн-контракт PDF резюме; живое скачивание отключено",
        description="Только синтетические данные; без HH, аккаунтов и отправки Telegram.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Синтетическая проверка")
    parser.add_argument(
        "--sample-profile",
        choices=("alpha", "beta", "gamma"),
        help="Имя синтетического профиля",
    )
    parser.add_argument("--resume-id", help="Точный ID синтетического резюме")
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> bool:
    if not args.dry_run:
        print("[FAIL] live_adapter_unsupported")
        return True
    if args.account or args.config or args.history:
        print("[FAIL] real_account_not_supported")
        return True
    if not args.sample_profile or not args.resume_id:
        print("[FAIL] explicit_fixture_selection_required")
        return True
    if os.name != "posix":
        print("[FAIL] platform_unsupported")
        return True
    profile, adapter = sample(args.sample_profile)
    try:
        with tempfile.TemporaryDirectory(prefix="hhru-pdf-fixture-") as temp:
            bundle = verify_fixture(
                adapter, profile, args.resume_id, Path(temp), observed_at=datetime.now(UTC)
            )
            if not (bundle / "resume.pdf").is_file() or not (bundle / "receipt.json").is_file():
                raise PDFBlocked("fixture_incomplete")
    except (PDFBlocked, OSError):
        print("[FAIL] fixture_unverified")
        return True
    print("[OK] synthetic_fixture_verified; live_adapter_unsupported; delivery_disabled")
    return False
