"""Offline-only checks for PDF identity, document consistency and privacy."""

import hashlib
import json
import os
import shutil
import stat
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from hhru_bot.resume_pdf import (
    PDFBlocked,
    UnsupportedLiveAdapter,
    verify_fixture,
)
from hhru_bot.resume_pdf_fixture import make_pdf, sample

pytestmark = pytest.mark.skipif(
    os.name != "posix" or shutil.which("pdftotext") is None,
    reason="Orange Pi contract requires POSIX private mode and Poppler",
)


@pytest.fixture
def setup(tmp_path):
    tmp_path.chmod(0o700)
    profile, adapter = sample("alpha")
    return profile, adapter, tmp_path


def verify(setup, resume_id="alpha-primary"):
    profile, adapter, root = setup
    return verify_fixture(adapter, profile, resume_id, root, observed_at=datetime.now(UTC))


def check_blocked(setup, reason, resume_id="alpha-primary"):
    with pytest.raises(PDFBlocked, match=f"^{reason}$"):
        verify(setup, resume_id)
    assert not list(setup[2].iterdir())


def test_valid_pdf_private_bundle(setup):
    bundle = verify(setup)
    assert stat.S_IMODE(bundle.stat().st_mode) == 0o700
    for name in ("resume.pdf", "receipt.json"):
        assert stat.S_IMODE((bundle / name).stat().st_mode) == 0o600
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["source"] == "synthetic_fixture"
    assert receipt["delivery"] == "disabled"
    assert receipt["resume_id"] == "alpha-primary"
    assert len(receipt["jobs"]) == 2
    assert receipt["sha256"] == hashlib.sha256((bundle / "resume.pdf").read_bytes()).hexdigest()
    assert len(list(setup[2].iterdir())) == 1
    assert setup[1].requested == "alpha-primary"


def test_guard_unknown_stops_before_read(setup):
    setup[1].allowed = None
    check_blocked(setup, "guard_active_or_unknown")
    assert setup[1].requested is None


def test_wrong_profile_key(setup):
    setup[1].profile = replace(setup[1].profile, account_key="beta")
    check_blocked(setup, "account_mismatch")
    assert setup[1].requested is None


def test_wrong_visible_owner(setup):
    setup[1].profile = replace(setup[1].profile, owner="Other owner")
    check_blocked(setup, "account_mismatch")


def test_no_guessed_selection_with_multiple_resumes(setup):
    check_blocked(setup, "resume_selection_required", "")
    assert setup[1].requested is None


def test_ambiguous_resume(setup):
    profile = setup[1].profile
    setup[1].profile = replace(profile, resumes=profile.resumes + (profile.resumes[0],))
    check_blocked(setup, "resume_selection_ambiguous_or_missing")
    assert setup[1].requested is None


def test_wrong_resume_owner(setup):
    profile = setup[1].profile
    setup[1].profile = replace(profile, resumes=(replace(profile.resumes[0], owner="Other"),))
    check_blocked(setup, "resume_owner_mismatch")


def test_missing_download(setup):
    setup[1].downloads = ()
    check_blocked(setup, "download_missing_or_ambiguous")


def test_ambiguous_download(setup):
    setup[1].downloads *= 2
    check_blocked(setup, "download_missing_or_ambiguous")


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"account_key": "beta"}, "download_identity_or_version_mismatch"),
        ({"resume_id": "alpha-secondary"}, "download_identity_or_version_mismatch"),
        ({"version_label": "Another version"}, "download_identity_or_version_mismatch"),
        ({"mime": "text/html"}, "pdf_mime"),
        ({"data": b"<html>not a PDF</html>"}, "pdf_magic_or_size"),
        ({"data": b"%PDF-1.4"}, "pdf_truncated"),
        ({"data": b"%PDF-1.4\n%%EOF"}, "pdf_parse_unavailable"),
        ({"data": make_pdf(("Wrong owner", "Synthetic Engineer"))}, "pdf_fields_unverified"),
    ],
)
def test_invalid_download(setup, changes, reason):
    setup[1].downloads = (replace(setup[1].downloads[0], **changes),)
    check_blocked(setup, reason)


def test_no_cross_profile_even_same_owner(setup):
    profile, adapter, _root = setup
    adapter.profile = replace(adapter.profile, account_key="gamma", owner=profile.owner)
    check_blocked(setup, "account_mismatch")


