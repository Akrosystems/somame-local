# Somame Local

**One supervised AI specialist, on your own machine. MIT licensed.**

[![CI](https://github.com/Akrosystems/somame-local/actions/workflows/ci.yml/badge.svg)](https://github.com/Akrosystems/somame-local/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/somame-local)](https://pypi.org/project/somame-local/)
[![Python](https://img.shields.io/pypi/pyversions/somame-local)](https://pypi.org/project/somame-local/)
[![Licence](https://img.shields.io/badge/licence-MIT-green)](LICENSE)
[![Types](https://img.shields.io/badge/types-strict-blue)](pyproject.toml)

Somame lets a company employ AI specialists, trained
to real professional standards, and supervise them the way it supervises
people. Somame Local is the free edition: one specialist that works in
**one folder you choose**, with **your own model**, under the same rule as
the hosted platform. No account, no server, nothing sent anywhere except to
the model you configured.

**On Windows, install the application:** download `Somame-Local-Setup.exe`
from the [latest release](https://github.com/Akrosystems/somame-local/releases/latest)
and run it. It installs for you alone (no administrator), adds Somame Local
to the Start menu and the desktop, and lists it under Settings, Apps, where
it uninstalls; your office folders and settings stay. The first time it
opens, it asks for the folder the specialist works in, its role, its
supervision level and its model: Claude with an Anthropic key, an
OpenAI-compatible service (NVIDIA, OpenAI, Groq, LM Studio) or Ollama on the
same computer. The key is sealed with Windows' own per-user protection.
Then the office opens in its window; *Settings* changes any of it, and it
can open itself when you sign in.

**Anywhere with Python 3.11 or later**, from the terminal
(`somame-local-app` opens the same application window):

```bash
pip install somame-local
export ANTHROPIC_API_KEY=...
somame-local --folder ~/books --role bookkeeper \
  --standard "ACCA Applied Skills: Financial Reporting"

# or a model you run yourself (Ollama, LM Studio, vLLM):
somame-local --folder . --base-url http://localhost:11434/v1 --model llama3.1
```

It also carries the rules it works under, each a short module with no
dependencies, so you can read exactly what it may do without you:

```bash
somame-local gate                 # the full decision table, every action at every level
somame-local demo                 # an agent on the most permissive setting tries to delete something
somame-local verify audit.jsonl   # check a hash-chained audit log, one exported from Somame Cloud too
somame-local conform spec/conformance.json   # check the gate against the published cases
```

The rules are also an open specification any system can implement:
[`spec/SUPERVISED-WORK.md`](spec/SUPERVISED-WORK.md), with 108 conformance
cases in [`spec/conformance.json`](spec/conformance.json).

The name is from the Ghanaian *"soma me"*: "send me".

---

## What the specialist can do

- List, read and write files **inside that folder only**: `..`, absolute
  paths and links that lead out are refused.
- Reads are free. At level 1 (the default) every write is shown to you in
  the terminal first; level 2 lets writes land with an undo; level 0 blocks
  them.
- Commands are offered only with `--allow-commands`, and each one asks you
  at every level, because executions always escalate.
- Everything it does goes into a hash-chained audit log in
  `.somame/audit.jsonl`; `somame-local --verify` checks it, and a log
  edited by hand stops the specialist from starting.
- It works *to* the standard you name and is told it does not hold that
  qualification.
- With `--calendar` or `--caldav` it reads your calendar freely and adds
  events with your approval (see below); with `--apps` it opens the
  applications you list, documents in the folder and web pages.

## The web office: one specialist for everyone in the room

```bash
somame-local --folder ~/books --role bookkeeper --serve
# The bookkeeper's office is open at http://127.0.0.1:8765/?token=...
```

The same specialist, in a browser. People type requests with their name;
the specialist works through them one at a time, in the folder, under the
same gate. What it holds appears for whoever has the page open, and the
first answer, with that person's name, is what the audit log records.
Nobody answering in 15 minutes is a refusal.

- Every call needs the office's token, kept in `.somame/office.token`
  (readable only by you). The page sets a strict Content-Security-Policy
  and loads nothing from outside the machine.
- It listens on this machine only, unless `--host` says otherwise.
- The conversation and the approvals are kept in SQLite in the folder's
  `.somame`, or, for one database across several offices on a home server,
  in PostgreSQL: `pip install "somame-local[postgres]"` and
  `--database postgresql://...`.

## Your assistant, day to day

The office does more than answer the request in front of it:

```bash
somame-local memory add "Invoices go out on the 25th" --folder ~/books
somame-local routine add "weekdays 08:00" "List what came in overnight" --folder ~/books
somame-local skill add month-end ./month-end.md --folder ~/books   # scanned first
somame-local skill search invoices --folder ~/books                 # the skill marketplace
somame-local skill install invoice-follow-up --folder ~/books       # pinned, then scanned
somame-local service install --folder ~/books -- --role bookkeeper  # starts at login
somame-local desktop --folder ~/books                                # the office in a window
somame-local update                                                  # is there a newer release?
```

- **Memory** is a file you can read: every request starts with it, and you
  change or forget any note from the office page or the terminal.
- **Routines** run on a schedule; one missed while the machine was off runs
  once when the office starts again.
- **Skills** are refused if the scanner finds injection, exfiltration,
  destruction or evasion, the same rule Somame Cloud uses.
- **The skill marketplace** ships inside the package (eight skills to begin
  with: invoice follow-up, meeting minutes, month-end checklist, weekly
  plan, quote comparison, customer reply, contract first read, CSV tidy),
  so `skill search` works offline. Each skill is pinned to the SHA-256 of
  its text: a file that changed after it was listed is refused, then the
  scanner reads it like any other skill. `skill update` installs newer
  versions. A company can publish its own: an `index.json` on a web
  address or a disk, used with `--index` or `SOMAME_MARKETPLACE`. The
  office page searches and installs too.
- **Your calendar.** `--calendar` reads an iCalendar link or file (the
  private iCal address Google Calendar, Outlook or Apple Calendar gives);
  `--caldav` reads and adds to a CalDAV calendar (Fastmail, iCloud,
  Nextcloud), with `SOMAME_CALDAV_USER` and `SOMAME_CALDAV_PASSWORD` in the
  environment. Reading needs no approval; adding is a reversible write, so
  at level 1 it asks you first, and its undo removes exactly that event.
  Without CalDAV an added event is an `.ics` file in the folder that your
  calendar opens. No invitations are ever sent. Repeating events are
  expanded (daily, weekly by weekday, monthly, yearly, with exceptions).
- **Opening things** (`--apps`): applications listed in
  `.somame/apps.json` (`{"Spreadsheet": ["libreoffice", "--calc"]}`),
  started without a shell; documents in the folder, but never a file that
  would run (a script, a program, a shortcut); and `http`/`https` pages,
  which ask you every time, because a page opens with your sign-ins.
  Driving an application further is `run_command`, which always asks.
- **A desktop window**: `somame-local desktop` shows the conversation, asks
  about waiting approvals with Approve and Decline, takes new requests, and
  opens the web office. It is Tk, part of Python, on Windows, macOS and
  Linux. Each release also attaches a single-file `somame-local` for each
  system, for people who do not want to install Python.
- **Telegram, Slack, Discord, WhatsApp and email** reach the office both
  ways, each listening only to the people you list; approvals are answered
  with `yes 12` or `no 12`.

  | Channel | Set | Notes |
  | --- | --- | --- |
  | Telegram | `SOMAME_TELEGRAM_TOKEN`, `SOMAME_TELEGRAM_CHATS` | Polled |
  | Slack | `SOMAME_SLACK_TOKEN` (bot, `channels:history`, `chat:write`), `SOMAME_SLACK_CHANNEL`, `SOMAME_SLACK_USERS` | Polled every 15 seconds |
  | Discord | `SOMAME_DISCORD_TOKEN` (bot, Message Content intent on), `SOMAME_DISCORD_CHANNEL`, `SOMAME_DISCORD_USERS` | Polled every 10 seconds |
  | WhatsApp | `SOMAME_WHATSAPP_TOKEN`, `_PHONE_ID`, `_VERIFY`, `_APP_SECRET`, `_ALLOWED` | Meta delivers to `/channels/whatsapp`, so the office needs a public HTTPS address (a tunnel is enough); every delivery's signature is checked |
  | Email | `SOMAME_EMAIL_IMAP`, `_SMTP`, `_USER`, `_PASSWORD`, `_ALLOWED` | Checked every minute |

  `SOMAME_SLACK_WEBHOOK` and `SOMAME_DISCORD_WEBHOOK` still send notices only.
- **Screen and voice**: share one frame of a window with the specialist (the
  browser asks first), or speak a request.
- **Restarts lose nothing**: requests left unanswered run again.

## On a Raspberry Pi

```bash
sh install/raspberry-pi.sh ~/office "bookkeeper"
```

installs the web office as a service on a Raspberry Pi 4 (4 GB or more) or
any Debian or Ubuntu machine. Your model settings go in
`~/.somame/office.env`, readable only by you; with
[Ollama](https://ollama.com) on the same machine, nothing leaves the
building.

## On a microcontroller

A microcontroller cannot host a specialist, but a sensor or actuator a
specialist drives can run the gate itself before it acts:
[`ports/micropython/somame_gate.py`](ports/micropython/README.md) decides
exactly as `somame_local.gate.decide` does, which a test checks for every
combination.

## Overseen from a Somame Cloud workspace (optional)

A company can oversee Somame Local from its Somame Cloud workspace. A
manager registers the install there and gets a key, shown once:

```bash
export SOMAME_CLOUD_KEY=somame_local_...
somame-local --folder ~/books --cloud https://app.somame.example \
  --catalogue-role accounts-payable-specialist   # a role from the workspace's catalogue
```

- It runs **no higher than the level the workspace allows**, whatever
  `--level` says.
- If the workspace says so, what the gate holds is **answered by a named
  person there**, not in the terminal. Nobody answering in 15 minutes is a
  refusal, and so is a workspace that cannot be reached.
- Its **audit log is sent after every step**. The workspace checks every
  entry against the hash chain before keeping it, so a log edited,
  truncated or replaced on the machine is noticed, and the people who see
  audit there are told.
- It **fails closed**: with `--cloud`, it does not start if the workspace
  cannot be reached or does not accept the key, and it stops if the
  workspace disconnects it.

What is sent: the audit log (tools, targets, reasons and who answered,
never the contents of files read), the role, the level, the version and the
folder's *name*, never its path. An action held for a person in the
workspace is sent whole, content included, because they need to see it.
Somame Local is open source and runs on your hardware, so a modified copy
could stop reporting; the workspace shows when it last heard from each
install.

The workspace's role catalogue can be kept on the machine, so a role is
taken without reaching Cloud:

```bash
somame-local --cloud https://app.somame.example --roles      # once, online
somame-local --folder ~/books --catalogue-role accounts-payable-specialist
```

---

## The rules it works under

Each is small enough to read in full, and each exists to prevent a
specific failure. Somame Cloud enforces the same rules.

### 1. The write gate: `somame_local.gate`

Four classes of action always return to a human, at **every** supervision
level including the most autonomous one: `DELETE`, `MOVE_MONEY`,
`PUBLISH_EXTERNAL`, `CHANGE_ACCESS`. So does anything irreversible,
whatever its class.

```python
from somame_local import ActionClass, Reversibility, SupervisionLevel, decide

d = decide(ActionClass.DELETE, Reversibility.REVERSIBLE,
           SupervisionLevel.AUTONOMOUS_AUDITED, target="settlements")
d.needs_human   # True: level 3 does not exempt a deletion
d.rule          # "mandatory"
```

The set is a module-level `frozenset`, not a settings row and not a
database column, because a deployment that can edit it can defeat it. A CI
gate asserts it has not shrunk, and a second one asserts that `gate.py`
imports nothing that could read configuration.

Raising an agent's level buys speed on routine, reversible work. It buys
nothing on the four.

### 2. Provenance: `somame_local.provenance`

`DataOrigin` has five members: `MEASURED`, `RETRIEVED`, `USER_STATED`,
`MODEL_GEN`, `UNAVAILABLE`. There is deliberately **no** `SAMPLE`, `DEMO`,
`MOCK`, `PLACEHOLDER` or `ESTIMATED`. Invented data has no way to be
labelled, so it has no way to be stored and later shown as a measurement.

`Sourced[T]` enforces two things at construction, not at display:

```python
Sourced(42.0, DataOrigin.UNAVAILABLE, reason="…")  # ProvenanceError
Sourced(1.0, DataOrigin.RETRIEVED)                 # ProvenanceError: no source named
Unavailable("No baseline is on record.")           # fine, and it says why
```

`MODEL_GEN` is storable and showable, but `is_evidence` is `False`: a
model's guess is a legitimate thing to keep, and an illegitimate thing to
put behind a reported figure.

### 3. Permission-mirrored retrieval: `somame_local.retrieval`

Index a company's documents, rank them by similarity, *then* filter by
permission, and the ranking itself has already been computed over
documents the asker cannot see. So:

* Access tags are copied onto each passage **at index time**, from the
  source system's own ACL.
* The permission test runs **inside** the search, before any score is
  kept, never over its output.
* An unresolved identity **raises**. It does not quietly fall back to
  "public only", because a silent downgrade is indistinguishable from a
  correct empty result.

```python
index.search(query, frozenset())   # IdentityUnresolved, not []
```

Mirrored ACLs older than `ACL_TTL` (one hour) raise rather than serve.
`InMemoryIndex` is a reference implementation; the tests are written
against the `RetrievalIndex` protocol so they can be pointed at a real one.

### 4. Honest reporting: `somame_local.metrics`

```python
summarise([]).success_rate.value          # None, not 0.0
```

* **No completed work means no success rate.** An agent that has done
  nothing has not failed at anything.
* **Hours returned need a baseline for every task counted**, and the
  baseline must be evidence. One task without one blanks the total rather
  than understating it while looking like the total.
* **Money needs a rate the customer stated.** A rate with any origin other
  than `USER_STATED` is refused, including one this library could have
  inferred. There is no default and no estimator.

Every blank carries its reason, so a dash on a report is never ambiguous
with a bug.

### The runner and the audit chain

`somame_local.runtime` arranges things so a tool **cannot** be reached
except through the gate. The agent never holds a tool; it returns an
`Intent`, and the `Runner` classifies, gates, and only then invokes. A
`Tool` declares its `ActionClass` and `Reversibility` as part of its
identity.

A `Runner` built without an approver **holds** rather than proceeds. A
person's refusal is recorded as such (`outcome.rejected`), never as a hold
still waiting for an answer. `AsyncRunner` is the same runner for hosts on
an event loop; a test asserts both write identical audit entries for
identical intents.

`somame_local.audit` is an append-only, hash-chained log. `verify()` says
where an entry was edited, removed or reordered. Somame Cloud seals its
own audit log the same way, so a workspace's export verifies with
`somame-local verify`, without trusting the platform that wrote it.

## API surface

| Module | Exports | One line |
| --- | --- | --- |
| `gate` | `ActionClass`, `Reversibility`, `SupervisionLevel`, `MANDATORY_ESCALATIONS`, `INERT_ACTIONS`, `decide`, `requires_human`, `Decision` | What needs a human, and why |
| `provenance` | `DataOrigin`, `Sourced`, `Unavailable`, `ProvenanceError`, `check_no_fabrication_member` | What may be stored as a measurement |
| `runtime` | `Tool`, `Intent`, `Outcome`, `Runner`, `AsyncRunner`, `Approver`, `AsyncApprover`, `AlwaysAsk`, `DenyAll` | The supervised execution path |
| `retrieval` | `RetrievalIndex`, `InMemoryIndex`, `Chunk`, `SearchHit`, `Principal`, `resolve_principals`, `IdentityUnresolved`, `AclStale` | Search that cannot leak |
| `metrics` | `TaskRecord`, `Totals`, `Report`, `summarise`, `summarise_totals` | Figures that refuse to lie |
| `audit` | `AuditEvent`, `AuditLog`, `GENESIS`, `TamperDetected` | The record that cannot be rewritten |

All of it is importable from `somame_local` directly.

## Why this half is open

Somame's promise is that you can hand work to an AI specialist without
handing it the ability to quietly do something you would not have allowed,
and without it reporting progress it cannot substantiate. Both are claims
about restraint, and a claim about restraint from a closed-source vendor is
worth very little. So the restraint is here, readable, installable and
testable on its own, under a licence that lets you fork it if we ever
weaken it.

What is **not** here, and is proprietary: the multi-tenant platform, the
billing, the workforce office, the 370-role catalogue, the connectors and
the hosted operations. That is Somame Cloud.

## Repository structure

```
src/somame_local/
  gate.py         the decision function and the mandatory escalation set
  provenance.py   DataOrigin, Sourced, Unavailable
  runtime.py      Tool, Intent, Outcome, Runner, AsyncRunner
  retrieval.py    permission-mirrored search protocol and reference index
  metrics.py      summarise() and the honest-reporting rules
  audit.py        hash-chained append-only log
  checks.py       somame-local gate, demo and verify
  conformance.py  somame-local conform: the gate against spec/conformance.json
  workspace.py    the folder fence and the specialist's tools
  model.py        Anthropic and OpenAI-compatible models, stdlib only
  session.py      the specialist: model proposes, gate decides, you answer
  cloud.py        optional oversight from a Somame Cloud workspace
  office.py       the web office: the same specialist in a browser
  desktop.py      somame-local desktop: the office in a native window
  channels.py     Telegram, Slack, Discord, WhatsApp and email, both ways
  calendars.py    iCalendar feeds and CalDAV: read, and add with approval
  apps.py         open listed applications, documents and web pages
  skills.py       skills, scanned before they are added and on every use
  marketplace.py  skills from a marketplace: pinned, scanned, recorded
  app.py          the application: first-run settings, the sealed key, the office window
  assets/         the application's icon
  market/         the bundled marketplace: index.json and its skills
  store.py        the office's conversation and approvals: SQLite or PostgreSQL
  roles.py        the workspace's catalogue, kept on this machine
  cli.py          somame-local in the terminal
install/
  raspberry-pi.sh the web office as a service on a Pi or any Debian machine
  windows/        the Windows installer (NSIS) and the application's launcher
ports/micropython/
  somame_gate.py  the gate on a microcontroller, decided exactly as gate.py decides
tests/            208 tests: no network beyond localhost; PostgreSQL when given one
docs/
  ARCHITECTURE.md how the modules fit together
.github/
  workflows/ci.yml  the gates, including "the escalation set has not shrunk"
```

## Development

```bash
git clone https://github.com/Akrosystems/somame-local
cd somame-local
pip install -e ".[dev]"
pytest          # no database, no network
mypy            # strict
ruff check src tests && ruff format --check src tests
```

No runtime dependencies, on purpose.

## Documentation

| Document | What it covers |
| --- | --- |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Module map, the decision path, the audit chain, extension points |
| [`CHANGELOG.md`](CHANGELOG.md) | Every notable change, per release |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | How to propose and land changes |
| [`SECURITY.md`](SECURITY.md) | Reporting vulnerabilities |

## Status

`0.4.0`, not yet released (0.3.0 is on PyPI); see [CHANGELOG.md](CHANGELOG.md). The interfaces
in `gate` and `provenance` are the ones we consider settled; `runtime` and
`retrieval` may still move. Breaking changes will go through a major
version, and the mandatory escalation set will not shrink in any version.

## Licence

MIT; see [LICENSE](LICENSE). Somame Cloud is separate and proprietary.
