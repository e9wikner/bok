# AGENTS.md

Guidance for coding agents working in this repository.

## Project

**Bok** — a Swedish bookkeeping system for small limited companies: FastAPI
backend, Next.js frontend, double-entry ledger with an immutable audit trail.
It is built to satisfy Bokföringslagen (BFL) and BFNAR 2013:2, and exposes an
agent-facing API so an LLM agent can post vouchers while the backend enforces
the formal accounting constraints.

## Commands

```bash
# Backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python main.py --init-db --seed        # one-time DB init + test data
DEBUG=true python main.py              # serve on 127.0.0.1:8000 (default secrets need DEBUG=true)

pytest tests/ -n auto                  # parallel; drop -n auto to debug serially
pytest tests/test_ledger.py::test_name
black . && isort . && flake8 && mypy . # config i pyproject.toml och .flake8

# Frontend (port 3000)
cd frontend-v3 && npm install && npm run dev
npm run build && npm run lint

# Both, in containers
docker compose up --build
```

Interactive API reference: `http://localhost:8000/docs`, schema at
`/openapi.json`. There is no hand-maintained endpoint document — the generated
schema is the reference.

## Worktrees

Worktrees live in `.claude/worktrees/<name>` (`claude -w <name>`). In a new one:

```bash
ln -s ../../../venv venv                                     # share the main venv
export DATABASE_URL=sqlite:////tmp/bok-$(basename "$PWD").db # else all checkouts share /tmp/bokfoering.db
```

## Append-only storage — the rule to not break

Posted vouchers are **never** modified or deleted. Enforced in three places, on
purpose, so that no single layer's bug can violate BFL:

1. SQL triggers reject UPDATE/DELETE on posted vouchers.
2. `VoucherValidator` (service layer) checks before posting.
3. No PATCH/PUT endpoints exist for posted resources.

Corrections go through B-series reversal vouchers only. `draft` is editable;
`posted` is not.

A period (a month) or a fiscal year can be locked so nothing new is posted in
it. The agent may lock (`stang_perioder`, or the API key); only a logged-in
human may unlock (JWT — the API key gets `403 human_only`). Unlocking never
touches posted vouchers, and both lock and unlock are audit-logged.

Do not add an "edit posted voucher" path, relax a trigger, or delete rows to fix
test data — reverse and re-post instead.

The link between an underlag (intake source) and a voucher follows the same
rule (migration 035). `voucher_intake_sources`, `intake_link_basis` and
`voucher_intake_unlinks` refuse UPDATE/DELETE. A wrong link is undone by an
unlink row (`IntakeLinkService.unlink`, the tool `koppla_bort_underlag`,
`POST /api/v1/intake/{id}/unlink`). The link row stays. "Current" means the link
has no unlink row, and anything that asks "is this linked?" must read current
links only.

One underlag may support several vouchers (migration 044): a loan agreement
behind every amortisation, an annual invoice accrued month by month. The
trigger allows one current link per source *and voucher*. The guard against
booking one receipt twice is in the services. The server links an underlag on
its own only while it supports no voucher. A further link needs a human's
press: a `foresla_delat_underlag` card (`services/intake_reuse.py`) linking
once or approving the underlag for the rest of that voucher's fiscal year
(`intake_reuse_approvals`, append-only, revocable by a human), or a
`foresla_verifikation` card that names the vouchers the underlag already
supports.

A statement transaction's link to a voucher works the same way (migration
040). `voucher_bank_transactions` and `voucher_bank_transaction_unlinks` refuse
UPDATE/DELETE; a wrong link is undone by an unlink row
(`StatementMatchService.unlink`, the tool `koppla_bort_banktransaktion`,
`POST /api/v1/bank-inputs/transactions/{id}/unlink`). Read links through the
view `current_voucher_bank_transactions`. The server never automatically re-links
a transaction that has been unlinked.

An issued invoice is append-only too. An invoice comes into being only when a
logged-in human issues a draft (`POST /api/v1/invoice-drafts/{id}/issue`; the
API key gets `403 human_only`). Issuing creates the invoice, its posted voucher
and the stored PDF in one transaction (`services/invoice_issue.py`). Migration
038's triggers let only `status` and `paid_amount` change once `issued_at` is
set. The PDF is räkenskapsinformation: it is linked to the voucher as underlag
and served byte for byte (`GET /api/v1/invoices/{id}/pdf`), never re-rendered.
A wrong invoice is corrected with a credit note.

