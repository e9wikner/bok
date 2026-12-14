"""Årsarkivet: ett räkenskapsår i en zip som går att läsa utan Bok (issue #82).

Räkenskapsinformationen ska bevaras till och med det sjunde året efter
utgången av det kalenderår då räkenskapsåret avslutades (BFL 7 kap.). I Bok
ligger den i databasen och i filkatalogen för underlag; försvinner Bok måste
någon ändå kunna öppna böckerna. Arkivet samlar ett låst räkenskapsår:

- `bokforing.si` -- SIE4, samma fil som Bokslut laddar ner
- `verifikationslista.pdf` och `huvudbok.pdf`
- `underlag/` -- varje verifikations underlag, namngivet efter den första
  verifikationen det stöder: `A-118 2026-03-02 Telia.pdf`
- `kontoutdrag/` -- kontoutdragsfilerna vars transaktioner är underlag
- `fakturor/` och `lonebesked/` -- de lagrade PDF:erna, byte för byte
- `bokslut/` -- årsredovisningen, fastställelseintyget och deklarationsfilerna
- `LÄSMIG.txt` -- innehållet, varje verifikations underlag och checksummor

Bara ett låst år arkiveras: ett öppet år kan få fler verifikationer, och då
vore arkivet inte året. Inget här skriver; arkivet byggs på nytt vid varje
nedladdning ur samma oföränderliga rader och filer.

Underlag och lagrade PDF:er läggs in som de är, aldrig omrenderade. Det som
inte går att lägga in (en fil som saknas på disk, en årsredovisning som
saknar uppgifter) står under "Saknas" i LÄSMIG.txt, så att en läsare ser
att det saknas och varför, i stället för att arkivet inte går att ladda ner.
"""

from __future__ import annotations

import hashlib
import io
import logging
import mimetypes
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import PurePosixPath
from typing import Dict, List, Optional, Tuple

from domain.models import Voucher
from domain.validation import ValidationError

logger = logging.getLogger(__name__)

README = "LÄSMIG.txt"

# The Bokslut downloads that go in bokslut/, in this order.
BOKSLUT_FILES = (
    ("arsredovisning.pdf", "Årsredovisning"),
    ("faststallelseintyg.pdf", "Fastställelseintyg"),
    ("INFO.SRU", "Inkomstdeklaration 2, INFO.SRU"),
    ("BLANKETTER.SRU", "Inkomstdeklaration 2, BLANKETTER.SRU"),
    ("moms.eskd", "Momsdeklaration, filöverföring"),
    ("momsdeklaration.pdf", "Momsdeklaration"),
)

_UNSAFE = re.compile(r"[^\w .,&()+-]+", re.UNICODE)


def voucher_number(voucher: Voucher) -> str:
    """`A-118`: how the archive names a voucher."""
    return f"{voucher.series.value}-{voucher.number}"


def _clean(text: str, limit: int = 60) -> str:
    """*text* as part of a file name: no path separators or other characters
    an archive tool or file system would trip on, at most *limit* long."""
    cleaned = re.sub(r"\s+", " ", _UNSAFE.sub(" ", text or "")).strip(" .")
    return cleaned[:limit].rstrip(" .")


def _extension(filename: str, mime_type: Optional[str]) -> str:
    suffix = PurePosixPath(filename or "").suffix.lower()
    if suffix and re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
        return suffix
    return (mimetypes.guess_extension(mime_type or "") or "") if mime_type else ""


@dataclass
class _VoucherIndex:
    """What the README and the voucher list say a voucher rests on."""

    underlag: List[str] = field(default_factory=list)
    statement: List[str] = field(default_factory=list)
    #: Linked underlag whose file could not be read (listed under Saknas).
    lost: List[str] = field(default_factory=list)
    note: Optional[str] = None


@dataclass
class _Archive:
    files: Dict[str, bytes] = field(default_factory=dict)
    missing: List[Tuple[str, str]] = field(default_factory=list)

    def unique(self, path: str) -> str:
        """*path*, or `name (2).ext` if *path* is taken."""
        if path not in self.files:
            return path
        p = PurePosixPath(path)
        n = 2
        while True:
            candidate = str(p.with_name(f"{p.stem} ({n}){p.suffix}"))
            if candidate not in self.files:
                return candidate
            n += 1

    def add(self, path: str, content: bytes) -> str:
        path = self.unique(path)
        self.files[path] = content
        return path


