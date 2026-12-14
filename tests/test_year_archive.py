"""Årsarkivet (services/year_archive.py, issue #82): ett låst räkenskapsår i
en zip som går att läsa utan Bok."""

import hashlib
import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from config import settings

SIE = """#FLAGGA 0
#FORMAT PC8
#SIETYP 4
#FNAMN "Arkivbolaget AB"
#ORGNR 556677-8899
#RAR 0 20250101 20251231
#KONTO 1920 Bankkonto
#KONTO 2081 Aktiekapital
#KONTO 2610 "Utgående moms, oreducerad"
#KONTO 2640 "Ingående moms"
#KONTO 3010 Försäljning
#KONTO 6212 Telefon
#IB 0 1920 500000
#IB 0 2081 -500000
#VER A 1 20250131 Faktura
{
#TRANS 3010 {} -100000.00
#TRANS 2610 {} -25000.00
#TRANS 1920 {} 125000.00
}
#VER A 2 20250302 Telia/mars
{
#TRANS 6212 {} 400.00
#TRANS 2640 {} 100.00
#TRANS 1920 {} -500.00
}
#VER A 3 20250402 "Telia april"
{
#TRANS 6212 {} 400.00
#TRANS 2640 {} 100.00
#TRANS 1920 {} -500.00
}
"""


@pytest.fixture
def ar(test_db):
    from services.sie4_import import SIE4Importer

    importer = SIE4Importer("", "")
    assert importer.import_content(SIE), importer.errors
    return importer.fiscal_year_resolution["id"]


@pytest.fixture
def client(test_db):
    """A logged-in human: the archive holds personnummer, so the route is
    `human_only`."""
    from api.main import app
    from services.auth import AuthService

    token = AuthService().create_jwt("stefan")
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
def agent(test_db):
    from api.main import app

    return TestClient(app, headers={"Authorization": f"Bearer {settings.api_key}"})


@pytest.fixture(autouse=True)
def _pdf_as_html(monkeypatch):
    """Where WeasyPrint's system libraries are missing (local and CI), the
    reports are rendered as their HTML, so the content can still be read."""
    from services.pdf_export import WEASYPRINT_AVAILABLE, PDFEngine

    if not WEASYPRINT_AVAILABLE:
        monkeypatch.setattr(
            PDFEngine,
            "render_pdf",
            lambda self, name, ctx: self.render_html(name, ctx).encode(),
        )


def _vouchers(fy):
    from repositories.voucher_repo import VoucherRepository

    vouchers, _ = VoucherRepository.list_all(status="posted", fiscal_year_id=fy)
    return {v.number: v for v in vouchers}


def _underlag(voucher_id, filename, content: bytes, mime="application/pdf"):
    import uuid

    from repositories.intake_repo import IntakeRepository

    root = Path(settings.intake_dir)
    root.mkdir(parents=True, exist_ok=True)
    source_id = str(uuid.uuid4())
    path = root / f"{source_id}{Path(filename).suffix}"
    path.write_bytes(content)
    IntakeRepository.create_source(
        source_id=source_id,
        original_filename=filename,
        mime_type=mime,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        stored_path=str(path),
        uploaded_by="test",
        status="processed",
    )
    IntakeRepository.create_voucher_link(source_id, voucher_id, "test")
    return source_id


def _lock(fy):
    from services.ledger import LedgerService

    LedgerService().lock_fiscal_year(fy, actor="test")


def _open(content: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(content))


