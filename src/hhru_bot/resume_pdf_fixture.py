"""Synthetic fixture generation (no real names, data, browser or network)."""

from __future__ import annotations

from dataclasses import dataclass

from .resume_pdf import Download, ExpectedProfile, Job, OwnResume, VisibleProfile


def make_pdf(lines: tuple[str, ...]) -> bytes:
    # Valid one-page PDF with an ASCII synthetic text stream and real xref table.
    stream = (
        "BT /F1 12 Tf 50 750 Td 18 TL " + " T* ".join(f"({line}) Tj" for line in lines) + " ET"
    ).encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(pdf)


@dataclass(repr=False)
class FixtureAdapter:
    profile: VisibleProfile
    downloads: tuple[Download, ...]
    allowed: bool = True
    requested: str | None = None

    def guard_clear(self) -> bool:
        return self.allowed

    def visible_profile(self) -> VisibleProfile:
        return self.profile

    def visible_download_pdf(self, resume_id: str) -> tuple[Download, ...]:
        self.requested = resume_id
        return self.downloads


def sample(key: str) -> tuple[ExpectedProfile, FixtureAdapter]:
    owner = f"Synthetic Owner {key}"
    identifier = f"{key}-primary"
    version = "Updated 2026-01-01 12:00 UTC"
    jobs = (
        Job("Synthetic Company One", "Senior Example Role", "2024 - present"),
        Job("Synthetic Company Two", "Example Role", "2022 - 2024"),
    )
    resume = OwnResume(identifier, owner, "Synthetic Engineer", version, jobs)
    other = OwnResume(f"{key}-secondary", owner, "Synthetic Analyst", version, jobs)
    lines = (
        owner,
        resume.title,
        version,
        *(v for job in jobs for v in (job.company, job.title, job.period)),
    )
    data = make_pdf(lines)
    return ExpectedProfile(key, owner), FixtureAdapter(
        VisibleProfile(key, owner, (resume, other)),
        (Download(key, identifier, version, "application/pdf", data),),
    )