class YearArchiveService:
    def build(self, fiscal_year_id: str) -> Tuple[bytes, str]:
        """The archive of *fiscal_year_id* as zip bytes, and its file name.

        `ValueError` for an unknown year; `ValidationError`
        `fiscal_year_not_locked` for a year that is not locked."""
        from repositories.period_repo import PeriodRepository
        from services.bokslut import _filnamn
        from services.pdf_export import CompanyInfo

        fy = PeriodRepository.get_fiscal_year(fiscal_year_id)
        if fy is None:
            raise ValueError(f"Fiscal year {fiscal_year_id} not found")
        if not fy.locked:
            raise ValidationError(
                "fiscal_year_not_locked",
                "Räkenskapsåret måste vara låst innan det arkiveras",
                f"fiscal_year_id={fiscal_year_id}",
            )

        company = CompanyInfo.load()
        archive = _Archive()
        vouchers = self._vouchers(fiscal_year_id)
        index = self._underlag(vouchers, archive)

        self._sie4(fiscal_year_id, archive)
        self._reports(fy, company, vouchers, index, archive)
        self._invoices(fy, archive)
        self._payslips(fy, archive)
        self._bokslut(fiscal_year_id, archive)

        readme = self._readme(fy, company, vouchers, index, archive)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(README, readme.encode("utf-8"))
            for path in sorted(archive.files):
                z.writestr(path, archive.files[path])
        name = company.name or "bolag"
        stem = f"Arkiv_{_filnamn(name)}_{fy.start_date:%Y%m%d}-{fy.end_date:%Y%m%d}"
        return buf.getvalue(), f"{stem}.zip"

    # ── Verifikationerna och deras underlag ───────────────────────────────

    @staticmethod
    def _vouchers(fiscal_year_id: str) -> List[Voucher]:
        from repositories.voucher_repo import VoucherRepository

        # A posted `IB`-series voucher predates migration 033: opening
        # state, not a movement (services/opening_balance.py).
        vouchers, _ = VoucherRepository.list_all(
            status="posted", fiscal_year_id=fiscal_year_id, exclude_series=["IB"]
        )
        return sorted(vouchers, key=lambda v: (v.series.value, v.number or 0))

    def _underlag(
        self, vouchers: List[Voucher], archive: _Archive
    ) -> Dict[str, _VoucherIndex]:
        """Put every voucher's underlag in the archive and return, per
        voucher id, the paths it rests on.

        A source shared by several vouchers is stored once, named after the
        first, and listed under each. A voucher that refers to a receipt
        through another voucher's link (A-121 via A-118) lists that receipt
        too. A statement transaction's file goes in kontoutdrag/."""
        from repositories.bank_input_repo import BankInputRepository
        from repositories.intake_link_repo import VoucherSourceReferenceRepository
        from repositories.intake_repo import IntakeRepository
        from repositories.underlag_waiver_repo import UnderlagWaiverRepository
        from repositories.voucher_repo import VoucherRepository

        by_source: Dict[str, Tuple[Optional[str], str]] = {}
        by_input: Dict[str, Optional[str]] = {}
        index: Dict[str, _VoucherIndex] = {}

        def add(entry: _VoucherIndex, source_id: str, voucher: Voucher) -> None:
            if source_id not in by_source:
                by_source[source_id] = self._add_source(source_id, voucher, archive)
            path, label = by_source[source_id]
            if path is None:
                entry.lost.append(label)
            elif path not in entry.underlag:
                entry.underlag.append(path)

        for voucher in vouchers:
            entry = index.setdefault(voucher.id, _VoucherIndex())
            for link in IntakeRepository.list_links_for_voucher(voucher.id):
                add(entry, link.intake_source_id, voucher)

            reference = VoucherSourceReferenceRepository.get_for_voucher(voucher.id)
            if reference is not None:
                via = VoucherRepository.get(reference.via_voucher_id)
                add(entry, reference.intake_source_id, via or voucher)

            for tx in BankInputRepository.list_statement_links_for_voucher(voucher.id):
                line = (
                    f"{str(tx['transaction_date'])[:10]} konto {tx['account_code']}"
                    f" {_kr(tx['amount'])} kr {tx['description'] or ''}".rstrip()
                )
                input_id = tx["bank_input_id"]
                if input_id:
                    if input_id not in by_input:
                        by_input[input_id] = self._add_statement(input_id, archive)
                    if by_input[input_id]:
                        line += f" ({by_input[input_id]})"
                entry.statement.append(line)

            # A statement file linked to the voucher as a whole
            # (`voucher_bank_inputs`), not through one of its transactions,
            # is underlag too: the file, without a transaction line.
            for input_link in BankInputRepository.list_inputs_for_voucher(voucher.id):
                input_id = input_link.bank_input_id
                if input_id not in by_input:
                    by_input[input_id] = self._add_statement(input_id, archive)
                path = by_input[input_id]
                if path is None:
                    entry.lost.append(f"kontoutdrag {input_id}")
                elif not any(f"({path})" in line for line in entry.statement):
                    entry.statement.append(path)

            if not entry.underlag and not entry.statement and not entry.lost:
                waiver = UnderlagWaiverRepository.current_for(voucher.id)
                if waiver is None:
                    entry.note = "inget underlag"
                elif waiver.reason == "none":
                    entry.note = "inget underlag: verifikationen är sitt eget underlag"
                else:
                    entry.note = "inget underlag: godkänt att komma senare"
                if waiver is not None and waiver.note:
                    entry.note += f" ({waiver.note})"
        return index

    @staticmethod
    def _add_source(
        source_id: str, voucher: Voucher, archive: _Archive
    ) -> Tuple[Optional[str], str]:
        """(the path in the archive, or None if the file could not be read;
        how the README names it)."""
        from repositories.intake_repo import IntakeRepository
        from services.intake import IntakeError, IntakeService

        source = IntakeRepository.get_source(source_id)
        label = f"underlag {source_id} ({voucher_number(voucher)})"
        if source is None:
            archive.missing.append((label, "underlaget finns inte i databasen"))
            return None, label
        try:
            content = IntakeService().resolve_source_file(source).read_bytes()
        except (IntakeError, OSError) as exc:
            label = f"{label} {source.original_filename}"
            archive.missing.append((label, f"filen kunde inte läsas: {exc}"))
            return None, label
        name = " ".join(
            part
            for part in (
                voucher_number(voucher),
                voucher.date.isoformat(),
                _clean(voucher.description),
            )
            if part
        )
        ext = _extension(source.original_filename, source.mime_type)
        path = archive.add(f"underlag/{name}{ext}", content)
        return path, path

    @staticmethod
    def _add_statement(bank_input_id: str, archive: _Archive) -> Optional[str]:
        from services.bank_inputs import BankInputError, BankInputService

        service = BankInputService()
        try:
            bank_input = service.get_bank_input(bank_input_id)
            content = service.resolve_input_file(bank_input).read_bytes()
        except (BankInputError, OSError) as exc:
            archive.missing.append(
                (f"kontoutdrag {bank_input_id}", f"filen kunde inte läsas: {exc}")
            )
            return None
        name = _clean(bank_input.original_filename, 100) or bank_input_id
        return archive.add(f"kontoutdrag/{name}", content)

    # ── Filerna Bok redan gör ─────────────────────────────────────────────

    @staticmethod
    def _sie4(fiscal_year_id: str, archive: _Archive) -> None:
        from services.sie4_export import SIE4Exporter

        archive.add(
            "bokforing.si", SIE4Exporter().export(fiscal_year_id=fiscal_year_id)
        )

    @staticmethod
    def _bokslut(fiscal_year_id: str, archive: _Archive) -> None:
        from services.bokslut import BokslutService

        service = BokslutService()
        for name, label in BOKSLUT_FILES:
            try:
                content, _, filename = service.file(fiscal_year_id, name)
            except Exception as exc:  # noqa: BLE001 -- listed, not fatal
                logger.warning("Year archive without %s: %s", name, exc)
                archive.missing.append((label, str(exc) or type(exc).__name__))
                continue
            archive.add(f"bokslut/{filename}", content)

    @staticmethod
    def _invoices(fy, archive: _Archive) -> None:
        from repositories.invoice_repo import InvoiceRepository
        from services.invoice_issue import InvoiceIssueService

        service = InvoiceIssueService()
        invoices = InvoiceRepository.list_all(
            date_from=fy.start_date, date_to=fy.end_date
        )
        for invoice in sorted(invoices, key=lambda i: i.invoice_number):
            if invoice.issued_at is None:
                continue
            label = f"faktura {invoice.invoice_number}"
            try:
                filename, content = service.stored_pdf(invoice.id)
            except ValidationError as exc:
                archive.missing.append((label, exc.message))
                continue
            archive.add(f"fakturor/{filename}", content)

    @staticmethod
    def _payslips(fy, archive: _Archive) -> None:
        from repositories.payroll_repo import PayslipRepository
        from services.payslip_underlag import PayslipUnderlagService

        service = PayslipUnderlagService()
        for payslip in PayslipRepository.list_paid_between(fy.start_date, fy.end_date):
            label = (
                f"lönebesked {payslip.period_year}-{payslip.period_month:02d}"
                f" ({payslip.id[:8]})"
            )
            try:
                filename, content = service.stored_pdf(payslip.id)
            except ValidationError as exc:
                archive.missing.append((label, exc.message))
                continue
            archive.add(f"lonebesked/{filename}", content)

    # ── Verifikationslista och huvudbok ───────────────────────────────────

    def _reports(
        self,
        fy,
        company,
        vouchers: List[Voucher],
        index: Dict[str, _VoucherIndex],
        archive: _Archive,
    ) -> None:
        from repositories.account_repo import AccountRepository
        from services.pdf_export import PDFEngine

        accounts = AccountRepository.get_all_as_dict(active_only=False)
        numbers = {v.id: voucher_number(v) for v in vouchers}
        engine = PDFEngine()
        common = {
            "company": company,
            "fiscal_year": fy,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }

        voucher_rows = []
        for v in vouchers:
            voucher_rows.append(
                {
                    "number": numbers[v.id],
                    "date": v.date.isoformat(),
                    "description": v.description,
                    "comment": v.comment,
                    "correction_of": self._number_of(v.correction_of, numbers),
                    "rows": [
                        {
                            "account": r.account_code,
                            "name": (
                                accounts[r.account_code].name
                                if r.account_code in accounts
                                else ""
                            ),
                            "text": r.description or "",
                            "debit": r.debit or 0,
                            "credit": r.credit or 0,
                        }
                        for r in v.rows
                    ],
                    "debit": sum(r.debit or 0 for r in v.rows),
                    "credit": sum(r.credit or 0 for r in v.rows),
                    "underlag": index[v.id].underlag,
                    "statement": index[v.id].statement,
                    "lost": index[v.id].lost,
                    "note": index[v.id].note,
                }
            )
        archive.add(
            "verifikationslista.pdf",
            engine.render_pdf(
                "verifikationslista.html", {**common, "vouchers": voucher_rows}
            ),
        )
        archive.add(
            "huvudbok.pdf",
            engine.render_pdf(
                "huvudbok.html",
                {**common, "accounts": self._ledger(fy, vouchers, accounts, numbers)},
            ),
        )

    @staticmethod
    def _number_of(voucher_id: Optional[str], numbers: Dict[str, str]) -> Optional[str]:
        """`A-118` for *voucher_id*, which may be in an earlier year."""
        from repositories.voucher_repo import VoucherRepository

        if not voucher_id:
            return None
        if voucher_id in numbers:
            return numbers[voucher_id]
        other = VoucherRepository.get(voucher_id)
        return voucher_number(other) if other and other.number else voucher_id

    @staticmethod
    def _ledger(fy, vouchers, accounts, numbers) -> List[dict]:
        """Per account: the opening balance (IB is not a voucher), the year's
        transactions with a running balance, and the closing balance."""
        from services.opening_balance import OpeningBalanceService

        opening = OpeningBalanceService().balances(fy.id)
        moves: Dict[str, List[dict]] = {}
        for v in sorted(vouchers, key=lambda v: (v.date, v.series.value, v.number)):
            for r in v.rows:
                moves.setdefault(r.account_code, []).append(
                    {
                        "date": v.date.isoformat(),
                        "number": numbers[v.id],
                        "text": r.description or v.description,
                        "debit": r.debit or 0,
                        "credit": r.credit or 0,
                    }
                )

        out = []
        for code in sorted(set(moves) | {c for c, b in opening.items() if b}):
            balance = opening.get(code, 0)
            ib = balance
            rows = []
            for m in moves.get(code, []):
                balance += m["debit"] - m["credit"]
                rows.append({**m, "balance": balance})
            out.append(
                {
                    "code": code,
                    "name": accounts[code].name if code in accounts else "",
                    "opening": ib,
                    "rows": rows,
                    "debit": sum(m["debit"] for m in rows),
                    "credit": sum(m["credit"] for m in rows),
                    "closing": balance,
                }
            )
        return out

    # ── LÄSMIG.txt ────────────────────────────────────────────────────────

    @staticmethod
    def _readme(fy, company, vouchers, index, archive: _Archive) -> str:
        period = f"{fy.start_date.isoformat()} – {fy.end_date.isoformat()}"
        lines = [
            f"Räkenskapsinformation för {company.name or 'bolaget'}"
            + (f" ({company.org_number})" if company.org_number else ""),
            f"Räkenskapsår {period}",
            f"Arkivet skapat {datetime.now().strftime('%Y-%m-%d %H:%M')} ur Bok.",
            "",
            "Räkenskapsinformationen ska bevaras till och med det sjunde året",
            "efter utgången av det kalenderår då räkenskapsåret avslutades",
            "(bokföringslagen 7 kap.). Arkivet innehåller personnummer från",
            "lönebeskeden och ska förvaras därefter.",
            "",
            "Alla filer går att läsa utan Bok: PDF, text och originalfilerna.",
            "",
            "INNEHÅLL",
            "",
            "  LÄSMIG.txt               den här filen",
            "  bokforing.si             SIE4: kontoplan, ingående och utgående",
            "                           balanser och årets verifikationer. Läses",
            "                           av andra bokföringsprogram, och är text.",
            "  verifikationslista.pdf   alla verifikationer med konteringar och",
            "                           vilka underlag var och en har",
            "  huvudbok.pdf             varje konto: ingående balans, årets",
            "                           transaktioner och utgående balans",
            "  underlag/                underlagen som de lämnades in, namngivna",
            "                           efter verifikationen: nummer, datum, text.",
            "                           Ett underlag som stöder flera",
            "                           verifikationer finns en gång, under den",
            "                           första; listan nedan visar alla.",
            "  kontoutdrag/             kontoutdragsfilerna som är underlag till",
            "                           verifikationer, som hel fil eller genom",
            "                           en transaktion i filen",
            "  fakturor/                utfärdade fakturor, som de skickades",
            "  lonebesked/              lönebesked, som de skrevs ut",
            "  bokslut/                 årsredovisning, fastställelseintyg och",
            "                           deklarationsfilerna",
            "",
            "Verifikationer i serie A är löpande bokföring, i serie B rättelser.",
            "Belopp är i kronor.",
            "",
            "VERIFIKATIONER OCH UNDERLAG",
            "",
        ]
        for v in vouchers:
            entry = index[v.id]
            lines.append(
                f"{voucher_number(v)}  {v.date.isoformat()}  {v.description}".rstrip()
            )
            for path in entry.underlag:
                lines.append(f"    underlag:     {path}")
            for line in entry.statement:
                lines.append(f"    kontoutdrag:  {line}")
            for label in entry.lost:
                lines.append(f"    SAKNAS:       {label}")
            if entry.note:
                lines.append(f"    {entry.note}")
        if not vouchers:
            lines.append("Inga verifikationer.")
        lines.append("")

        if archive.missing:
            lines += ["SAKNAS", ""]
            lines += [f"  {what}: {why}" for what, why in archive.missing]
            lines.append("")

        lines += [
            "CHECKSUMMOR (SHA-256)",
            "",
            "Kontrollera en fil med till exempel `sha256sum <fil>`.",
            "",
        ]
        for path in sorted(archive.files):
            digest = hashlib.sha256(archive.files[path]).hexdigest()
            lines.append(f"{digest}  {path}")
        return "\n".join(lines) + "\n"


def _kr(ore: int) -> str:
    from services.pdf_export import format_sek

    return format_sek(ore)