The view Fakturor carries the whole flow (F2): a logged-in human writes an
invoice draft in a form there, issues it, sends the stored PDF themselves and
marks it sent. Bok sends no e-mail. The marking is append-only (migration 064,
`services/invoice_sending.py`): `invoice_sendings` and
`invoice_sending_revocations` refuse UPDATE/DELETE, at most one current marking
per issued invoice, undone by a revocation row. `POST /invoices/{id}/sent` and
`/sent/undo` are `human_only`. `invoices.status = 'sent'` is set at issuing and
does not mean sent; read `sent_on` in `GET /invoices`. Each row has a Kommentar,
printed in the PDF's KOMMENTAR column: a first line that is a date, period or
month becomes the row's delivery, the rest its `comment` (migration 065). The form saved over a
pending proposal (`POST /invoice-drafts/{id}/replace`, `human_only`) replaces it
in the thread as `andra_fakturautkast` does; `discard` rejects it.

The field at the top of Fakturor fills in the form from one sentence
(`POST /invoice-drafts/fill`, `human_only`, `services/invoice_fill.py`): one
short model session with a single tool, run with trigger `invoice_form` and
counted with the threads in the cost statistics. It saves no draft. The server
resolves customer, article and price, leaves what the sentence does not say
empty, and computes the notes on figures to check and possible duplicates
itself. `ny likadan` on an issued invoice opens the form from its
`source_draft_id`, in the web only: a delivery month moves with the invoice
date, an exact delivery date is dropped and said so.
The view carries no help text: one entry (`Ny faktura`, which the agent fills
in from the field, or from the last invoice without its quantities when the
field is empty), and one button per row naming its next step. Make a step
clearer by changing the step, not by explaining it.

In a thread, an invoice draft is proposed as a card (`foresla_faktura`,
`services/invoice_proposal.py`, migration 039). The draft behind a pending card
is never edited in place: `andra_fakturautkast` creates a new draft that
replaces it and rejects the old one, and `PUT`/`reject` on the old draft get
`409 draft_in_thread`.

## Layering

- `api/routes/` — HTTP only: parse, authenticate, map domain errors to status codes.
- `services/` + `domain/` — all business rules; services orchestrate, domain models validate.
- `repositories/` + `db/` — all SQL. No SQL anywhere else; no HTTP concerns here.

Service-to-service imports are deferred inside methods to avoid import cycles.

## Non-obvious constraints

- **SQLite connections are thread-local, with WAL mode** (`db/database.py`).
  Required for FastAPI/uvicorn thread safety — do not cache a connection across
  threads or share one between requests.
- **A route handler is `def` unless it awaits something.** An `async def`
  handler runs on the event loop, and our SQLite calls are blocking, so one
  slow handler stalled every request. `tests/test_route_handlers.py` guards it.
- **Voucher lists are only fast with the planner's help** (migration 063).
  The derived fields in `repositories/voucher_repo.py` are correlated
  subqueries per voucher. They rely on the partial index on
  `vouchers.correction_of` and on `CROSS JOIN` to fix the join order, not on
  ANALYZE statistics (there are none). Check `EXPLAIN QUERY PLAN` when
  changing one: a `SCAN` inside a subquery makes a year take seconds.
- **Migrations are plain numbered SQL files** in `db/migrations/`, applied in
  order at startup. Add a new file; never edit an applied one.
- **Opening balance (IB) is not a voucher** (`services/opening_balance.py`).
  The first fiscal year's is stated in `opening_balances`; every later year's
  is derived on read from the previous year (unclosed result on 2099). No
  `IB`-series voucher can be created; a posted one from before migration 033 is
  ignored as movement everywhere. Anything that sums balances must start from
  `OpeningBalanceService`, not from vouchers.
- **Issuing an invoice books it** in the same transaction: debit 1510
  (kundfordringar) incl. VAT, credit revenue excl. VAT and output VAT per VAT
  code (25 %: 3011/2610). Payment registration creates a second voucher:
  debit the bank account statements are imported for (else 1930), credit
  1510 (`services/invoice.py::payment_bank_account`).
- **An account's name can be corrected, nothing else on it.**
  `LedgerService.rename_account` (the tool `andra_kontonamn`, thread only, and
  `PATCH /api/v1/accounts/{code}`) audit-logs the old and the new name. Vouchers
  refer to the code. Type, VAT code and SRU code steer the reports and
  declarations and have no edit path here.
