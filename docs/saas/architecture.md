# PRINT OS as a service: architecture

Three programs, one code base:

```
        browser                                            workshop
           │ HTTPS                               ┌───────────────────────────────┐
           ▼                                     │  PRINT OS Bridge              │
┌───────────────────────────┐    WebSocket (TLS) │  printos.bridge               │
│ PRINT OS Cloud            │◄───────────────────│   link · journal · commands   │
│ printos_cloud             │  opened by the     │        │ uses                 │
│  accounts · workspaces    │  Bridge; nothing   │  printos (the engine)         │──► printers
│  roles · plans · bridges  │  listens in the    │   drivers · monitor · SQLite  │    (local network, USB)
│        │ uses             │  workshop          └───────────────────────────────┘
│  printos (the engine)     │                    ┌───────────────────────────────┐
│   stock · prints · costs… │                    │  PRINT OS desktop             │
│        │                  │                    │  Tauri + the same engine,     │──► printers
│  PostgreSQL               │                    │  works alone, no account      │
└───────────────────────────┘                    └───────────────────────────────┘
```

- **`printos`**, the existing engine, holds the business rules and the printer drivers. It does not know which program it runs in.
- **`printos_cloud`** adds only what a shared service needs: accounts, sessions, organisations, workspaces, roles, plans, Bridges, PostgreSQL. It serves the engine's own routes.
- **`printos.bridge`** is the engine plus an outgoing link. No second implementation of a driver, of the monitor or of print tracking.
- **`frontend`** builds twice from the same pages: `dist` (desktop, phone) and `dist-cloud` (`cloud.html`, `src/cloud/`). `lib/features.ts` says which modules and permissions are available.

## Choices, and what was set aside

| Choice | Why | Set aside |
|---|---|---|
| Modular monolith, one process | One team, one database, transactions across stock/prints/costs | Microservices: network failures and duplicated rules, for no load that needs them |
| Same business code on two databases | A rule fixed once is fixed everywhere; the desktop keeps its file | A second set of modules with an ORM |
| PostgreSQL with row-level security | A forgotten `WHERE` returns nothing instead of someone else's data | One database per customer (migrations × customers); filtering in Python only |
| Workspace carried by a context variable | Business functions did not have to change | A `workspace` argument through hundreds of calls |
| Link opened by the Bridge | No open port, no router setup, works behind any NAT | Port forwarding, VPN |
| Closed list of commands | A hacked cloud cannot run anything of its choosing in a workshop | Generic "call this route" or script message |
| Opaque session in a cookie | Revocable at once, unreadable by scripts | JWT: valid until it expires |
| No new front-end framework | Same kit, same look as the desktop | A rewrite |

New server dependencies: `psycopg` and `psycopg_pool`, nothing else. Argon2id and Ed25519 come from `cryptography`, already used.

## People, organisations, workspaces

```
user ──< organization_members >── organization ──< workspace ──< devices (Bridges)
  └────< workspace_members >──────────────────────────┘     └──< printers, stock, prints…
                                  organization ── subscription (plan)
```

- A person gets a personal organisation, and can create or join others. **The subscription belongs to the organisation**, the data to the workspace (one workshop).
- Roles in a workspace: *viewer* (reads), *operator* (also stock, prints, timers, machine commands), *admin* (also printers, Bridges, members, workspace). Owners and admins of the organisation are admins of all its workspaces.
- Each route asks for one permission (`access.py`, `modules.py`). A route of the engine that is not listed answers 404, so a new one is never opened by accident.

## A request

1. `Door` (`app.py`), before the body is read: language, session, protection against forged requests, then membership for `/api/w/{workspace}/…`. A workspace that does not exist and one that is not yours give the same answer.
2. The route checks its permission and, when it adds something, the plan's limit, in the same transaction.
3. The engine's function runs inside `tenancy.use(workspace)`. Each transaction tells PostgreSQL the workspace; the policies hide and refuse every other row.

Details and tests: [security](security.md).

## The Bridge

**Association.** An admin asks for a code (10 characters, 10 minutes, one use). On the workshop's computer, the application's settings (or the command `pair`) show which workspace the code belongs to; once accepted, an Ed25519 key is created and its public half is sent. Both sides show the same fingerprint; the admin approves it in the browser. The private key never leaves the computer's credential store.

**Link.** One WebSocket. The cloud sends a random number, the Bridge signs it together with the address it dialled (a signature obtained by another server is useless). Lost links are reopened with growing, randomised delays.

