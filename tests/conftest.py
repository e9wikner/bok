"""Test configuration and fixtures."""

import os
import sqlite3
import tempfile
from datetime import date

import pytest

from config import settings
from db.database import db
from repositories.account_repo import AccountRepository
from services.ledger import LedgerService


@pytest.fixture(autouse=True)
def _payslip_pdf_storage(tmp_path, monkeypatch):
    """Payslips store their PDF under the intake directory when generated
    and when booked (migration 050): give every test its own directory, and
    stand in for the renderer where WeasyPrint's system libraries are
    missing (local and CI; the Docker image has them). A test that sets
    `settings.intake_dir` itself overrides this."""
    from services.payslip_underlag import PayslipUnderlagService
    from services.pdf_export import WEASYPRINT_AVAILABLE

    monkeypatch.setattr(settings, "intake_dir", str(tmp_path / "intake"))
    if not WEASYPRINT_AVAILABLE:
        monkeypatch.setattr(
            PayslipUnderlagService,
            "_render",
            staticmethod(lambda payslip_id: f"%PDF-1.4 payslip {payslip_id}".encode()),
        )


@pytest.fixture
def auth_headers():
    """Return bearer auth headers for protected API endpoints."""
    return {"Authorization": f"Bearer {settings.api_key}"}


@pytest.fixture(scope="session")
def _migrated_template(tmp_path_factory):
    """Run every migration once per session into a template file; each
    test copies it instead of replaying 58 migrations (~47 ms per test)."""
    path = str(tmp_path_factory.mktemp("template") / "template.db")
    original_path = db.db_path
    db.db_path = path
    db.disconnect()
    db.init_db()
    db.disconnect()
    db.db_path = original_path
    return path


@pytest.fixture(scope="function")
def test_db(_migrated_template):
    """Create temporary test database."""
    # Create temp db file
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)

    # Copy the migrated schema; the backup API also carries the WAL content.
    src = sqlite3.connect(_migrated_template)
    dst = sqlite3.connect(path)
    src.backup(dst)
    dst.close()
    src.close()

    # Swap the global db to use the temp path
    original_path = db.db_path
    db.db_path = path
    db.disconnect()  # Drop any existing connection so it reconnects to new path

    # Already migrated: this only confirms the schema version and returns.
    db.init_db()

    yield db

    # Cleanup
    db.disconnect()
    db.db_path = original_path
    # A refreshed model list is held in memory (services/llm.set_catalog);
    # the next test starts from the built-in table, as a fresh database does.
    from services.llm import set_catalog

    set_catalog(None)
    # So is a thread turn in progress: one that a test never completed would
    # show the agent as working in every later test.
    from services.thread_stream import get_broker

    get_broker()._inflight.clear()
    # WAL mode leaves -wal/-shm beside the file when a connection on another
    # thread is still open; left behind they filled /tmp (4 MB per test).
    for leftover in (path, f"{path}-wal", f"{path}-shm"):
        if os.path.exists(leftover):
            os.remove(leftover)


@pytest.fixture
def ledger_service(test_db):
    """Create ledger service with test database."""
    service = LedgerService()

    # Load default accounts
    default_accounts = [
        ("1510", "Kundfordringar", "asset"),
        ("3011", "Försäljning tjänster", "revenue"),
        ("2610", "Utgående moms", "vat_out"),
    ]

    for code, name, acc_type in default_accounts:
        AccountRepository.create(code, name, acc_type)

    return service


@pytest.fixture
def fiscal_year(ledger_service):
    """Create a test fiscal year."""
    return ledger_service.periods.create_fiscal_year(
        start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
    )


@pytest.fixture
def test_period(ledger_service, fiscal_year):
    """Create a test period."""
    return ledger_service.periods.create_period(
        fiscal_year_id=fiscal_year.id,
        year=2026,
        month=3,
        start_date=date(2026, 3, 1),
        end_date=date(2026, 3, 31),
    )