- **A salary is booked by a human's press, not by the agent.** The agent
  proposes it as a decision card (`foresla_lonebokforing`,
  `services/payroll_proposal.py`, migration 043); answering such a card, and
  `POST /payroll/payslips/{id}/book`, get `403 human_only` with the API key.
  Two more human-rooted paths book without a card (`services/payroll_auto.py`,
  migration 054): "Skapa och bokför" (`POST /payroll/runs/book`) for any
  month, and the payment-day booking, which a human turns on
  (`PUT /payroll/auto-booking`, append-only). On the payment day a background
  thread creates the month's run, payslips and vouchers. It does this only if
  the month has no run yet and the payment day is not before the day the
  choice was turned on. The voucher is dated the payment day, with the net
  salary on the statement account, and the statement matching links the
  payment later. Both paths are `human_only`, and the agent cannot reach
  either.
- **An AGI is booked by the agent from its kvittens, and only so.**
  `bokfor_agi` books the month through `PayrollService.book_agi` with the
  kvittens linked as underlag, and ends the pass like a posting. There is no
  AGI card and no book route or button; a skattekonto row never books an AGI
  (the server links the draws to the voucher).
- **A voucher without underlag is approved by a human's press.**
  `POST /vouchers/{id}/underlag-waiver` with `later` (the underlag comes and is
  still matched then) or `none` (an accrual is its own document) takes it out of
  `missing_attachment`; the API key gets `403 human_only`. Waivers are
  append-only (migration 051) and undone by a revocation row
  (`services/underlag_waiver.py`). The matching reads `MISSING_DOCUMENT_SQL`,
  which ignores waivers.
- **An abstention in the intake pass is a card with alternatives.**
  `registrera_avstaende` with 2–3 `options` (`services/abstention_card.py`,
  migration 060) raises a decision in Verifikationer with a server-added way
  out. The underlag stays `pending` but out of the queue until the card is
  answered. An alternative or free text puts it back in the queue, and the pass
  reads the answer as guidance (`status_line`). The way out records it as
  `failed`. A similar abstention joins a waiting card (`join_decision_id`).
- **A fiscal year is created by a human's press, not by the agent.** An
  underlag dated outside every year gets a `foresla_rakenskapsar` decision card
  (`services/fiscal_year_proposal.py`, migration 041); the create option, answered
  through `POST /decisions/{id}/answer`, creates the year with the card's dates.
  A dropzone underlag waiting on a card is out of the intake pass's queue until
  then. The posting tools refuse to date an underlag out of a locked period
  without a decision, or into another fiscal year
  (`FiscalYearService.check_underlag_dates`).
- **A closing entry is laid out by the server and posted by a human.**
  `foresla_bokslutsposter` takes only the fiscal year; the server picks the
  next entry (moms → periodiseringsfond choice → skatt → årets resultat, and
  the disposition once last year's stämma is stated) with the amounts of the
  Bokslut checks, one card at a time in `bokslut.rapporter`
  (`services/bokslut_entries.py`, migration 058, append-only). Posting one
  with the API key gets `403 human_only`; the press records the underlag
  waiver `none` and lays out the next card. The amounts in `services/bokslut.py`
  (`skatt_figures`, `moms_balances`, `unclosed_result`, `undisposed_result`)
  are shared by the checks and the cards, so a posted entry turns its check
  green.
- **Company details are saved by a human's press, not by the agent.** The
  bankgiro, plusgiro and VAT number are printed on every issued invoice. The
  agent proposes them as a decision card (`foresla_bolagsinformation`,
  `services/company_info_proposal.py`, migration 042); `PUT /company-info`
  gets `403 human_only` with the API key. `GET` stays readable with the key.
- **The model and provider are chosen by a human in the frontend, not in the
  environment.** Agenten → Modell calls `PUT /api/v1/agent/model`
  (`services/llm_selection.py`, migration 061, append-only; the API key gets
  `403 human_only`). The provider is the model id's prefix (OpenCode Zen or
  Go). The newest row wins, with `config.LLM_FALLBACK_MODEL` only as the
  fallback until a human has chosen. The old `LLM_DEFAULT_MODEL` is read
  once: the first start with no row carries a priced value over as the
  choice (`adopt_legacy_model`, audit-logged); after that it is ignored with
  a warning. It is the one model for the pass and every thread: a thread has
  no model of its own, and runs keep their own `agent_runs.model`.
  `threads.model` is still written (the fallback) but never read, because
  the previous release needs it after a code rollback; drop it in a later
  release. Read the model through `current_model()`, never the constant (a
  stored model that has left the price table falls back to it). API keys
  (`LLM_API_KEY`, `LLM_GO_API_KEY`) are secrets, not settings, and stay in the
  environment.
  The models that can be chosen are a list a human refreshes from the
  gateways' catalogue (`POST /agent/models/refresh`, models.dev,
  `services/llm_catalog.py`, migration 062, append-only, `human_only`). The
  newest refresh replaces the built-in `_MODELS` table whole, held in memory
  by `services.llm.set_catalog`: a retired model drops out and shows as
  retired if it was chosen. The same view shows the model evaluation
  (`services/model_eval.py`, snapshots in `MODEL_EVAL_DIR`) and starts
  `scripts/model_eval.py run` as a child process (`human_only`, one at a
  time). Freezing a snapshot stays a host command.