**What goes up.** The printers (name, kind, model, state), at most one state per second and per printer, and a numbered journal: prints, connections, errors. Addresses, serial numbers, access codes and camera URLs are not part of the format (`bridge/protocol.py`), and unknown fields are refused by both sides. A printer or a print is named by its local number **and its creation date**: restoring a backup makes numbers available again, and a new print must never replace another one in the cloud.

**Without the Internet.** The Bridge follows the printers as before. The journal is written to `bridge.db`; on return, everything after the last acknowledged number is sent, and the cloud ignores what it already has. All prints are kept; connection lines are capped at 2,000. The link only observes the engine: if it fails, monitoring does not.

**What comes down.** Four commands: search the network, add a printer found by that search, reconnect a printer, and pause/resume/stop. Each has an identifier (never run twice) and an expiry; each is checked again on the Bridge against its own permissions and the machine's state, and logged on both sides. Pause/resume/stop is **off by default** and can only be allowed on the Bridge itself (settings of the application, or `allow machine_control`). In the browser, the same confirmation as on the desktop is shown first.

**Revocation** closes the link at once and the key is refused from then on. Printers and their history stay in the workspace.

## Cloud or workshop?

| Work | Where | Why |
|---|---|---|
| Printer protocols, cameras | Bridge | Only reachable there; must go on without the Internet |
| Slicing (OrcaSlicer) | Bridge | Already installed there, uses the person's presets; no compute cost; the file is needed next to the printer anyway |
| Simulation (gmsh, CalculiX) | Bridge, cloud workers later | Minutes of processor and gigabytes of memory per run: must be paid by a plan before it is offered |
| Mesh analysis and repair | Cloud worker for small files, Bridge for large ones | Seconds of processor; needed from the browser |
| Thumbnails, reports, statistics, costs | Cloud | Light, useful everywhere |
| Timelapse encoding | Bridge | Raw pictures are there; only the finished film travels |
| AI calls | Cloud | The key belongs to the workspace; local models stay possible through the Bridge |

A model leaves the workshop only if it is put in the library; work done on the Bridge keeps it there.

## The desktop application

It goes on working alone, without an account. As it contains the engine, it can also **be the Bridge** (`bridge/service.py`): Settings › General › PRINT OS Cloud, an option that is off until a code is accepted there. Before that, no file is created, no thread runs and nothing is sent.

- The same `BridgeLink` as the standalone program, on the engine already running: one monitor, one database, one connection to each printer. If the link fails, the application goes on.
- The desktop database stays the reference for its own printers. The cloud receives their state, and the prints that start after the association; earlier history is the subject of the next section.
- The association belongs to the computer: it is not part of a backup, and restoring one does not change it.
- It is managed on the computer only: a phone linked to the application is refused (`COMPUTER_ONLY` in `main.py`).
- A standalone Bridge remains possible on a computer without the application (a Raspberry Pi, for instance). It has its own folder and its own entries in the system's keyring.

## Moving a desktop database to a workspace

Designed, **not built yet**. The desktop file is never written to.

1. The desktop makes a normal backup (existing function, integrity check included). The import reads that copy.
2. The backup is brought to the current schema version on the copy, by the engine's own migrations.
3. A dry run counts rows per table, checks every relation and every file hash, and lists what will not be taken: printer connections, keys, local paths. It shows what would exceed the plan.
4. The person reviews this report and confirms.
5. One transaction inserts everything. Numbers are kept when the workspace is empty, which keeps all relations; the import is refused otherwise, rather than guessing a merge.
6. Counts and stock totals are compared before the transaction is validated; a difference cancels everything.

The PostgreSQL tables have the same columns as SQLite, checked by `test_same_tables_as_the_engine`, which is what makes step 5 a copy.

## More than one instance

The service runs as **one process for now**. The state of the links, the queue of live messages and the timers' scheduler live in its memory. What must survive a restart is in the database, and Bridges reconnect by themselves, so a restart costs a few seconds of live display.

To run several: `LISTEN/NOTIFY` for live messages, a row saying which instance holds each Bridge and forwarding of commands to it, an advisory lock for the scheduler. The interfaces concerned are `Hub` (`bridges.py`), `core/events.py` and `Scheduler`. Not worth doing before one process is no longer enough, or before uninterrupted updates are needed.

## Files

Not stored yet. Planned: an interface with two implementations, a folder (development, self-hosting) and an S3-compatible store; contents addressed by SHA-256 *within* a workspace, never shared between workspaces (a shared store would tell someone that a file exists elsewhere); downloads through the service or short-lived signed links; size counted against the plan in the transaction that records the file.
