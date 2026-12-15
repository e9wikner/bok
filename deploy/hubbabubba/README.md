# Deploying Bok on hubbabubba

This is the deployment path for the home server **hubbabubba**. Bok runs as
two rootless Podman quadlets — `bok-api` and `bok-frontend` — under the
`e9wikner` account's `systemd --user` instance, LAN HTTP, no reverse
proxy. HTTPS, which passkeys need, comes from Tailscale ("HTTPS and passkeys"
below), not from a proxy in this stack. Same model as the other stacks on that box (Home Assistant, MQTT,
Telldus); see `docs/podman.md` in the `hubbabubba` repo for the rationale.

It replaced the earlier Docker Compose deployment on a rented host, which has
been retired and removed from the repo. The `docker-compose.yml` at the root is
now for local and development use only.

Everything here runs **as `e9wikner`, on the box, with no sudo** — after a
one-time setup that does need an admin shell.

## Files

| File | Purpose |
|---|---|
| `deploy.sh` | Run as `e9wikner` on hubbabubba. Pulls source, builds both images, installs the quadlets, restarts, health-checks. |
| `bok-api.container` | Quadlet for the API. Installed to `~/.config/containers/systemd/`. |
| `bok-frontend.container` | Quadlet for the frontend. |
| `/srv/appdata/bok/bok.env` | **Not in git.** The three secrets plus the optional settings below, `mode 600`, `e9wikner`-owned. |
| `/srv/appdata/bok/agent.key` | **Not in git.** Only `BOKFOERING_API_KEY`'s value, on one line, `mode 600`. `scripts/bok-curl` reads it, so an agent needs no read access to `bok.env`. `deploy.sh` writes it from `bok.env` on each run. |
| `/srv/appdata/bok/review.key` | **Not in git.** Only `BOKFOERING_REVIEW_KEY`'s value, on one line, `mode 600`, for a reviewing agent (see "The review key" below). `deploy.sh` writes it from `bok.env` when the variable is set and removes it when it is not. |
| `/srv/appdata/bok/backups/` | Database copies `deploy.sh` takes before starting new code. The five newest are kept. |
| `/srv/appdata/bok/dropzone` | **Not created here.** The `Bokforing` SMB share, owned by the hubbabubba repo — see "Folder intake" below. |

## One-time setup (admin / `rsw` shell)

`e9wikner` cannot write under `/srv/appdata` (it only has traverse access), so
the stack directory and the secrets file are created once by an admin:

```bash
sudo mkdir -p /srv/appdata/bok/data
sudo chown e9wikner:e9wikner /srv/appdata/bok /srv/appdata/bok/data
sudo -u e9wikner install -m 600 /dev/null /srv/appdata/bok/bok.env
```

**Not `chown -R`.** `/srv/appdata/bok/dropzone` is an SMB share owned by the
file server (`rsw:rsw`, `2770`, plus a POSIX ACL granting `e9wikner`). Taking
ownership of it would be reverted by hubbabubba's daily permission check the
next morning, and the churn would show up as drift in the meantime.

Then put the three secrets in `/srv/appdata/bok/bok.env` — **no quotes**, one
per line:

```
BOKFOERING_API_KEY=<openssl rand -hex 32>
JWT_SECRET=<openssl rand -hex 32>
AUTH_PASSWORD=<openssl rand -base64 24>
```

`AUTH_USERNAME` is `admin` (set in `bok-api.container`, not a secret). Save the
`AUTH_PASSWORD` in a password manager — it is the web-UI login.

### The agent's key file

`bok.env` holds `JWT_SECRET` and `AUTH_PASSWORD` next to the API key. An agent
that can read it can log in as the human and get past every `human_only` gate.
So the agent gets the API key alone, in `/srv/appdata/bok/agent.key`, which
`scripts/bok-curl` reads before falling back to `bok.env` (override the path
with `BOK_KEY_FILE`). Deny the agent read access to `bok.env` (e.g. in its
sandbox or permission settings) and allow `agent.key`.

`deploy.sh` writes the file from `bok.env` whenever it is missing or differs.
To create it by hand, without printing the key:

```bash
(umask 077; sed -n 's/^BOKFOERING_API_KEY=//p' /srv/appdata/bok/bok.env | head -1 > /srv/appdata/bok/agent.key)
```

### The review key

A reviewing agent (Bokslut → Granskning, `docs/granskning.md`) gets its own
key, never the bookkeeping agent's. It can `GET` every authenticated route
and `POST /api/v1/review/reports`, nothing else: any other call is
`403 review_key_read_only`, and it is not a human, so `human_only` routes
refuse it too. Set it in `bok.env`, different from `BOKFOERING_API_KEY`
(`deploy.sh` refuses the same value):

