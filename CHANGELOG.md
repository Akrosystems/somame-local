# Changelog

All notable changes to Somame Local (called Somame Core before 0.2.0). The
mandatory escalation set has not changed in any release and will not shrink
in any release.

## 0.4.0 (not yet released)

### Added

- **Somame Local as an application.** A Windows installer
  (`Somame-Local-Setup-<version>.exe`, attached to each release) installs it
  for the signed-in user without an administrator prompt, with Start menu
  and desktop shortcuts and an uninstaller under Settings, Apps that leaves
  office folders and settings in place. The first run asks for the folder,
  role, supervision level and model (Anthropic, any OpenAI-compatible
  service, or Ollama on the same computer), then opens the office in its
  window, with *Settings* to change them and an option to open at sign-in.
  `somame-local-app` opens the same window from a pip install.
- The model key is sealed with Windows' per-user data protection (DPAPI);
  on macOS and Linux it is kept in a settings file only the user can read.

### Fixed

- A model service that answers "too many requests" (429) or is briefly
  unavailable (500, 502, 503, 504, 529) is asked again after a wait, up to
  three times, honouring `Retry-After`; a request no longer fails on the
  first rate limit. A refusal (400, 401, 403) is still reported at once.

## 0.3.0 (7 December 2026)

### Added

- **Your calendar.** `--calendar` reads iCalendar links or files and
  `--caldav` reads and adds to a CalDAV calendar (credentials from
  `SOMAME_CALDAV_USER` and `SOMAME_CALDAV_PASSWORD`). `calendar_agenda` is a
  read; `calendar_add` is a reversible write whose undo removes exactly the
  event it added. Without CalDAV an event is an `.ics` file in the folder.
  Repeating events are expanded. No invitations are sent.
- **Opening applications, documents and web pages** (`--apps`). Only the
  applications listed in `.somame/apps.json`, started without a shell; only
  documents inside the folder, never a file that would run; only `http`
  and `https` pages, which ask every time at every level.
- **A skill marketplace.** `somame-local skill search`, `install` and
  `update`, and the same from the office page. Eight skills ship in the
  package. Each is pinned to its SHA-256 in the index and read by the skill
  scanner before it is installed; a changed file or a blocked skill is
  refused. Another marketplace is an `index.json` used with `--index` or
  `SOMAME_MARKETPLACE`.
- Skills may declare the tools they use in front matter
  (`declared_tools: [calendar]`), and the scanner takes the declaration
  into account.
- **Memory you can see and edit.** `.somame/memory.json` holds what the
  specialist was asked to remember; every request starts with it. Change or
  forget any note from the office page or `somame-local memory`.
- **Routines.** Requests on a schedule (`hourly`, `every N minutes`,
  `daily HH:MM`, `weekdays HH:MM`, `weekly mon HH:MM`), from the office page
  or `somame-local routine`. A routine missed while the machine was off runs
  once when the office starts again.
- **Skills, scanned first.** `somame-local skill add NAME FILE` adds
  instructions after the same scanner Somame Cloud uses refuses injection,
  exfiltration, destruction and evasion; skills are re-scanned on every use.