- **A review is started with a temporary key that a human copies.** The
  Granskning view's "Kopiera uppdrag till agent" calls
  `POST /api/v1/review/tokens` (`human_only`). That returns a prompt holding a
  `bokrev_` key, valid for an hour, with the review key's rights: read, plus
  `POST /review/reports` (`services/review_token.py`, migration 056,
  append-only, revocable). Only the key's sha256 is stored.
  `api/deps.py::_key_kind` maps it to `"review"`, so the review-key limits
  apply unchanged.
- **A passkey is registered by a logged-in human and logs in as the
  password does** (`services/passkey.py`, migration 059, issue #86). Login
  (`/auth/passkey/login/*`) is public and gives the same JWT; registering,
  listing and removing a passkey are `human_only`. Off until `WEBAUTHN_RP_ID`
  and `WEBAUTHN_ORIGIN` are set, since a browser needs HTTPS (Tailscale on
  hubbabubba). Passkeys, uses and revocations are append-only; the signature
  counter is the highest one in `passkey_uses`.
- **The year archive is downloaded by a logged-in human only.**
  `GET /bokslut/{fy}/arkiv.zip` (`services/year_archive.py`, issue #82)
  packs a locked fiscal year so it can be read without Bok. It holds the
  payslips' personnummer, so the API key gets `403 human_only`.
- **`docs/to_agent/*.md` is runtime content, not documentation.** It is read and
  served to agents by `repositories/system_instructions.py` and asserted on by
  `tests/test_agent_entrypoint.py`. Editing it changes system behaviour.

## Design

What still needs deciding is in `docs/oppna-beslut.md`. The design source (v10 and
the flow panels) is `BokAI App Redesign.zip`.

## Configuration

All settings come from environment variables via `config.py`. Notable:
`DATABASE_URL`, `BOKFOERING_API_KEY`, `AUTH_USERNAME` / `AUTH_PASSWORD`,
`JWT_SECRET`, `DEBUG`.

Every route needs the bearer (the API key or a logged-in user's JWT), reads
and files too; only `/`, `/health`, login and the agent entrypoint are public
(`api/main.py`, guarded by `tests/test_api.py`). The frontend fetches files as
blobs through `apiClient`, never as a plain `href` or `src`.

To call the API as an agent, use `scripts/bok-curl` — it resolves the host from
`BOK_API_URL` and sets the bearer header without the key entering the transcript.

## Deployment

Two supported paths:

- **hubbabubba (live)** — rootless Podman quadlets `bok-api` and `bok-frontend`
  under the `e9wikner` user's systemd, LAN HTTP, no reverse proxy. Deploy by
  running `deploy/hubbabubba/deploy.sh` **on the box**; details, one-time setup,
  folder intake and rollback are in `deploy/hubbabubba/README.md`. Deploys are
  explicit — there is no auto-update.
- **Docker Compose** — `docker-compose.yml`, for local and dev use.

Remote deployment from a workstation is deliberately unsupported; write your own
script if you need it.

Verifying the live instance:

```bash
curl -fsS http://hubbabubba:8000/health        # {"status":"ok","commit":"<sha>"}
systemctl --user status bok-api.service bok-frontend.service
journalctl --user -u bok-api -f
```

`GET /api/v1/intake/dropzone/status` (bearer auth) reports the folder-intake
scanner. Server state lives in `/srv/appdata/bok/{data,dropzone,bok.env}`.

## CI

`.github/workflows/tests.yml` (pytest + black + isort + flake8 + mypy, then the
frontend's vitest) and `docker-build.yml` (build, health check, pytest in the
container, Trivy scan). These fail the build; only the coverage upload, the
frontend lint, the Trivy scan and `docker-build.yml`'s duplicate lint job are
`continue-on-error`. Python is 3.14 everywhere: the image, CI and mypy's
`python_version`. `requirements.txt` pins exact versions — raise one on purpose
and run the suite in the rebuilt image.