```
BOKFOERING_REVIEW_KEY=<openssl rand -hex 32>
```

and run `deploy.sh`, which writes `/srv/appdata/bok/review.key` beside
`agent.key` (`bok-api.container` reads all of `bok.env` through
`EnvironmentFile`, so the API gets the variable on restart). Unset or empty,
review with its own key is off (an empty bearer never matches it) and
`deploy.sh` removes `review.key`. To revoke a key, change or remove the line
and deploy again.

Point the reviewer at the public entrypoint,
`http://hubbabubba:8000/api/v1/review/entrypoint`. To call the API as the
reviewer from the box, without the key entering a transcript:

```bash
BOK_KEY_FILE=/srv/appdata/bok/review.key scripts/bok-curl GET /api/v1/review/instructions
```

(`bok-curl` prefers `BOKFOERING_API_KEY` from the environment over the key
file, so leave that variable unset in the reviewer's shell.)

### Optional settings in `bok.env`

Everything below is off or defaulted when absent.

| Variable | Default | What it does |
|---|---|---|
| `BOKFOERING_REVIEW_KEY` | empty | The read-only review key, see "The review key" above. Empty: off. |
| `AGENT_RUNTIME_ENABLED` | `False` | `true` starts the internal agent worker, which books pending intake with an LLM. It costs money, so it is off unless you say so. `deploy.sh` refuses to run if it is `true` and `LLM_API_KEY` is empty. |
| `LLM_API_KEY` | empty | The LLM gateway key. Never logged or returned by any endpoint. |
| `LLM_BASE_URL` | `https://opencode.ai/zen/v1` | The OpenCode Zen gateway, for `opencode/…` models. |
| `LLM_GO_BASE_URL` | `https://opencode.ai/zen/go/v1` | The OpenCode Go gateway, for `opencode-go/…` models. The model id's prefix picks the gateway, so both can be used side by side. |
| `LLM_GO_API_KEY` | empty | Key for the Go gateway. When it is empty, `LLM_API_KEY` is used. |
| `LLM_DEFAULT_MODEL` | *(no longer read)* | The model is chosen in Inställningar → Modell. A value left here is carried over once: on the first start with no model chosen, if it has a row in `services/llm/__init__.py`, it becomes the choice (shown as "vald av LLM_DEFAULT_MODEL"). After that the server ignores it and logs a warning at every start; remove the line. |
| `AGENT_DAILY_BUDGET_ORE` | *(unset)* | Optional daily spend cap in öre, e.g. `5000` for 50 kr. The agent pauses when it is reached. Unset or empty: no cap. |
| `AGENT_MAX_OUTPUT_TOKENS_PER_ITEM`, `AGENT_MAX_TOKENS_PER_TURN` | *(unset)* | Optional token caps: cumulative output per document or thread turn, and output per model call. Unset or empty: no cap (a Messages-protocol model still gets `max_tokens` 32000, which that protocol requires). |
| `AGENT_MAX_ITEMS_PER_PASS`, `AGENT_MAX_TOOL_TURNS_PER_ITEM`, `AGENT_THREAD_WINDOW_TOKENS` | `20`, `25`, `12000` | The other caps; see `config.py`. |
| `WEBAUTHN_RP_ID`, `WEBAUTHN_ORIGIN` | empty | Passkey login, see "HTTPS and passkeys" below. Both empty: off, and the login page shows only the password. |

The backend settings are read when `bok-api` starts, so a change needs only
`systemctl --user restart bok-api.service`.

`/srv/appdata` is on the snapshotted, backed-up `@docker` Btrfs subvolume, so
the SQLite database and `bok.env` are covered by the hubbabubba backup tiers
with no extra configuration.

## Deploy

```bash
ssh e9wikner@hubbabubba
~/Development/bok/deploy/hubbabubba/deploy.sh
```

Log in as `e9wikner` explicitly: a plain `ssh hubbabubba` may land as another
user, who has neither the checkout in `~/Development/bok` nor the user
systemd units. The login shell is fish, so pass multi-line bash to it as
`ssh e9wikner@hubbabubba bash -s <<'EOF' … EOF`.

What it does:

1. Create any missing folders of the dropzone contract (below).
2. Clone/`git pull` the source into `/srv/appdata/bok/src` (after switching
   branch if `--branch` is given).
3. `podman build` `bok-api:latest` (repo root) and `bok-frontend:latest`
   (`frontend-v3/`), but only when the source changed, or with `--force-build`. The previous images are retagged `:previous` first.
4. If it built: stop `bok-api` and copy the database to
   `/srv/appdata/bok/backups/<timestamp>/`. New code can carry migrations,
   and they run when `bok-api` starts.
5. Copy the two `.container` files into `~/.config/containers/systemd/` and
   `systemctl --user daemon-reload`.
6. `systemctl --user restart bok-api bok-frontend`.
7. Curl `/health` on `:8000` and `:3000`, check the DB file ownership, and
   print the dropzone scanner's and the agent's status and the web UI's HTTP code.

`[Install] WantedBy=default.target` in the quadlets means both units come back
on reboot automatically — no `systemctl enable` needed (linger is already on
for `e9wikner`).

Flags: `--no-build` (quadlet + restart only), `--force-build` (rebuild even if
the source is unchanged), `--no-pull` (deploy the checkout as it stands),
`--branch=NAME` (switch the checkout to `origin/NAME` first).

## Previewing an unmerged branch

To run a branch on the box without merging:

```bash
~/Development/bok/deploy/hubbabubba/deploy.sh --branch=NAME
```

The checkout **stays** on that branch. Later plain `deploy.sh` runs
fast-forward it, not `main`. To go back: `deploy.sh --branch=main`. A branch
that adds migrations leaves them applied; check that they are additive before
going back without a database restore.

## Verify

```bash
systemctl --user status bok-api.service bok-frontend.service
curl -fsS http://hubbabubba:8000/health        # {"status":"ok","commit":"<sha>"}
curl -fsS http://hubbabubba:3000/health        # same JSON, via the Next.js proxy
```

Then open `http://hubbabubba:3000/login` and log in with `admin` /
`AUTH_PASSWORD`.

## Update

Re-run `deploy.sh`. It fast-forwards the source and rebuilds only if there are
new commits.

## Rollback

```bash
podman tag bok-api:previous bok-api:latest
podman tag bok-frontend:previous bok-frontend:latest
systemctl --user restart bok-api.service bok-frontend.service
```

A code rollback leaves the database alone, and it should. Migrations only add
things, so older code runs against a newer schema. A column the code stops
using is dropped in a later release, never in the one that stopped using it
(`threads.model` is kept that way).

For a bad database (not a bad build), restore a copy. **Anything booked after
the copy is lost**, and posted vouchers are bookkeeping records under BFL. So
check the audit trail for postings made after the copy, and plan to re-post
them, before you restore:

```bash
systemctl --user stop bok-api.service
ls /srv/appdata/bok/backups/                   # pick the timestamp
rm -f /srv/appdata/bok/data/bokfoering.db-wal /srv/appdata/bok/data/bokfoering.db-shm
cp -p /srv/appdata/bok/backups/<timestamp>/* /srv/appdata/bok/data/
systemctl --user start bok-api.service
```

The per-deploy copies are the only "just before the migration" point. For
anything older, use the `/srv/appdata` Btrfs snapshot. See `docs/backup.md` in
the `hubbabubba` repo.

## HTTPS and passkeys

A passkey (Face ID, Touch ID) logs in instead of the password (issue #86). A
browser offers one only over HTTPS, with a certificate the phone trusts, for a
real host name; `http://hubbabubba:3000` will not do. Tailscale gives the box
such a name and a Let's Encrypt certificate without a proxy in this stack.
The web UI proxies `/api` to the backend (`frontend-v3/next.config.mjs`), so
the browser talks to a single origin and only port 3000 needs HTTPS.

One-time, on the box (admin shell for `tailscale`; HTTPS certificates must be
on for the tailnet in the Tailscale admin console):

```bash
sudo tailscale set --operator=e9wikner      # once: lets e9wikner run serve
tailscale serve --bg --https=443 http://127.0.0.1:3000
tailscale serve status                      # https://hubbabubba.<tailnet>.ts.net
```

`--bg` keeps the serve config across reboots. Then, in `/srv/appdata/bok/bok.env`:

```bash
WEBAUTHN_RP_ID=hubbabubba.<tailnet>.ts.net
WEBAUTHN_ORIGIN=https://hubbabubba.<tailnet>.ts.net
```

and `systemctl --user restart bok-api.service`. Open the HTTPS address, log in
with the password, and add a passkey under Inställningar → Inloggning. The
phone needs Tailscale running to reach the address.

A passkey belongs to its RP ID: changing `WEBAUTHN_RP_ID` (another tailnet
name, a real domain later) makes every registered passkey useless, so remove
them and add new ones. The password keeps working either way. Plain
`http://hubbabubba:3000` keeps working too, with the password only.

## Folder intake (the `Bokforing` SMB share)

Files dropped into `/srv/appdata/bok/dropzone` are picked up by a scanner
thread in `bok-api` every 60 seconds, booked, and moved into `_Inläst/`. That
directory is exported over SMB, so the batch path is: mount the share in
Finder or Explorer, drag in forty receipts, walk away.

```
smb://hubbabubba/Bokforing        (macOS)
\\hubbabubba\Bokforing            (Windows)
```

The share is hidden from the server's share list (`browseable: false`), so
connect to it by exact name.

The same folders are in the web UI: `/?sida=bocker&vy=dropzone` (Böcker →
Dropzone), listed as on the share. One or more files dropped on a folder are
written into that folder (`POST /api/v1/intake/dropzone/files`,
`services/dropzone_upload.py`) and read in by the scanner like any other —
the extension (and, for `Utlägg/`, the folder) decides what each file
becomes, and nothing is ingested by the upload itself. Any top-level folder except `_Inläst/`/`_Problem/` can be
written. A `.csv` is refused at once if its name does not hold exactly one usable
account code.

### The split with hubbabubba

The share is **not** created by this repo. It is declared in
`e9wikner/hubbabubba` — `file_shares` in `ansible/inventory/group_vars/all.yml`,
documented in `docs/samba.md` §3 "Application shares" — and applied with
`python scripts/install.py --tags samba`. That is the same boundary every stack
on that host uses (`docs/podman.md` §4): the host repo prepares, the project
deploys. `deploy.sh` refuses to run if the directory is missing or unwritable,
and names what to fix.

Two things must hold on that side, or nothing here works:

- **The directory exists**, at `/srv/appdata/bok/dropzone`. Deliberately not
  under `/srv/storage`: that pool is three spinning disks that hubbabubba puts
  into standby after 30 minutes, and a 60-second scan there would keep waking
  them. `/srv/appdata` is NVMe, and is already snapshotted and backed up.
- **A POSIX ACL grants `e9wikner`** (`host_acl` in the share declaration).
  `bok-api` runs rootless with `UserNS=keep-id`, so the container's root *is*
  that account on the host. Without the grant the scanner cannot move a file —
  and a full `Underlag/` looks identical whether the scanner is stuck or nobody
  has dropped anything.

### The folder contract

`deploy.sh` creates these:

```
Underlag/                       kvitto, faktura, avtal ... agenten avgör
Utlägg/                         utlägg (privat betalt, företaget ersätter)
_Inläst/2026-09/                ← inlästa filer flyttas hit
_Problem/                       ← avvisade filer, med .txt som förklarar
```

What a file is follows its **extension**, wherever it lies: a `.csv` is an
account statement, a `.se`/`.si`/`.sie`/`.sie4` is a whole-year SIE4 export
(bokförs direkt), anything else is an underlag. `Utlägg/` is the only folder
that adds a type, so it takes documents only; a CSV or SIE4 file there goes to
`_Problem/`. Any other folder is read like `Underlag/` (so `Kvitton/` from
before still works). Names match case- and NFC/NFD-insensitively.

A statement's file name holds the account code **anywhere**: `1930 oktober.csv`,
`oktober 1930.csv`, `1630-2026-10.csv`. The code is a four-digit number
standing on its own (not inside `20261001` or `x1930y`) that is an active asset
or liability account in the chart, so a year such as 2026 is ignored. Exactly
one such number is required; none or several sends the file to `_Problem/` with
the reason. Skatteverket's tax-account export is recognised as 1630 even
without a code. A `.txt` is always sidecar metadata, never a document.

Files are never deleted, only moved. A file still being written is left alone
until it has been quiet for `DROPZONE_QUIET_SECONDS` (30 here, up from the
10-second default: SMB writes straight to the final filename, so that timer is
the only guard against reading a half-copied PDF).

### Checking it is alive

```bash
curl -fsS -H "Authorization: Bearer $BOKFOERING_API_KEY" \
  http://hubbabubba:8000/api/v1/intake/dropzone/status
```

Reports when the scan last ran, how many files are waiting, how many are in
and `_Problem/`. The
same information is on the intake page in the web UI, which warns when the
scanner has stopped. `deploy.sh` prints it at the end of every deploy.

If the share is fine but nothing is picked up:

```bash
getfacl -p /srv/appdata/bok/dropzone      # expect user:e9wikner:rwx
systemctl --user status bok-api.service
journalctl --user -u bok-api.service | grep -i dropzone
```

## Rotate a secret

Edit `/srv/appdata/bok/bok.env` and `systemctl --user restart bok-api.service`.
That covers `LLM_API_KEY` too.

## Config knobs

The quadlets hardcode ports `8000` (API) and `3000` (frontend), the `admin`
username, and the dropzone settings (`DROPZONE_ENABLED`, `DROPZONE_DIR`,
`DROPZONE_QUIET_SECONDS`). Removing the `DROPZONE_ENABLED` line turns folder
intake off and makes the share preflight moot; the web upload stays either way. Change them by editing the `.container` files here and
re-running `deploy.sh`. There is intentionally no TLS / reverse proxy layer in
the stack — that matches every other service on hubbabubba. HTTPS comes from
`tailscale serve` in front of port 3000 ("HTTPS and passkeys").