def test_missing_job(setup):
    profile = setup[1].profile
    setup[1].profile = replace(
        profile, resumes=(replace(profile.resumes[0], jobs=profile.resumes[0].jobs[:1]),)
    )
    check_blocked(setup, "two_jobs_unverified")


def test_output_must_be_private(setup):
    setup[2].chmod(0o755)
    try:
        check_blocked(setup, "unsafe_output")
    finally:
        setup[2].chmod(0o700)


def test_symlink_output_rejected(setup, tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir(mode=0o700)
    link = tmp_path / "link"
    link.symlink_to(sub, target_is_directory=True)
    with pytest.raises(PDFBlocked, match="unsafe_output"):
        verify((setup[0], setup[1], link))
    assert not list(sub.iterdir())


def test_unsupported_live_never_reads(setup):
    profile, _, root = setup
    check_blocked((profile, UnsupportedLiveAdapter(), root), "guard_active_or_unknown")


def test_cli_no_real_profile_or_live(monkeypatch, capsys, tmp_path):
    from hhru_bot.cli import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("HHRU_ACCOUNT", raising=False)
    for args in (
        ["resume-pdf"],
        ["resume-pdf", "--dry-run"],
        ["resume-pdf", "--dry-run", "--sample-profile", "alpha", "--resume-id", "missing"],
        ["--account", "private-unknown", "resume-pdf", "--dry-run"],
    ):
        with pytest.raises(SystemExit) as exc:
            main(args)
        assert exc.value.code == 1
    assert "[FAIL]" in capsys.readouterr().out
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("profile", ["alpha", "beta", "gamma"])
def test_cli_dry_run_three_profiles(monkeypatch, capsys, tmp_path, profile):
    from hhru_bot.cli import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("HHRU_ACCOUNT", raising=False)
    main(
        [
            "resume-pdf",
            "--dry-run",
            "--sample-profile",
            profile,
            "--resume-id",
            f"{profile}-primary",
        ]
    )
    out = capsys.readouterr().out
    assert "[OK] synthetic_fixture_verified" in out
    assert "live_adapter_unsupported" in out
    assert "delivery_disabled" in out
    assert "Synthetic Owner" not in out
    assert not list(tmp_path.iterdir())


def test_guard_changes_after_download(setup, monkeypatch):
    adapter = setup[1]
    guard_values = iter((True, True, False))
    monkeypatch.setattr(adapter, "guard_clear", lambda: next(guard_values))
    check_blocked(setup, "guard_active_or_unknown")


def test_visible_version_changes(setup, monkeypatch):
    adapter = setup[1]
    before = adapter.profile
    after = replace(before, resumes=(replace(before.resumes[0], version_label="New version"),))
    visible_values = iter((before, after))
    monkeypatch.setattr(adapter, "visible_profile", lambda: next(visible_values))
    check_blocked(setup, "visible_resume_changed")


def test_changed_pdf_second_job(setup):
    resume = setup[1].profile.resumes[0]
    lines = (
        resume.owner,
        resume.title,
        resume.version_label,
        resume.jobs[0].company,
        resume.jobs[0].title,
        resume.jobs[0].period,
        "Unexpected Company",
        resume.jobs[1].title,
        resume.jobs[1].period,
    )
    setup[1].downloads = (replace(setup[1].downloads[0], data=make_pdf(lines)),)
    check_blocked(setup, "pdf_fields_unverified")


def test_duplicate_pdf_owner(setup):
    resume = setup[1].profile.resumes[0]
    lines = (
        resume.owner,
        resume.owner,
        resume.title,
        resume.version_label,
        *(v for job in resume.jobs for v in (job.company, job.title, job.period)),
    )
    setup[1].downloads = (replace(setup[1].downloads[0], data=make_pdf(lines)),)
    check_blocked(setup, "pdf_fields_unverified")


def test_bundle_write_failure_cleans_staging(setup, monkeypatch):
    from hhru_bot import resume_pdf

    real = resume_pdf._private_file

    def fail_on_receipt(directory, name, contents):
        if name == "receipt.json":
            raise OSError("private diagnostics should not leak")
        return real(directory, name, contents)

    monkeypatch.setattr(resume_pdf, "_private_file", fail_on_receipt)
    check_blocked(setup, "private_bundle_failed")


def test_diagnostics_do_not_repr_sensitive_fields(setup):
    assert setup[0].owner not in repr(setup[0])
    assert setup[0].owner not in repr(setup[1].profile)
    assert "Synthetic Company One" not in repr(setup[1].profile.resumes[0].jobs[0])
