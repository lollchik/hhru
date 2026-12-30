"""Offline-only contract for downloading an own resume as PDF.

No browser access, network calls, authentication or delivery implementation.
The supported HH GUI flow is documented; actual UI evidence must be verified
separately before a real adapter can be enabled.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

MAX_PDF_BYTES = 10 * 1024 * 1024


class PDFBlocked(Exception):
    """Fixed diagnostic codes only; never include private document content."""


@dataclass(frozen=True, repr=False)
class Job:
    company: str
    title: str
    period: str


@dataclass(frozen=True, repr=False)
class ExpectedProfile:
    account_key: str
    owner: str


@dataclass(frozen=True, repr=False)
class OwnResume:
    resume_id: str
    owner: str
    title: str
    version_label: str
    jobs: tuple[Job, ...]


@dataclass(frozen=True, repr=False)
class VisibleProfile:
    account_key: str
    owner: str
    resumes: tuple[OwnResume, ...]


@dataclass(frozen=True, repr=False)
class Download:
    account_key: str
    resume_id: str
    version_label: str
    mime: str
    data: bytes


class FixtureBoundary(Protocol):
    """Only for synthetic tests. A real Chromium adapter is deliberately absent."""

    def guard_clear(self) -> bool: ...
    def visible_profile(self) -> VisibleProfile: ...
    def visible_download_pdf(self, resume_id: str) -> tuple[Download, ...]: ...


def _norm(value: str) -> str:
    return " ".join(value.split()).casefold()


def _has_ordered_lines(text: str, expected: tuple[str, ...]) -> bool:
    lines = [_norm(line) for line in text.splitlines() if line.strip()]
    start = 0
    for value in expected:
        value = _norm(value)
        if not value:
            return False
        # Reject any missing or ambiguous match in the remaining region.
        matches = [i for i in range(start, len(lines)) if lines[i] == value]
        if len(matches) != 1:
            return False
        start = matches[0] + 1
    return True


def _pdf_text(download: Download) -> str:
    data = download.data
    if download.mime.split(";")[0].strip().lower() != "application/pdf":
        raise PDFBlocked("pdf_mime")
    if len(data) > MAX_PDF_BYTES or not data.startswith(b"%PDF-"):
        raise PDFBlocked("pdf_magic_or_size")
    if not data.rstrip().endswith(b"%%EOF"):
        raise PDFBlocked("pdf_truncated")
    try:
        # Never pass a source path or print pdftotext's diagnostic output.
        result = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=True,
        )
        return result.stdout.decode("utf-8", errors="strict")
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise PDFBlocked("pdf_parse_unavailable") from None


def _validate(profile: ExpectedProfile, visible: VisibleProfile, resume_id: str) -> OwnResume:
    if (
        not profile.account_key
        or not profile.owner
        or visible.account_key != profile.account_key
        or _norm(visible.owner) != _norm(profile.owner)
    ):
        raise PDFBlocked("account_mismatch")
    if not resume_id:
        raise PDFBlocked("resume_selection_required")
    found = [r for r in visible.resumes if r.resume_id == resume_id]
    if len(found) != 1:
        raise PDFBlocked("resume_selection_ambiguous_or_missing")
    resume = found[0]
    if _norm(resume.owner) != _norm(profile.owner):
        raise PDFBlocked("resume_owner_mismatch")
    if not resume.title.strip() or not resume.version_label.strip():
        raise PDFBlocked("resume_version_unverified")
    if len(resume.jobs) < 2 or resume.jobs[0] == resume.jobs[1]:
        raise PDFBlocked("two_jobs_unverified")
    if any(not _norm(v) for j in resume.jobs[:2] for v in (j.company, j.title, j.period)):
        raise PDFBlocked("two_jobs_unverified")
    return resume


def _private_file(directory: Path, name: str, contents: bytes) -> None:
    fd = os.open(directory / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(contents)
        stream.flush()
        os.fsync(stream.fileno())


def _private_bundle(root: Path, pdf: bytes, receipt: dict) -> Path:
    if os.name != "posix":
        raise PDFBlocked("platform_unsupported")
    # Caller must own the pre-existing, non-symlink private root and its parent.
    # No downloads in the checkout, no guessing of filenames from private data.
    try:
        info = root.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700
            or root.resolve() != root.absolute()
        ):
            raise PDFBlocked("unsafe_output")
        staged = Path(tempfile.mkdtemp(prefix=".resume-", dir=root))
    except OSError:
        raise PDFBlocked("unsafe_output") from None
    target = root / uuid.uuid4().hex
    try:
        _private_file(staged, "resume.pdf", pdf)
        _private_file(
            staged,
            "receipt.json",
            json.dumps(receipt, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        )
        fd = os.open(staged, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        # One atomic rename publishes both PDF and receipt, not either alone.
        staged.rename(target)
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return target
    except OSError:
        shutil.rmtree(staged, ignore_errors=True)
        raise PDFBlocked("private_bundle_failed") from None


def verify_fixture(
    adapter: FixtureBoundary,
    profile: ExpectedProfile,
    resume_id: str,
    root: Path,
    *,
    observed_at: datetime,
) -> Path:
    """Synthetic dry run only; never authorize real HH reads or Telegram sending."""
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise PDFBlocked("timestamp_unverified")
    if adapter.guard_clear() is not True:
        raise PDFBlocked("guard_active_or_unknown")
    visible = adapter.visible_profile()
    resume = _validate(profile, visible, resume_id)
    if adapter.guard_clear() is not True:
        raise PDFBlocked("guard_active_or_unknown")
    downloads = adapter.visible_download_pdf(resume_id)
    if len(downloads) != 1:
        raise PDFBlocked("download_missing_or_ambiguous")
    download = downloads[0]
    if (
        download.account_key != profile.account_key
        or download.resume_id != resume_id
        or download.version_label != resume.version_label
    ):
        raise PDFBlocked("download_identity_or_version_mismatch")
    if adapter.guard_clear() is not True:
        raise PDFBlocked("guard_active_or_unknown")
    # Verify same selected resume still visible; no stale account/version result.
    if _validate(profile, adapter.visible_profile(), resume_id) != resume:
        raise PDFBlocked("visible_resume_changed")
    text = _pdf_text(download)
    expected = (
        resume.owner,
        resume.title,
        resume.version_label,
        *(v for job in resume.jobs[:2] for v in (job.company, job.title, job.period)),
    )
    if not _has_ordered_lines(text, expected):
        raise PDFBlocked("pdf_fields_unverified")
    if adapter.guard_clear() is not True:
        raise PDFBlocked("guard_active_or_unknown")
    return _private_bundle(
        root,
        download.data,
        {
            "schema": "resume-pdf-fixture/v1",
            "source": "synthetic_fixture",
            "observed_at": observed_at.isoformat(),
            "account_key": profile.account_key,
            "resume_id": resume.resume_id,
            "owner": resume.owner,
            "title": resume.title,
            "version_label": resume.version_label,
            "jobs": [
                dict(company=j.company, title=j.title, period=j.period) for j in resume.jobs[:2]
            ],
            "sha256": hashlib.sha256(download.data).hexdigest(),
            "delivery": "disabled",
        },
    )


class UnsupportedLiveAdapter:
    """Explicit refusal until ordinary browser controls and identity are proven."""

    def guard_clear(self) -> bool:
        return False

    def visible_profile(self) -> VisibleProfile:
        raise PDFBlocked("live_adapter_unsupported")

    def visible_download_pdf(self, resume_id: str) -> tuple[Download, ...]:
        raise PDFBlocked("live_adapter_unsupported")