- **Telegram, Slack, Discord, WhatsApp and email, both ways.** Requests
  from the people you list, replies sent back, and approvals answered with
  `yes 12` or `no 12`. Slack and Discord are polled through a bot in one
  channel; WhatsApp (Meta's Cloud API) delivers to `/channels/whatsapp` on
  the office, and a delivery without a valid signature is refused. Slack
  and Discord incoming webhooks still send notices.
- **A desktop window.** `somame-local desktop` opens the office in a native
  Tk window: the conversation, waiting approvals with Approve and Decline,
  a request box, and a button for the web office. Each tagged release also
  attaches single-file builds for Windows, macOS and Linux.
- **Screen and voice in the office.** Share one frame of a window or screen
  with the specialist (the browser asks first), and speak a request where
  the browser supports speech. Images reach Anthropic and
  OpenAI-compatible vision models.
- **Runs as a service.** `somame-local service install` starts the office at
  login and restarts it if it stops (systemd user unit, launchd agent, or a
  Windows Task Scheduler task); `somame-local update` says whether a newer
  release is on PyPI.
- **Requests survive a restart.** Requests left unanswered when the office
  stopped run again when it starts.
- **The Supervised Work Specification.** `spec/SUPERVISED-WORK.md` states
  the gate as an open specification; `spec/conformance.json` holds its 108
  cases, and `somame-local conform` checks an implementation against them.

## 0.2.0

### Changed

- **Somame Core is now part of Somame Local.** The package is `somame-local`
  and the rules are `somame_local.gate`, `.provenance`, `.runtime`,
  `.retrieval`, `.metrics` and `.audit`, all importable from `somame_local`.
  `somame-core gate`, `demo` and `verify` are now `somame-local gate`,
  `demo` and `verify`. The `somame-core` package was never published, so
  nothing on PyPI changes. Somame Cloud no longer depends on this
  repository; it keeps its own copy of the same rules, and its audit
  export verifies with `somame-local verify`.

### Added

- `somame-local`, the free local edition: one supervised specialist in a
  terminal, confined to one folder, with your own Anthropic key or any
  OpenAI-compatible server (such as Ollama). Writes ask you at level 1,
  executions ask at every level, and every step is written to a
  hash-chained audit log that `somame-local --verify` checks. Standard
  library only, like the rest of the package.
- somame-local can be overseen from a Somame Cloud workspace
  (`--cloud`, with the install's key in `SOMAME_CLOUD_KEY`): it runs no
  higher than the level the workspace allows, can have held actions
  answered by a named person there (refused if nobody answers in 15
  minutes), and sends its audit log after every step for the workspace
  to check against the hash chain. It fails closed: it does not start if
  the workspace cannot be reached or refuses the key, and stops if the
  workspace disconnects it. `--catalogue-role` takes a role and its
  standard from the workspace's catalogue. Also standard library only.
- The web office (`somame-local --serve`): the same specialist in a
  browser for everyone in the room. Requests carry the asker's name, held
  actions are answered by a named person on the page (nobody in 15
  minutes is a refusal), and every API call needs the office's token. The
  conversation and approvals are kept in SQLite, or in PostgreSQL with the
  new `postgres` extra.
- `--roles` keeps the workspace's catalogue on the machine, so
  `--catalogue-role` works offline.
- `install/raspberry-pi.sh`: the web office as a user service on a
  Raspberry Pi or any Debian or Ubuntu machine.
- `ports/micropython/somame_gate.py`: the gate for microcontrollers,
  checked against `somame_local.gate.decide` for every combination.
- `AsyncRunner` and `AsyncApprover`: the supervised runner for hosts on an
  event loop. Tools, undo functions and approvers may be coroutines. Both
  runners now share one implementation of the decision path, so the
  synchronous and asynchronous paths cannot drift; a test asserts they
  write identical audit entries for identical intents.
- `Totals` and `summarise_totals()`: reporting from pre-summed work (for
  example per-day rollups) under exactly the same rules as `summarise()`.
  The median is reported as unavailable, with its reason, because it
  cannot be recovered from sums.
- `AuditEvent.chained()`: seal one event against a stored head, for hosts
  that keep the chain in their own database. `GENESIS` is now exported.
- `INERT_ACTIONS` is now public (it was the private `_INERT`).
- `py.typed`, so type checkers use the package's annotations.

### Fixed

- `Outcome.held` was `True` for an action a person had **rejected**, so a
  refusal was indistinguishable from an action still waiting for an
  answer. Rejections now carry `rejected_by`, report `rejected`, and are
  not held.
- A `READ` or `DRAFT` tool declared `REVERSIBLE` no longer has to supply a
  dummy `undo`: an action that changes nothing has nothing to put back.
- `retrieval.__all__` now lists `resolve_principals`.

### Changed

- `Outcome.approved_by` is no longer set on a rejection; use
  `Outcome.rejected_by`.

## 0.1.0

First release: the write gate, provenance types, permission-mirrored
retrieval, honest reporting, the supervised runner and the audit chain.
