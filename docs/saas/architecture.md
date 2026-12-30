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
| Closed list of commands | A hacked cloud cannot run anything of its choosing on a workshop's computers | Generic "call this route" or script message |
| Opaque session in a cookie | Revocable at once, unreadable by scripts | JWT: valid until it expires |
| No new front-end framework | Same kit, same look as the desktop | A rewrite |

New server dependencies: `psycopg` and `psycopg_pool`, nothing else. Argon2id and Ed25519 come from `cryptography`, already used.

## People, organisations, workspaces

```
user ──< organization_members >── organization ──< workspace ──< devices (Bridges)
  └────< workspace_members >──────────────────────────┘     └──< printers, stock, prints…
                                  organization ── subscription (plan)
```

- A person gets a personal organisation, and can create or join others. An account is a password, an optional second factor and an address that its owner can take back (`accounts.py`, `account_security.py`, `factor.py`; [rules](security.md)).

**The subscription belongs to the organisation** ([how it is paid](billing.md#subscriptions-through-stripe)), the data to the workspace (one workshop).
- Roles in a workspace: *viewer* (reads), *operator* (also stock, prints, timers, machine commands, cameras and timelapses), *admin* (also printers, Bridges, members, workspace). Owners and admins of the organisation are admins of all its workspaces.
- Roles in an organisation (`organizations.py`): *owner* (everything, several are possible, one at least), *admin* (every workspace), *billing* (the subscription), *member* (the workspaces that list them).
- Each route asks for one permission (`access.py`, `modules.py`). A route of the engine that is not listed answers 404, so a new one is never opened by accident.

## A request

1. `Door` (`app.py`), before the body is read: language, session, protection against forged requests, then membership for `/api/w/{workspace}/…`. A workspace that does not exist and one that is not yours give the same answer.
2. The route checks its permission and, when it adds something, the plan's limit, in the same transaction.
3. The engine's function runs inside `tenancy.use(workspace)`. Each transaction tells PostgreSQL the workspace; the policies hide and refuse every other row.

Details and tests: [security](security.md).

## The Bridge

**Association.** An admin asks for a code (10 characters, 10 minutes, one use). On the workshop's computer, the application's settings (or the command `pair`) show which workspace the code belongs to; once accepted, an Ed25519 key is created and its public half is sent. Both sides show the same fingerprint; the admin approves it in the browser. The private key never leaves the computer's credential store.

**Link.** One WebSocket. The cloud sends a random number, the Bridge signs it together with the address it dialled (a signature obtained by another server is useless). Lost links are reopened with growing, randomised delays.

**What goes up.** The printers (name, kind, model, state), at most one state per second and per printer, and a numbered journal: prints, connections, errors, and what the [failure watch](#camera-settings-and-failure-watch) sees. Pictures of the cameras go through [a link of their own](#cameras), only while someone watches, and [finished timelapses](#timelapses) go up over HTTPS. Addresses, serial numbers, access codes and camera URLs are not part of the format (`bridge/protocol.py`), and unknown fields are refused by both sides. A printer or a print is named by its local number **and its creation date**: restoring a backup makes numbers available again, and a new print must never replace another one in the cloud.

**Without the Internet.** The Bridge follows the printers as before. The journal is written to `bridge.db`; on return, everything after the last acknowledged number is sent, and the cloud ignores what it already has. All prints are kept; connection lines are capped at 2,000. An event that the service cannot apply, three times in a row and through no fault of its database, is written in its log and left out: it must not hold back everything after it. The link only observes the engine: if it fails, monitoring does not.

**What comes down.** A closed list of commands: search the network, add a printer found by that search, reconnect a printer, pause/resume/stop, send a print, cancel one being sent, show a camera, start a timelapse, stop one and set how they are made, set the failure watch, test it and dismiss an alert, describe a machine, ask it one command and how a long one ended, list, delete or start the files it keeps, tell what the slicer offers, start a slicing and cancel it, copy the library and stop, tell which AI models there are and ask one a question. Each has an identifier (never run twice) and an expiry; each is checked again on the Bridge against its own permissions and the machine's state, and logged on both sides (what is only read, asked every few seconds, is not). Pause/resume/stop, [machine commands](#machines), [prints](#printing-from-the-browser), [files of the printers](#machines), [cameras](#cameras), [timelapses](#timelapses), the [failure watch](#camera-settings-and-failure-watch), [computations](#slicing), [the copy of the library](#models-photos-and-the-assistants-notes) and [the AI models](#ai-assistant) are ten separate permissions, **off by default**, that can only be given on the Bridge itself (settings of the application, or `allow machine_control`, `allow manual_control`, `allow remote_prints`, `allow printer_files`, `allow cameras`, `allow timelapses`, `allow failure_watch`, `allow computing`, `allow library`, `allow assistant`). In the browser, the same confirmation as on the desktop is shown first.

**Revocation** closes the link at once and the key is refused from then on. Printers and their history stay in the workspace, and are found again if the computer is associated once more.

## Machines

**Commands** (axes, homing, temperatures, fans, lights, calibrations, macros, emergency stop). The page asks the Bridge what the machine offers now, through the engine's own `printers/control.py`; the same function checks each command again before it is sent. What travels is a word of a closed list with typed arguments: there is **no G-code console** from the cloud, and the raw state of a machine, which holds addresses, stays in the workshop. Several people looking at the same machine ask it once.

Nobody may be in front of the machine, so the browser asks once, before anything moves or heats, whether someone has checked; and **a heater switched on from the cloud is switched off after 30 minutes unless a print uses it**. The Bridge does that alone, connection or not, and after a restart too: the deadline is in `bridge.db`. A target changed meanwhile in the workshop is left alone. The emergency stop, pause and stop have their own places: other commands never keep them waiting.

A long command (homing, calibration, macro) answers at once and goes on in the workshop. The interface follows it by asking the Bridge how it ended: nothing waits in the service, which can be restarted meanwhile. One at a time for each machine.

**Files kept on a printer.** Listed, deleted and started by the name the machine itself gives; anything else is refused. To see and delete them is a permission of its own (`printer_files`); to start one also takes `remote_prints`, and the machine must be free, as for a print sent from the queue. The print is recorded in the workspace first, with its material, and the one the Bridge reports is the same. If the answer is lost on the way, the journal says what happened.

## Printing from the browser

A part of the queue has its sliced file attached. "Launch" shows the same window as on the desktop (which machine, is the plate empty?), then:

1. **Asked.** The service writes a row in `cloud.print_jobs` and sends `print.send` to the Bridge: which printer, which file, its size and its SHA-256. No address, path or G-code is in the message.
2. **Accepted or refused at once** by the Bridge: permission, machine connected and free, format, room on the disk. The person is told why.
3. **Fetched.** The Bridge downloads the file over HTTPS, signing each request with its key; a cut transfer goes on from where it stopped. Size and SHA-256 are checked before anything reaches the machine. The last three files are kept a week, so a second copy is not downloaded again, only checked again.
4. **Sent** to the machine by the engine's own transfer, the one the desktop uses.
5. **Checked again just before the start**: permission, association, machine still free, and nothing printed on it since the request (that part may still be on the plate).
6. **"May it start?"** The Bridge asks the service, which answers yes once, by one update of the row. A print cancelled meanwhile, replaced by another launch, or asked more than an hour ago gets a no. **No answer means no start.**
7. **Reported.** The outcome goes through the journal, so a connection cut only delays it. The print seen on the machine continues the record prepared in the queue, with its material and its costs.

So a cancellation and a start asked at the same moment cannot both win, a print starts at most once, and losing the connection at any point before step 6 leaves the machine still. After it, the print belongs to the machine and to the Bridge, as on the desktop. If the Bridge's computer stops at the very moment of the start, neither side guesses: the person is asked to look, and the machine's own report settles it.

**Automatic starts stay in the workshop.** From the browser, a print always starts because someone asked for it, now. The queue and the plan of a workspace are its own; those of the desktop application are not mixed with them, and each sees the machine busy when the other prints.

**The plan** is computed in the service's process: one at a time, one second at most, kept while nothing changes. Its times are those of the workshop, whatever the time zone of the person who looks; the page says so when they differ. If the plans of many workspaces were to slow the service down, they would be the first work to move to a separate process.

**Never seen on the machine.** A print stopped within a few seconds may never be noticed by the monitor. Three minutes after the start, if the machine does nothing, its history is read; without an answer there, the record is closed as "to be checked" and the person is told. This also applies to the desktop alone.

## Cameras

A camera shows a room, and sometimes people. So its pictures travel only when three conditions meet: the workshop allowed it on its own computer, the person's role includes it (operator or administrator, not viewer), and that person pressed "Watch live".

1. **Asked.** The first person who watches makes the service send `camera.watch` to the Bridge: which printer, and a random name for the link. Others share the same link, so a camera is never read twice.
2. **Joined.** The Bridge checks its permission and opens a second outgoing WebSocket, `/api/bridge/cameras/{name}`, signed with its key. The name works once, for that Bridge alone.
3. **One picture at a time.** The service asks, the Bridge answers with one picture: at most two per second, 960 pixels on the longest side, 400 KB. A slow connection gives fewer pictures, never a growing delay. The engine's camera hub is the source, so timelapses and failure watch go on with the same single connection to the camera.
4. **Nothing but the picture.** It is rebuilt on the Bridge: what cameras write beside it (address, serial number, position) does not leave. When there is no picture, the reason is told in the Bridge's own words; what the network or the camera said, which often quotes an address, stays in the workshop.
5. **Not kept.** The service holds the last picture in memory and forgets it when the last person leaves. One stays only if someone adds it to a print: it is then a photo like any other, counted in the storage limit.

**It stops** five seconds after the last person leaves, at once when the permission is withdrawn, the Bridge revoked or disconnected, and within twenty seconds when that person signs out or loses the role. A page in the background asks for nothing, a direct view pauses after twenty minutes, and the page never starts a camera by itself. In the workshop, the settings of the application name the cameras being watched at that moment, and each request is in its log with the name of the person.

The Bridge serves four cameras at once, and a workspace twelve watchers. A person who watches holds no thread in the service, but the pictures do use its bandwidth: the limits above allow 0.8 MB per second and per watcher at the very most. What real cameras use is to be measured before prices are set.

## Timelapses

Unlike a live picture, a film is **kept**. So it has a permission of its own: allowing one does not allow the other, and only what is recorded after it was given leaves the workshop.

1. **Asked**, from the browser or in the workshop (by hand, or with each print). `timelapse.start` names a printer and how often to take a picture, nothing else. Recording and encoding are the engine's, unchanged, and go on without the Internet.
2. **Told.** What becomes of the recording goes through the journal, so the workspace shows it even when it was started in the workshop. The finished film is announced with its size and its SHA-256.
3. **Brought up** by the Bridge over HTTPS, in pieces of 4 MB, each request signed with its key for that film, that step and that content. The service checks the signature before it reads anything, says where the film stopped, and the Bridge goes on from there after a cut. One film at a time, 512 MB at most.
4. **Checked, then kept.** Size, SHA-256 and type; then the file and the record that names it are written in one transaction, which also checks the plan's storage limit. Until then the film is shown as on its way, never as ready.

The pictures the film is made of stay in the workshop, and so does the original. Its cover is rebuilt like a live picture, without what the camera wrote beside it.

**No room left.** The film waits in the workshop, the workspace says so, and the Bridge asks again every fifteen minutes. Others that are small enough do not wait behind it.

**Deleted in the workspace** is final there: the film is not brought up again, the space is given back, and the workshop's original is not touched. **Deleted in the workshop** before it left, permission withdrawn, printer or Bridge removed: the record stays and says why the film will not come.

A film waiting to come has a line in `workshop.films_to_come`; the table of the timelapses itself is the engine's.

## Camera settings and failure watch

**Which camera it is stays in the workshop**: address, device, rotation and picture rate are neither sent nor accepted. An administrator sets, from the browser, how it is *used*: how timelapses are made (permission `timelapses`) and how the failure watch works (permission `failure_watch`). The Bridge writes them in its own database and tells them back, so what the workshop says wins.

**The checks are the engine's**, made in the workshop with or without the Internet; nothing ever pauses a printer on its own. Each leaves as a verdict in the journal (a hundred at most wait for the connection). Only the one that raises an alert takes its picture, turned upright, 640 pixels and 120 KB at most, rebuilt without what the camera wrote beside it. In the workspace:

- The alert becomes a notification and starts the automations that wait for it, once, however many times it is told. One that a cut delayed by more than fifteen minutes is written down without being announced.
- Its picture stays behind the permission to see the cameras. Unlike on the desktop it is **not** added to the print, which everyone in the workspace can read. No room left: the alert is kept without its picture.
- "False alarm" is sent to the workshop, and one said there arrives here.
- The last hundred checks without an alert are kept for each printer; alerts stay until the printer is deleted.

**The opinion of an AI** sends pictures of the workshop to a provider and may cost money: it is switched on in the workshop only. From the browser it can be switched off, and neither switched on nor asked for.

## Slicing

The page, the settings, the presets, the list of slicings and what follows (layers, statistics, the way to the queue) are the engine's (`printos/slicing`). Only OrcaSlicer itself runs elsewhere: on a computer of the workshop whose Bridge allows computations (`computing`, off by default).

1. **What the slicer offers.** The service asks the Bridge which version is installed, its printers, its presets and its list of settings (`computing.py`). The answer is kept while that Bridge is connected, and asked for again when the slicer changes. The presets saved in the workspace are checked against that list. Without such a computer, the page says what to do and past slicings stay readable.
2. **The order** (`work.start`) names the models by size and SHA-256 and gives the presets with their values. No path, no command, no option of the program's command line: the Bridge writes the files and calls the engine's own adapter, as the desktop does. The settings that would run a program or send the result to a network address are refused by the service, then again by the Bridge.
3. **The Bridge** fetches the models over HTTPS, checks them, slices one job at a time, tells how far it is, then sends the results in pieces of 4 MB that resume after a cut. Every request is signed for that work, that step and that content.
4. **The service** accepts only the names a slicing produces, each with its own limit of size, compares the hashes, then writes the files, the result and the end of the work in one transaction, within the storage limit.

A work survives a lost connection, a restart of the service and one of the Bridge (it starts again from the models). It ends with an error if its Bridge is removed or has not brought it within a day. Cancelling stops OrcaSlicer in the workshop; an outcome that arrives after that is refused. Twenty at most wait in a workspace.

The models of a slicing leave the service for the workshop and its results come back: they are the person's own library. Nothing else of the computer is read, and the presets of its OrcaSlicer are not sent (the import of a workshop brings those of PRINT OS).

## Simulation

The panel, the values, the report and the tools of the assistant are the engine's; what computes is gmsh and CalculiX on a computer of the workshop whose Bridge allows computations: the same permission as slicing, and possibly another computer when only that one has CalculiX. It is a second kind of [work](#slicing) (`works.py`): same order by size and SHA-256, same signatures, same resumption, same end.

- **The order** holds one part and the values of the case (material, faces, force, element size), each within bounds; no path and no option of a program. A simulation does not wait for a slicing under way on that computer.
- **What comes back** is numbers only: the figures of the result, and the coloured surface in a compact binary form (`simulation/field.py`, 150 000 triangles at most) that the service checks, then writes the way the page reads it. The text of the assumptions is the service's own.
- **Kept with the part.** A run belongs to the model it was made for, and goes with it. One made for a file sent to the assistant is as private as that file: the other members see neither the run nor the name of the file. Runs count in the storage limit and travel in the exports.
- `printos/simulation/runs.py` is what the pages and the assistant ask, wherever they run: this computer's own programs on the desktop (`Here`), the workshop's in the service (`printos_cloud/simulations.py`).

## AI assistant

The conversation loop, the tools, the skills and the confirmation cards are the engine's (`printos/assistant`), the same as on the desktop. The engine asks one object what holds where it runs (`assistant/rules.py`); the service installs its own (`printos_cloud/assistant.py`).

- **Whose account.** Each workspace uses its own account at Anthropic, OpenAI or a server with a compatible API, at its own expense. The key is typed by an administrator, encrypted, used by the service and never shown again (`vault.py`). It was given for one server: changing the type or the address of a provider forgets it.
- **Or the workshop's own models.** A provider of the type *models of a computer of the workshop* has neither address nor key. The question goes to the first connected computer, by name, that lends its models, has the one chosen and is not busy (`printos_cloud/workshop_models.py`, `printos/bridge/ai.py`). The cloud names a model; the Bridge alone knows which server runs it, among those with a compatible API set *in the workshop* (Settings › AI of the application, or `printos-bridge ai`): Ollama, LM Studio, vLLM. The person's own accounts at Anthropic and OpenAI are never lent. The Bridge fetches the question and brings the answer by signed requests, so a conversation with its pictures (24 MB at most) does not hold up the link that carries the state of the printers; ten minutes at most, three questions at once per computer. Neither is written on that computer by PRINT OS. The library that speaks to the provider is the usual one, on a transport that goes through the Bridge: the loop, the tools, the confirmations and the counters do not know the difference.
- **Private conversations.** A conversation belongs to one person. The other members do not see it, administrators included; the database says so (a second policy on top of the workspace's), so the search, the exports and the attachments follow. The *memory* is the workshop's: everyone who has the assistant reads and corrects it. A member who leaves, or an account that is deleted, takes its conversations with it.
- **What it can do.** A tool asks for the module and the permission of the page that does the same thing (`TOOLS`); a test refuses a tool of the engine that has no line there. The role is read again at each step and when an action is accepted. Slicing and simulation go through the Bridge like their pages. A tool of a module that is not served is not offered, and the model is told so (there is none left today).
- **What changes something** is asked for first, on the same card as the desktop. A command to a machine then takes the same way as the button of its page: the Bridge has the last word. An accepted action is noted before it runs, so a service that stops in the middle never does it twice: it says that the result is unknown.
- **In the background.** A question returns at once and the answer is written by a thread, step by step; pages are told *that* a conversation changed, never what it says, and read it again. The page can be closed. One answer at a time per conversation, three per workspace, thirty-two in all. When the service stops, an answer ends at its current step and the page says that it was interrupted.
- **How much.** The plan limits the messages of a month (`assistant_messages`), counted before the answer. An administrator may add a ceiling of tokens per month, checked before each request to the model, which can pass it by one request. The settings page shows what each person used, not what about. The history kept for the model and the attachments (10 MB each) count in the storage limit.

## Cloud or workshop?

| Work | Where | Why |
|---|---|---|
| Printer protocols, cameras | Bridge | Only reachable there; must go on without the Internet |
| Slicing (OrcaSlicer) | Bridge | Already installed there, uses the person's presets; no compute cost; the file is needed next to the printer anyway |
| Simulation (gmsh, CalculiX) | Bridge; cloud workers only if there is demand | Minutes of processor and gigabytes of memory per run: would have to be paid by a plan |
| Mesh analysis and repair | Cloud worker for small files, Bridge for large ones | Seconds of processor; needed from the browser |
| Thumbnails, reports, statistics, costs | Cloud | Light, useful everywhere |
| Timelapse encoding | Bridge | Raw pictures are there; only the finished film travels |
| AI calls | Cloud; Bridge for the models of the workshop's own computers | The key belongs to the workspace. A model that runs at home can only be reached there, and nothing goes to a provider |

A model leaves the workshop only if someone puts it in the workspace's library, or if the workshop allows its own library to be copied there.

## The desktop application

It goes on working alone, without an account. As it contains the engine, it can also **be the Bridge** (`bridge/service.py`): Settings › General › PRINT OS Cloud, an option that is off until a code is accepted there. Before that, no file is created, no thread runs and nothing is sent.

- The same `BridgeLink` as the standalone program, on the engine already running: one monitor, one database, one connection to each printer. If the link fails, the application goes on.
- The desktop database stays the reference for its own printers. The cloud receives their state, the print under way and those that start after the association; earlier history comes with [an import](#moving-a-desktop-database-to-a-workspace).
- The association belongs to the computer: it is not part of a backup, and restoring one does not change it.
- It is managed on the computer only: a phone linked to the application is refused (`COMPUTER_ONLY` in `main.py`).

### The Bridge on its own

For a workshop computer without the application (a Raspberry Pi, for instance): the same engine and the same link, packaged as `printos-bridge`, with its own folder and its own entries in the system's keyring.

- Opened without a command, it asks: the address and the code, the printers of the network to follow, what the workspace may do (all refused but the search for printers; what can heat or move a machine, or film people, is confirmed with its warning), and whether to start with the computer. Opened again, it starts from what is set. Each step is also a command.
- **Starting with the computer** (`bridge/autostart.py`) is registered for its user, without administrator rights: the `Run` key of Windows, a LaunchAgent on macOS, a systemd user service on Linux, which starts it again if it falls. On Linux it waits for its user to sign in, unless `loginctl enable-linger` was run: the program says so. Only a person at that computer can ask for it.
- In the background it has no window, and writes `logs/bridge.log` in its folder (3 MB at most). A second one on the same folder ends at once.
- `printers add`, `printers code`, `allow` and `stop` act on the one that runs, without starting it again.

Tried packaged on Linux: at a terminal and against the real service, and under a real systemd (killed, stopped, machine restarted). **Not tried yet**: Windows (the workflow does it) and macOS (its file is checked, nothing more). It is not part of the releases.

## Moving a desktop database to a workspace

The desktop **prepares a file**, a person carries it to the browser, the service checks it, shows what it brings, and imports it once confirmed. The desktop database is only read, and nothing leaves the computer without that file being chosen by hand.

**Why a file of its own rather than a backup.** A backup holds the printers' addresses and access codes, which must not leave the workshop, and would make the service open a SQLite file written by someone else. `printos/modules/transfer.py` writes compressed JSON instead, with only what the service can show: printers, materials and stock movements, consumables, profiles, prints, machine logs, maintenance, post-processing, slicing presets with the machines and materials they were chosen for, cost settings. Its list of tables says which columns stay on the computer (connection, camera, serial number, what the machine reported, local file) and which columns point to another row; `test_every_link_between_rows_is_known` compares it with the real schema, so a column added later cannot be forgotten.

**What stays**, counted and shown before confirming: models, photos and the assistant's notes (the file holds records only: [the Bridge copies them afterwards](#models-photos-and-the-assistants-notes)), timelapses, queue, automations (they may name a server of the workshop's network; a workspace starts with its own), conversations, slicings, and prints under way, which the Bridge will report when they end. Changes of state of the machines ("idle → printing") are left out.

**On the service** (`printos_cloud/importer.py`):

1. Size limited before and after decompression; every value checked against the type of its column; unknown tables and columns refused; links are only followed inside the file.
2. **The check is the import itself, cancelled at the end.** What it announces is what will happen, including the plan's limit on printers. The confirmation carries the digest of the file that was checked.
3. One transaction. Rows get new numbers, because numbers are shared by all workspaces, and every link is rewritten (print of a stock movement, print of a log line, the number quoted in the reason of a movement).
4. A slicing preset holds only settings a workspace may have (no address of a machine, no program to run). One that is already there is not doubled; a different one of the same name is renamed.
5. Rows and totals (stock, movements, print durations, machine hours) are read again before validating; any difference cancels everything.

**With a Bridge.** The table `local_rows` remembers which local record (number and creation date, as in the Bridge's messages) each row comes from, whoever brought it. So the order does not matter:

- Bridge first: the import *completes* its printers and prints. What was filled in here is kept, hours and stock are not counted twice, and a maintenance task created here does not become due because of a past now known.
- Import first: the Bridge attaches to the imported printers and prints.
- A Bridge revoked then associated again finds its printers where they were.

An import and a Bridge's reports wait for each other (advisory lock per workspace), or each could create the same row.

**Limits.** The same computer is imported once per workspace: this is a move, not a synchronisation. Later prints come through the Bridge; later changes to stock or notes on the computer do not. A file of 20,000 prints is under 1 MB and takes about 6 seconds.

### Models, photos and the assistant's notes

Gigabytes do not travel in a file carried by hand. The Bridge of that computer copies them (`printos/bridge/library.py`, `printos_cloud/copies.py`), under a permission of its own, off by default. An administrator of the workspace asks for it from Settings and chooses what: models, photos, notes. The notes are not ticked, because every member who uses the assistant will read them.

- The Bridge lists what it has, then **offers one thing at a time**: what it is, its size, its digest. The service answers that it already has it, that it does not want it, or how much of it it holds. The rest is sent in pieces of 4 MB, the whole is checked against the digest, and only then is there a model or a photo in the workspace.
- **Cut, switched off, restarted**: the list and the place reached are on the Bridge's disk; what arrived of a file is on the service's. The copy goes on from there by itself, waiting longer and longer when the service does not answer. Without news for seven days, it is closed.
- **Nothing twice**: `local_rows` again. A second copy brings only what is new, and what was deleted in the workspace is not brought back. A model of the same content as one already there is attached to it.
- **Photos go with their print**, so the workshop's file comes first: a photo whose print is not in the workspace is left, and counted. They are drawn again upright, at most 2,560 pixels, without what the camera wrote in them (date, place, model of the phone).
- **What stays is said, with the reason**: file missing, over 256 MB, picture that cannot be read, sending that failed three times.
- The storage limit and the modules of the plan apply to each thing. When there is no room left, the copy ends and says so; asked again after making room, it goes on.
- On the computer, nothing is changed or deleted, and the permission withdrawn stops the copy at once.

Models received this way are analysed when someone asks, like the others.

## Analysis, repair and reports

The geometry is the engine's (`printos/mesh`). On the desktop it is computed in the application; the service has each file done by **a process of its own** (`printos/mesh/worker.py`, started by `printos_cloud/compute.py`): these files come from people, and a damaged or enormous one must cost a failed analysis, not the service.

- The process receives a path and options. Its environment is empty: no password, no key. It has a limit of memory (`PRINTOS_CLOUD_COMPUTE_MEMORY_MB`, 3 GB) and of time (five minutes), and is killed on cancellation or when the service stops.
- **Turns**: one at a time per workspace, two in all (`PRINTOS_CLOUD_COMPUTE_AT_ONCE`), each workspace in turn, so a long list delays its own workspace only. The assistant takes the same turns.
- What the viewer draws over a model is kept with it, counts in the storage limit, and goes with it; for a file sent to the assistant, it is as private as the conversation.
- **Reports** are pages kept 90 days, listed from the Automations page.

A computation is not resumed when the service restarts: it is asked for again.

## Automations

The scenarios, their triggers, conditions and texts are the engine's (`printos/modules/automation.py`), the same as on the desktop. The service adds an object to that engine (`printos_cloud/automations.py`) that says which actions and events exist there, and sends what must leave it.

- **Events** come from the workspace (stock, prints, maintenance, post-processing) and from the workshop through the Bridge. What a connection cut delays by more than fifteen minutes goes to the history without raising an alert. Two events are the service's own: a Bridge away for ten minutes, told once, and its return.
- **Hours** are those of the workspace's time zone. A scenario runs every five minutes at most.
- **Sending** is separate from running. A run writes its messages in its own transaction (`cloud.outgoing`); workers send them, try again after one minute, ten minutes and one hour, then give up and say so. Until then the run is shown as "being sent". A service stopped on the way sends again: a webhook can arrive twice, with the same `X-PrintOS-Delivery` number. What was sent is not kept, only that it was.
- **Fairness**: one message of a kind at a time per workspace, and workers of their own for e-mails, so a slow server chosen by one workspace delays neither the mail nor, short of many of them at once, the webhooks of the others.
- **E-mails** go to members of the workspace only, never to an address typed in a scenario; to a confirmed address, unless the person refused them; both checked again when the message leaves. Refusing takes one click and no session, from the page the e-mail links to or from the button of the mailbox itself (`List-Unsubscribe-Post`, RFC 8058): the address holds a random key for that person and that workspace, which can do nothing else. Opening it is not enough, since programs that check links open them. It is undone in Settings › Workspace. The reports made by the same scenario are attached.
- **Webhooks** receive the JSON the desktop sends. Where they may go: [security](security.md).
- **Changing** a scenario is for administrators, since it writes to people and to other servers. The other members see it, without the full address of its webhooks, which is often a key by itself.
- **Kept**: runs, messages and reports for 90 days; reports count in the storage limit. Per workspace: 100 scenarios, 200 e-mails and 2000 webhooks a day, as a protection and not as an offer.

Not offered here: the backup action, which concerns a computer (the export of a workspace is on its settings page).

### Notifications on a device

What the page Notifications shows can also reach a telephone or a browser whose page is closed, for each person, device and workspace that asked for it: all of them, or alerts and errors only. It is the standard of the browsers (Web Push), with no application to install and no other company to choose:

- The browser gives an address at its maker's push service and a key. `webpush.py` encrypts each message for that browser alone (RFC 8291) and signs it with the key of this service (RFC 8292, `PRINTOS_CLOUD_PUSH_KEY`): the maker sees that something is sent, when and how long, not what. Without that key, nothing is offered.
- A trigger of the database writes one waiting line per device in the transaction of the notification, whatever wrote it. Workers (`push.py`) send them, one at a time per workspace, up to four times in 25 minutes; the line goes as soon as it is sent. After an hour it is no news any more.
- A device belongs to a **session**: signed out, password changed, removed from the workspace, it gets nothing more, not even what was waiting. Someone else who asks from the same browser takes its address over. A browser that withdrew its permission is forgotten (404, 410).
- The address comes from the person, so it goes through the guard of the webhooks: public servers only, checked when it is given and at each call.
- `sw.js` (`frontend/src/cloud/`) is all that stays awake in the browser: it shows the message, and a click opens the workspace, then the page concerned (`#/open/<workspace>/<notification>`). It stores nothing and answers no request in place of the server. When the page opens, an address that the browser changed is told again.
- On an iPhone or an iPad, Safari only allows this to a site put on the home screen; the page says so.

Tried with the whole Chromium, the maker's service being played by the test, which opens the messages with code of its own. **Not tried**: the services of Google, Mozilla, Apple and Microsoft, a real telephone, and a click made by a person on a notification while the page is closed.

## More than one instance

The service runs as **one process for now**. The state of the links, the queue of live messages and the timers' scheduler live in its memory. What must survive a restart is in the database, and Bridges reconnect by themselves, so a restart costs a few seconds of live display.

To run several: `LISTEN/NOTIFY` for live messages, a row saying which instance holds each Bridge and forwarding of commands to it, an advisory lock for the scheduler, and a data folder they share (or an object store). The interfaces concerned are `Hub` (`bridges.py`), `core/events.py` and `Scheduler`; the workers that send messages already share them through the database. Not worth doing before one process is no longer enough, or before uninterrupted updates are needed.

## Files

Models, their pictures, the photos of prints and the sliced files of the queue. The engine asks one object for its files (`printos/core/files.py`: put, delete, open, send), by names such as `files/ab/ab12….stl` or `photos/12/….jpg`. On the desktop this is the usual data folder, unchanged. In the service it is `printos_cloud/storage.py`:

- **One folder per workspace**, under `PRINTOS_CLOUD_DATA_DIR/workspaces/<id>/`. Models are named by their SHA-256 *within* the workspace, so the same file sent twice is stored once there; never across workspaces, which would tell someone that a file exists elsewhere.
- **One row per file** in `workshop.files`, written in the transaction that writes the record. Their total is what the plan limits: two simultaneous uploads cannot go past it together, and a replaced picture counts for its difference only.
- **Deleting** a row notes its content in a list, by a database trigger, a whole workspace included. The content is removed right after, under the workspace's lock and only if nothing needs it again. A service stopped in between finishes when it starts again, or at the hourly pass. A write that is cancelled removes its content too.
- **Sliced files** are kept while their part is in the queue, and removed with it. Their SHA-256 is computed on arrival and kept with the row.
- **Receiving**: 256 MB at most for a model, 1 GB for a sliced file, 25 MB for a photo, checked on the announced size and again while receiving; someone who may only look is refused before the file is received; four uploads at once per workspace. The space left in the plan is checked once the file is there.
- **Sending back**: always through the service, after the same checks as any other request. No public or signed link.
- **Photos** are redrawn by the browser before they leave: 2560 pixels at most, without the place, date and device a phone writes in them. Other programs using the API must do it themselves: the service stores what it receives.
- **Export**: a ZIP written while it is downloaded, with the original names and `files.json`, which lists every file and says if one is missing.

**Where the contents are**: in that folder (`Disk`), or in an S3-compatible bucket (`Bucket`, `printos_cloud/buckets.py`) when `PRINTOS_CLOUD_S3_URL` is set, with the same names below `<id>/`. The requests are signed by hand (Signature Version 4) over the HTTP client already there: put, get, head, delete, copy and list are all that is used, by path, so that any such store fits. The bucket stays private: the service reads an object and passes it on, in part when the browser asks (films). A store that does not answer is asked three times, then the person is told that files are unavailable for the moment (503) and nothing is half done; a deletion made meanwhile is finished later. The service refuses to start on a bucket it cannot read. `data_dir` then only holds what is being received. The whole suite is run both ways (`PRINTOS_CLOUD_TEST_S3`), on a real server: Garage and VersityGW; SeaweedFS for the store alone.

**To operate it**: [backups](operations.md#backups) take the data folder together with the database. Let the HTTPS proxy accept bodies of 1 GB (sliced files) and answers that take long to download (`/api/bridge/prints/`).
