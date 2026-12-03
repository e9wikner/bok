"""Domain types for `underlagstolkning`.

An `Interpretation` is one row of `intake_interpretations` (migrations 030,
031): what the model read from an underlag (`vendor` … `lines`, claims) and
what the server computed from it at that moment (`checks`, `confidence`,
`match`, `candidates`, `expected`, facts). It is never rewritten; a new interpretation of the
same source is a new row.

No logic here beyond (de)serialising the `*_json` columns. Computing the
checks, the confidence, the ranking and the hypothesis live in
`services/interpretation.py`; the SQL in `repositories/interpretation_repo.py`.
"""

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Literal, Mapping, Optional

# §6.4: three levels, not a number.
Confidence = Literal["high", "medium", "low"]

# §7.4: `exact` when `diff_ore = 0` and `|date_diff_days| <= 3`;
# `exact_no_date` when `diff_ore = 0` and there is no `document_date`;
# otherwise `amount_diff`.
MatchKind = Literal["exact", "exact_no_date", "amount_diff"]

# §6.3: the values each check can take.
LinesSumCheck = Literal["ok", "mismatch", "not_applicable"]
VatRateCheck = Literal["ok", "mismatch", "not_applicable"]
VatShareCheck = Literal["ok", "implausible", "not_applicable"]
TextLayerCheck = Literal["agrees", "disagrees", "not_available"]
DateCheck = Literal["ok", "future", "missing"]
CurrencyCheck = Literal["sek", "not_sek"]


@dataclass(frozen=True)
class Checks:
    """The server's checks of what the model read (§6.3), stored as
    `checks_json`. Computed by `services.interpretation.run_checks`; the
    confidence is derived from them, never from the model (§6.4)."""

    lines_sum: LinesSumCheck
    vat_rate: VatRateCheck
    vat_share: VatShareCheck
    text_layer: TextLayerCheck
    date: DateCheck
    currency: CurrencyCheck

    def to_dict(self) -> Dict[str, str]:
        """As stored in `checks_json` and returned by the tool, in §6.3's
        order."""
        return asdict(self)


@dataclass
class Candidate:
    """A posted voucher without underlag that the document was compared
    with (§7.2-§7.3). Dates are ISO strings, as in the JSON the tool
    returns (§6.5); amounts in öre.

    `amounts` is `{"document_ore", "voucher_ore"}`, `vat` is
    `{"document_ore", "voucher_ore", "equal"}`, `bank_transaction` is the
    linked bank event (`id`, `date`, `amount_ore`, `counterpart_name`, …) or
    `None`."""

    voucher_id: str
    voucher_number: Optional[str]
    voucher_date: str
    voucher_description: Optional[str]
    amounts: Dict[str, int]
    diff_ore: int
    date_diff_days: Optional[int]
    vat: Dict[str, Any]
    bank_transaction: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Candidate":
        return cls(**dict(data))


@dataclass
class Match(Candidate):
    """The unambiguous best candidate (§7.4): a `Candidate` plus `kind` and
    the server's `hypothesis` (`{"text", "basis", "lines"}`, §7.5) or
    `None`. `diff_ore` is document − voucher."""

    kind: MatchKind = "amount_diff"
    hypothesis: Optional[Dict[str, Any]] = None
    # The index of the document's line the voucher matched, when the match
    # is one dated line rather than the whole document (a tax decision's
    # due date, an instalment). Left out of the JSON when `None`, so a
    # whole-document match reads as before.
    line: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        # §7.4's key order: `kind` first.
        data = asdict(self)
        if data.get("line") is None:
            data.pop("line", None)
        return {"kind": data.pop("kind"), **data}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Match":
        return cls(**dict(data))


@dataclass
class Expected(Match):
    """The comparison with the voucher the agent named in
    `expected_voucher_id` (§7.3): the full `Match` form, computed even
    outside the windows, plus whether it is the unambiguous `match`.
    Returned by the tool and stored as `expected_json` (migration 031)."""

    is_best_match: bool = False

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Expected":
        return cls(**dict(data))


@dataclass
class Interpretation:
    """One `intake_interpretations` row (§5)."""

    intake_source_id: str
    total_ore: int
    checks: Dict[str, str]
    confidence: Confidence
    actor: str
    vendor: Optional[str] = None
    document_date: Optional[date] = None
    currency: str = "SEK"
    vat_ore: Optional[int] = None
    invoice_number: Optional[str] = None
    lines: List[Dict[str, Any]] = field(default_factory=list)
    match: Optional[Match] = None
    candidates: List[Candidate] = field(default_factory=list)
    expected_voucher_id: Optional[str] = None
    expected: Optional[Expected] = None
    agent_run_id: Optional[str] = None
    thread_id: Optional[str] = None
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = field(default_factory=datetime.now)

    # -- (de)serialisation of the *_json columns ---------------------------

    def json_columns(self) -> Dict[str, Optional[str]]:
        """`lines_json`, `checks_json`, `match_json`, `candidates_json` and
        `expected_json` as stored. `match_json` is `NULL` when there is no
        unambiguous match, `expected_json` when nothing was compared with
        an expected voucher."""
        return {
            "lines_json": _dumps(self.lines),
            "checks_json": _dumps(self.checks),
            "match_json": _dumps(self.match.to_dict()) if self.match else None,
            "candidates_json": _dumps([c.to_dict() for c in self.candidates]),
            "expected_json": (
                _dumps(self.expected.to_dict()) if self.expected else None
            ),
        }

    @staticmethod
    def from_json_columns(
        *,
        lines_json: Optional[str],
        checks_json: str,
        match_json: Optional[str],
        candidates_json: Optional[str],
        expected_json: Optional[str] = None,
    ) -> Dict[str, Any]:
        """The inverse of `json_columns`, as keyword arguments for
        `Interpretation(...)`."""
        match = json.loads(match_json) if match_json else None
        compared = json.loads(expected_json) if expected_json else None
        return {
            "lines": json.loads(lines_json or "[]"),
            "checks": json.loads(checks_json),
            "match": Match.from_dict(match) if match is not None else None,
            "candidates": [
                Candidate.from_dict(c) for c in json.loads(candidates_json or "[]")
            ],
            "expected": (
                Expected.from_dict(compared) if compared is not None else None
            ),
        }


def _dumps(value: Any) -> str:
    # Swedish text (`”Pant”`, `Förbrukningsinventarier`) stored as written.
    return json.dumps(value, ensure_ascii=False)