class TestArsarkiv:
    def test_ett_olast_ar_arkiveras_inte(self, ar, client):
        from domain.validation import ValidationError
        from services.year_archive import YearArchiveService

        with pytest.raises(ValidationError) as exc:
            YearArchiveService().build(ar)
        assert exc.value.code == "fiscal_year_not_locked"

        r = client.get(f"/api/v1/bokslut/{ar}/arkiv.zip")
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "fiscal_year_not_locked"
        assert "arkiv" not in [
            n["id"] for n in client.get(f"/api/v1/bokslut/{ar}").json()["nedladdningar"]
        ]

    def test_bara_en_inloggad_manniska_far_arkivet(self, ar, agent):
        _lock(ar)
        r = agent.get(f"/api/v1/bokslut/{ar}/arkiv.zip")
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "human_only"

    def test_okant_ar(self, test_db, client):
        assert client.get("/api/v1/bokslut/finns-inte/arkiv.zip").status_code == 404

    def test_arkivet_for_ett_last_ar(self, ar, client):
        v = _vouchers(ar)
        _underlag(v[2].id, "telia-mars.pdf", b"%PDF telia mars")
        delad = _underlag(v[3].id, "avtal.pdf", b"%PDF avtal")
        from repositories.intake_repo import IntakeRepository

        # Ett underlag som stöder två verifikationer finns en gång.
        IntakeRepository.create_voucher_link(delad, v[1].id, "test")
        _lock(ar)

        nedladdningar = client.get(f"/api/v1/bokslut/{ar}").json()["nedladdningar"]
        arkiv = next(n for n in nedladdningar if n["id"] == "arkiv")
        r = client.get(arkiv["url"])
        assert r.status_code == 200, r.text
        assert r.headers["content-type"] == "application/zip"
        assert (
            "Arkivbolaget_AB_20250101-20251231.zip" in r.headers["content-disposition"]
        )

        z = _open(r.content)
        names = set(z.namelist())
        assert {
            "LÄSMIG.txt",
            "bokforing.si",
            "verifikationslista.pdf",
            "huvudbok.pdf",
            "underlag/A-2 2025-03-02 Telia mars.pdf",
            "underlag/A-1 2025-01-31 Faktura.pdf",
        } <= names
        # Underlagen är byte för byte de lagrade.
        assert z.read("underlag/A-2 2025-03-02 Telia mars.pdf") == b"%PDF telia mars"
        assert z.read("underlag/A-1 2025-01-31 Faktura.pdf") == b"%PDF avtal"
        assert not any(n.startswith("underlag/A-3") for n in names)

        assert z.read("bokforing.si").startswith(b"#FLAGGA")

        readme = z.read("LÄSMIG.txt").decode("utf-8")
        assert "Arkivbolaget AB (556677-8899)" in readme
        assert "personnummer" in readme

        # Varje underlag går att hitta från sin verifikation.
        a3 = readme.split("A-3  2025-04-02  Telia april\n", 1)[1].split("\n", 1)[0]
        assert a3.strip() == "underlag:     underlag/A-1 2025-01-31 Faktura.pdf"
        assert "underlag/A-2 2025-03-02 Telia mars.pdf" in readme

        # Checksummorna stämmer för varje fil utom LÄSMIG själv.
        sums = {
            line.split("  ", 1)[1]: line.split("  ", 1)[0]
            for line in readme.split("CHECKSUMMOR (SHA-256)", 1)[1].splitlines()
            if len(line) > 66 and line[64:66] == "  "
        }
        assert set(sums) == names - {"LÄSMIG.txt"}
        for name, digest in sums.items():
            assert hashlib.sha256(z.read(name)).hexdigest() == digest

    def test_verifikationslistan_visar_underlagen(self, ar, monkeypatch):
        from services.pdf_export import PDFEngine
        from services.year_archive import YearArchiveService

        rendered = {}

        def render(self, name, ctx):
            rendered[name] = self.render_html(name, ctx)
            return rendered[name].encode()

        monkeypatch.setattr(PDFEngine, "render_pdf", render)
        v = _vouchers(ar)
        _underlag(v[2].id, "kvitto.jpg", b"jpeg", mime="image/jpeg")
        _lock(ar)
        YearArchiveService().build(ar)

        lista = rendered["verifikationslista.html"]
        assert "underlag/A-2 2025-03-02 Telia mars.jpg" in lista
        assert "Inget underlag" in lista  # A-1 och A-3

        huvudbok = rendered["huvudbok.html"]
        assert "1920 Bankkonto" in huvudbok
        assert "Ingående balans" in huvudbok
        # 500 000 + 125 000 - 500 - 500 kr
        assert "624 000,00" in huvudbok

    def test_ett_underlag_som_saknas_star_i_lasmig(self, ar):
        from services.year_archive import YearArchiveService

        v = _vouchers(ar)
        _underlag(v[2].id, "borta.pdf", b"%PDF")
        for f in Path(settings.intake_dir).glob("*.pdf"):
            f.unlink()
        _lock(ar)

        content, _ = YearArchiveService().build(ar)
        readme = _open(content).read("LÄSMIG.txt").decode("utf-8")
        assert "SAKNAS" in readme
        assert "borta.pdf" in readme.split("SAKNAS", 1)[1]
        assert "A-2  2025-03-02  Telia/mars\n    SAKNAS:       underlag" in readme

    def test_filnamnet_ar_sakert(self):
        from services.year_archive import _clean

        assert _clean("Telia/mars: ../../etc") == "Telia mars .. .. etc"
        assert _clean("Åhléns & Co") == "Åhléns & Co"
        assert len(_clean("x" * 200)) == 60


def test_lonebeskeden_ligger_som_sina_lagrade_pdf_er(ledger_service):
    from datetime import date

    from services.payroll import PayrollService
    from services.payslip_underlag import PayslipUnderlagService
    from services.year_archive import YearArchiveService

    fy = ledger_service.periods.create_fiscal_year(
        start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
    )
    ledger_service.periods.create_period(
        fiscal_year_id=fy.id,
        year=2026,
        month=3,
        start_date=date(2026, 3, 1),
        end_date=date(2026, 3, 31),
    )
    payroll = PayrollService()
    payroll._ensure_payroll_accounts()
    employee = payroll.create_employee("Anna Andersson")
    payroll.set_salary_setting(
        employee.id,
        gross_monthly_salary=5000000,
        preliminary_tax=1500000,
        employer_fee_rate_bp=3142,
        employer_fee_amount=None,
        payment_day=25,
    )
    run = payroll.create_payroll_run(2026, 3, date(2026, 3, 25))
    payslip = payroll.generate_payslips(run.id)[0]
    filename, stored = PayslipUnderlagService().stored_pdf(payslip.id)
    _lock(fy.id)

    z = _open(YearArchiveService().build(fy.id)[0])
    assert z.read(f"lonebesked/{filename}") == stored
    readme = z.read("LÄSMIG.txt").decode("utf-8")
    assert f"  lonebesked/{filename}" in readme


def test_en_kontoutdragsfil_kopplad_som_hel_fil_ar_med(ar, tmp_path, monkeypatch):
    """`voucher_bank_inputs`: a statement file linked to the voucher as a
    whole, without a transaction link, is underlag and goes in the archive."""
    import uuid

    from repositories.bank_input_repo import BankInputRepository
    from services.bank_integration import BankIntegrationService
    from services.year_archive import YearArchiveService

    monkeypatch.setattr(settings, "bank_input_dir", str(tmp_path / "bank"))
    v = _vouchers(ar)
    root = Path(settings.bank_input_dir)
    root.mkdir(parents=True, exist_ok=True)
    content = b"Datum;Belopp;Text\n2025-03-02;-500,00;Telia\n"
    input_id = str(uuid.uuid4())
    path = root / f"{input_id}.csv"
    path.write_bytes(content)
    connection = BankIntegrationService().create_connection("manual", "Testbanken")
    BankInputRepository.create_bank_input(
        bank_input_id=input_id,
        bank_connection_id=connection.id,
        original_filename="mars.csv",
        mime_type="text/csv",
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        stored_path=str(path),
        uploaded_by="test",
        status="processed",
    )
    BankInputRepository.create_voucher_bank_input_link(v[2].id, input_id, "test")
    _lock(ar)

    z = _open(YearArchiveService().build(ar)[0])
    assert z.read("kontoutdrag/mars.csv") == content
    readme = z.read("LÄSMIG.txt").decode("utf-8")
    assert (
        "A-2  2025-03-02  Telia/mars\n    kontoutdrag:  kontoutdrag/mars.csv" in readme
    )
