# Changelog

The Windows installers of each version are attached to the [Releases](../../releases) page.
Numbering: `major.minor.patch` — a new feature raises the minor number, a fix alone the patch number.

## Unreleased

- **PRINT OS Cloud, contracts** (in development): where subscriptions are sold, one can be ended in three steps from any page, signed in or not, and a purchase given up during the first 14 days is refunded in full. Each request is acknowledged by e-mail, and counts even if Stripe does not answer. A yearly renewal is announced two months before.
- **PRINT OS Cloud, members** (in development): the owner of an organisation can rename it, name other owners, administrators or someone for the invoices, hand it over, and require two-factor authentication. Whoever has not turned it on finds its workspaces closed until they do, and is told by e-mail.
- **PRINT OS Cloud**: when a webhook or an AI provider has several addresses and the first does not answer, the next one is tried.

## 1.10.0 — 2026-12-29

- **Phone access**: a paired phone can no longer change what this computer runs or where its keys go (slicer and CalculiX paths, AI providers and keys), nor restore, import, download or delete backups. Those pages are read-only there. Restoring a backup keeps the computer's current phone-access setting. If the port is busy at startup, PRINT OS tries again by itself.
- **Prints that end while PRINT OS is closed** are closed at the next start, from the printer's own report or history (Moonraker). When the machine cannot say, the record is marked to check and a notification asks you to confirm.
- **A print never seen on the machine** (stopped within a few seconds, or a start the machine ignored) no longer holds the queue and the printer for good: after three minutes without activity it is closed from the machine's history, or marked to check with a notification.
- **Launches**: a transfer can be cancelled at any time from the queue, also while it waits its turn; a printer that does not answer no longer leaves a stray record; a print announced in the queue is linked to it however late you start it; the queue stays usable while a printer is slow to answer.
- **Print queue**: "Split off a copy" makes an entry of its own, to print the same part on two machines at once. An entry with no copy left can no longer be launched.
- **Automatic starts**: a print noted at the very same instant as the plate was confirmed now blocks the start too (Windows' clock could make the two times equal); one start per queue entry; deleting a printer cancels its programmed start; you are told when changing a connection turns automatic mode off.
- **AI assistant**: an approved action can no longer run twice, even if PRINT OS stops in the middle; one answer at a time per conversation; it can place a print at a date and on a machine in the plan, after confirmation. The page follows each step, sees at once a provider set meanwhile, and shows the provider that will really answer. Deleting a conversation deletes the files sent in it. On a phone, the list of conversations is now reachable.
- **macOS and Linux**: after a mechanical simulation, a page closed at the wrong moment could end PRINT OS, and it no longer stopped cleanly. Fixed.
- **Tailscale**: the date the computer's sign-in expires is shown, with a reminder a week before.
- Opening PRINT OS twice shows the window already open. Large backups are imported without freezing the app. Clearer messages for empty or invalid values. Low-stock alerts are no longer sent when stock goes up. Phone layout of the AI settings fixed.
- A printer's state is always shown in your language (some machines showed their raw state, such as "printing").
- **Slicing**: when the answers came back in an unlucky order, the machine preset stayed empty after choosing a printer and nothing filled it. The proposed presets now wait for the remembered ones, and a late answer no longer replaces a preset chosen by hand.
- **Klipper printers (Moonraker)**, seen on a real Neptune 4: the search for printers offered the same machine twice, once as OctoPrint, which Moonraker imitates. An address pasted from the browser (`http://192.168.1.45/#/`, or without `http://`) is now cleaned: with the former one, a printer already added was offered again and the address of its camera could be wrong. Printers already saved need no change.
- **Klipper printers, slow answers**: Klipper answers an order once its own macro is over, which can take longer than PRINT OS waited (a real Neptune 4 started 19 seconds after it had received the file). The print was announced as failed and its part went back to the queue while the machine was printing it; a resume that had worked was shown as unreachable. PRINT OS now looks at what the machine does before saying so.
- **PRINT OS Cloud** (in development): the application can be linked to a PRINT OS Cloud server that you run yourself, to follow the workshop from a browser: Settings › General › PRINT OS Cloud. Off by default; without it nothing is sent. The same card prepares a file to bring the workshop (printers, stock, prints, maintenance) into a workspace, without addresses, codes, models or pictures. A separate permission, off by default, lets members of the workspace send a sliced file from the browser and start it on a free machine. Another one, off by default too, lets them watch the printers' cameras: pictures leave the workshop only while someone watches, are not recorded, and the same card says which camera is being watched. A third, off by default, lets them start and set timelapses and keeps the finished films in the workspace, where they count in the storage limit; what was filmed before stays in the workshop, and so does every original. Another, off by default, lets them set the camera's failure watch and receive its alerts with their picture; the AI opinion can only be switched on in the workshop. Two more, off by default, open the machine page (moves, temperatures, calibrations, macros and emergency stop, without a G-code console; what is heated from afar switches off after 30 minutes without a print) and the files kept on the printers. Automations run there too, with e-mails to the members of the workspace. Models are analysed and repaired there. Slicing too, by the OrcaSlicer of a computer of the workshop that allows it (one more permission, off by default): same presets and settings page, coloured layers, and the sliced file straight into the queue; the import of a workshop brings its slicing presets. The strength of a part is simulated the same way, by the gmsh and CalculiX of that computer. The AI assistant works there as well, with the workspace's own key at its provider, conversations that only their author sees, and the same confirmation before any change. No public service is open. See [the architecture](docs/saas/architecture.md).
- **PRINT OS Cloud, library** (in development): the 3D models, the photos of the prints and the assistant's notes of a computer can be copied into a workspace by the application itself. One more permission, off by default. Nothing is doubled, nothing changes on the computer, an interrupted copy goes on by itself, and the date and place written in the photos do not leave.
- **PRINT OS Cloud, accounts** (in development): two-factor authentication with an application on the phone and recovery codes, change of e-mail address that its owner can undo from the former one, passwords found in public leaks refused.
- **PRINT OS Cloud, subscriptions** (in development): whoever runs a server can offer paid plans through Stripe, in test mode only for now: payment, invoices and cancellation on Stripe's own pages. Nothing is sold unless it is set up, and no price is decided.
- **PRINT OS Bridge on its own** (in development): for a workshop computer without the application. It asks its questions when it is opened, then starts with the computer, without a window.
- **PRINT OS Cloud, notifications** (in development): a telephone or a browser can be told of what happens in the workshop with PRINT OS closed, all of it or alerts only. Encrypted for that device, and over when you sign out.
- **PRINT OS Cloud, AI models of the workshop** (in development): the assistant of a workspace can be answered by the Ollama or LM Studio of a computer of the workshop, without any provider. One more permission, off by default; your own Anthropic and OpenAI accounts are never used for it.
- **PRINT OS Cloud, e-mails** (in development): the e-mails of the automations can be refused in one click, from the mailbox itself, without signing in.
- **PRINT OS Cloud, files** (in development): whoever runs a server can keep the files in an S3-compatible bucket instead of its disk, backups and restore included.
- **PRINT OS Cloud, welcome page** (in development): a visitor sees what the service does and how a workshop is connected, with the links of whoever runs the server (program to download, terms, privacy, contact). A sample workshop with simulated printers can be started in one command, to look at it: `docs/development.md`.
- **PRINT OS Cloud, a first server** (in development): one command writes the settings with passwords and keys drawn at random; another file adds HTTPS and a backup every night. See `docs/saas/operations.md`.
- **PRINT OS Cloud, stronger against abuse** (in development): attempts are counted properly by IPv6, nobody can lock you out of your account by failing on purpose, one account cannot take all the connections of a server nor multiply the free plan.
- **Library and search**: a model that came without a picture gets one when the library is opened; prints of the same name show their result, their printer and their date in the search results. On a phone, tables, choices and notifications are no longer cut.
- **PRINT OS Cloud, operations** (in development): encrypted backups and their restore, health and measures for a monitoring tool, old logs deleted, half the processor time for the same workshops. A Bridge tells again what a restored service has lost, and a workshop with more than 60 printers at work is no longer disconnected. See `docs/saas/operations.md`.
- **Simulation**: the simulations already made for a part are listed under it, to open again or delete. Some simple parts with a corner at the origin were refused with "gmsh cannot rebuild the surface": fixed. A mesh far too fine is refused at once instead of filling the memory.
- **Automations**: "Test now" says when a scenario failed, and why; the status in a report is written in your language; two reports made in the same second no longer overwrite each other.
- **Timelapses**: the still picture of a film is turned like the film itself when the camera is mounted sideways or upside down.
- **Failure watch**: pictures of a camera mounted sideways or upside down are now upright, also for the AI opinion. An alert of an earlier print no longer shows on the one under way. Filming at each layer is offered for every printer that tells its layer (Bambu Lab included).
- **Live camera**: when the stream stops for good, the page says so and offers "Try again" (it kept showing the last picture). Durations just under a full hour are written correctly ("2 h 00", not "1 h 60").
- **Files of a printer**: a machine that does not give access to its files now says so (the page kept loading).
- **3D library**: a model added from the 3D Studio, or its picture, now shows at once in a library already open. Pictures no longer cut the bottom of compact parts. Two files of the same name sent at the same moment could end up with each other's content: fixed.
- Updated Go (Tailscale helper), Vite, serde_json, url and cookie (security fixes).

## 1.9.1 — 2026-12-19

Windows installers only.

**Before scheduling a print after upgrading**, cancel any older scheduled starts, check the plate and schedule the job again with the local sliced file attached. Files stored only on the printer can still be started manually.

- Fixed a Windows startup failure when the packaged engine configures logging without a console.
- Scheduled starts are tied to the printer and local file contents. Cancel before editing. Automated starts require a fresh upload and a second check before the start command. The UI distinguishes a request from a confirmed start.
- Restoring a backup discards all start permissions. Cancelling a fully automatic start returns that machine to manual.
- Print corrections reconcile stock, machine hours and costs. Failed stock writes roll back the print change. Replacing or detaching a sliced file clears outdated G-code timing while preserving manual estimates.
- Separate frontend bundles for the plan, queue and post-processing pages. Added workshop regression tests and an end-to-end Chrome check in the Windows workflow.

## 1.9.0 — 2026-12-01

Windows installers only.

- **Edit the workshop plan with the mouse**: drag a print in the calendar to another time or another machine (snaps to the quarter hour, a label shows where it lands, incompatible machines are greyed out). It stays where you drop it, marked with a pin, and the rest of the plan is arranged around it; launch reminders follow. A pinned print is moved later only if the machine cannot start it then, and a warning tells you when you will not be there. Double-click a pinned print (or "Release" in "Placed by hand") to give it back to the automatic plan. Works with a finger on a phone or tablet too.
- **Phone and tablet** (Settings › General › Phone, off by default): PRINT OS can share its interface on the local network. Scan the QR code with the phone and its browser runs the whole workshop — machines, queue, plan, camera, assistant —, and it can be added to the home screen as an app. The phone stays paired with its own access key until "Revoke devices"; the computer must stay on with PRINT OS open. Windows asks once to allow the app through the firewall: accept for private networks.
- **From anywhere** (same card, off by default): Tailscale is built in. Sign in once from PRINT OS (free Google, Microsoft, Apple or GitHub account), install the Tailscale app on the phone with the same account, scan the QR code: PRINT OS opens over 4G/5G or any Wi-Fi. Nothing to install on the computer; only your own devices can reach it, nothing is published on the internet. With HTTPS certificates turned on in the Tailscale console, the address is `https://` and the Android app opens full screen.

## 1.8.4 — 2026-11-30

Windows installers only.

- **Violet main colour**: choosing violet kept the blue colours since 1.8.3 (a stray brace in the stylesheet dropped that rule); a test now checks the stylesheet's braces.
- **AI assistant and the week's schedule**: the assistant reads the planning settings (hours of presence per day, absences, preparation, dripping and accepted wait) with the plan, and, when asked, changes them, changes queue items (printer, quantity, urgency, due date, duration, notes), reorders or removes them, and applies the plan. Each change shows a confirmation card first; it never launches a print.
- **Resin dripping time** (Workshop plan › settings, 60 min by default, 0 = none): a finished resin part stays on the printer to drip before it is removed; the plan puts the removal reminder and the next print after it, and the accepted wait counts from the end of it.

## 1.8.3 — 2026-11-30

Windows installers only.

- **Glass effect**: *Strong* showed opaque cards on Windows when the system's transparency effects are off (Settings › Personalisation › Colours); the choice made in PRINT OS now wins. The dark glass is also a little clearer.

## 1.8.2 — 2026-11-30

Windows installers only.

- **Printers**: editing any printer failed with "camera: Extra inputs are not permitted" (since 1.0.0); the form now sends only the fields it edits.
- **Main colour** (Settings › General): blue (the logo's), violet, pink, red, orange, green or teal. Buttons, selections, gradients, the background tint, the logo of the menu and the build volume of the 3D views take that colour, in the light and dark themes. Applied at once.
- **Glass effect** (Settings › General): *None* (opaque panels), *Light* (as before: translucent sidebar and top bar) or *Strong* ("liquid glass": cards, dialogs, menus and notifications translucent and blurred, with a light edge and a shine, over a more vivid background). Applied at once; panels stay opaque when the system asks to reduce transparency.
- **Printer icon**: the printers' icon (Workshop menu, dashboard, queue) is now a 3D printer; the previous one looked like the former app logo.
- **Windows taskbar**: the `.exe` installer now writes the pinned taskbar shortcut again and asks Windows to reload its icons, so the new logo replaces the former one after an update.

## 1.8.1 — 2026-11-29

Fixes; Windows installers only.

- **G-code preview**: G-code sliced for Bambu Lab printers (comments `; FEATURE:` and `; CHANGE_LAYER`) and by Cura (`;LAYER:`) now shows its features and layers in colour; before, it showed as a grey model. A new **By layer** mode colours each layer by height, with a legend. The camera now frames the part and leaves out purge lines and the prime tower. Previews built by an older version are rebuilt.
- **3D views**: zooming with the mouse wheel moved the camera without redrawing the view (visible in the G-code preview after slicing); the view now redraws on every camera change.
- **Windows**: the engine (`printos-backend.exe`) now carries the app logo instead of the default Python icon.
  If the taskbar still shows the former icon after the update, Windows is using its icon cache: unpin PRINT OS, run `ie4uinit.exe -show` (Win + R), then pin it again.

## 1.8.0 — 2026-11-29

This release ships the **Windows** installers only; the macOS and Linux builds are ready in the code and will be published later.

### New look
- New logo: a P whose bowl is a drop of resin, in a blue gradient (light at the top, dense at the bottom). It is the app icon on Windows, macOS and Linux, the favicon and the mark in the sidebar.
- The interface follows the logo: cooler greys, a blue-indigo accent, a soft gradient behind the pages (light and dark themes), translucent sidebar and top bar, primary buttons and progress bars in the logo's gradient, an accent bar on the current page in the menu.
- Small animations: buttons change colour smoothly, press in slightly when clicked, the main buttons lift by one pixel on hover; menu, tabs, dialogs and notifications appear with a short fade. All of them are turned off when the system asks to reduce motion.

### macOS and Linux
- PRINT OS can now be built for **macOS** (`.dmg`, Apple Silicon and Intel) and **Linux** (`.AppImage` for most distributions, `.deb` for Debian / Ubuntu); their installers are not published with this release. See [docs/install.md](docs/install.md) for the first launch: the Mac app is not signed with an Apple Developer account, so macOS asks to allow it once.
- Tools installed with Homebrew, in `~/.local/bin` or through Flatpak (OrcaSlicer, CalculiX, FFmpeg) are found even when the app is started from the Finder or a desktop menu.
- Webcams on macOS are listed and opened through AVFoundation.
- Paths, examples and keychain texts in Settings follow the computer's system.

### AI assistant: much stronger specialised skills
- The 8 skills are rewritten as working methods: which tools to call first, symptom → probable causes → test tables (resin, FDM, photos), answer formats, and what must never be guessed.
- 6 new skills: **simulation** (preparing, running and reading a finite-element check), **maintenance**, **planning and queue**, **post-processing** (resin wash/cure timers, FDM finishing), **machines** (live state, connection checks per protocol — SDCP, OctoPrint, Moonraker, Bambu Lab, PrusaLink, USB — commands, calibration) and **design for printing** (clearances, threads, snap fits, ribs).
- Smarter selection: word stems, English and Spanish keywords, the earlier messages of the conversation, and skills of the previous turn are kept, so a follow-up such as "and at 2 s?" keeps its context. A skill loaded by the model stays active for the rest of the conversation.
- The catalogue the model reads now says when to use each skill, and the assistant is told to load a missing one before answering and to verify with a tool (slicing check, mesh analysis, cost) rather than assert.
- A user skill file can declare `description` and `related` skills (see docs/assistant.md).

### Fixes
- The theme chosen in **Settings › General** (light, dark, system) is applied at once. It was ignored once the app had remembered a theme, so the interface could stay dark.
- A truncated binary STL file is reported as truncated (faces declared / present) instead of "no triangular face".

## 1.7.6 — 2026-11-27

### 3D Studio and slicing in one place
- Slicing is now a **tab of the 3D Studio**: drop an STL, OBJ or 3MF in the 3D view (or open it from the library) and slice it from the same page. The **Slicing** menu entry is gone; old links (`#/slicing`, Library "Slice" button) open the Studio's slicing tab.
- The parts to slice are the parts of the scene. New files are added to the library when slicing starts.
- The **layer preview** is drawn in the Studio's 3D view, with a Parts / G-code preview switch.
- Opening a recent slicing job loads its parts in the scene and shows the build volume of its printer.

### Automatic launch from the workshop plan
- New **Launch** setting for each printer in the plan's Machines card. It is off by default.
- **Plate confirmed** mode: you clear the plate and program the planned print (for example in the evening). It then starts on its own at the planned time, in the night if needed, to end when you are back. The plan now uses these night starts: your presence is needed to confirm the plate, not at the launch.
- **Fully automatic** mode, for machines that clear their own plate (ejector, belt): the next planned print starts without confirmation.
- **Safety checks** before each start:
  - the printer must be online and free;
  - no other print may have run since the plate was confirmed;
  - a start more than 30 minutes late is dropped.
  If a check fails, the print does not start and you are notified. A notification 2 minutes before the start lets you cancel, and every step is in the audit log.
- **Programmed launches** card, with cancel.

### Mechanical simulation
- Smooth models that gmsh could not mesh ("Wrong topology of boundary mesh for parametrization") are now tried again with other surface rebuilds, then with the STL skin kept as is. When every attempt fails, a clear message replaces gmsh's raw error.

## 1.7.5 — 2026-11-26

### Slicing (OrcaSlicer)
- **Settings by category**, as real fields instead of names typed by hand: quality, walls, infill, speeds, accelerations, supports, adhesion, temperatures, cooling, flow and filament, retraction, special modes (about 100 OrcaSlicer settings). **Essentials** keeps the dozen settings changed most often; **All settings** adds a category list with a count of changed values, "Changed settings", a search by label or OrcaSlicer name, and "Other OrcaSlicer settings" for any other setting by name. Each field shows the preset's value in grey, highlights a change and resets on its own. Only settings the installed OrcaSlicer knows are shown, each sent to the right preset type.
- **Materials managed in PRINT OS**: the material's colour is passed to OrcaSlicer, and its print and bed temperatures too when "Use the temperatures of the material record" is ticked (default when the record has them). A value typed in the job still wins, and nothing is written into OrcaSlicer's presets.
- From the filament preset, **"Fill in the record"** copies only the empty fields of the material (type, brand, colour, diameter, density, temperatures); a value already entered is never replaced. Without a material, **"Create the material from this preset"** makes one, linked to the preset.
- A material whose type differs from the filament preset's (PETG material, PLA preset) is reported.
- The material record shows and changes its OrcaSlicer filament preset.
- The print profiles page says these profiles are not passed to OrcaSlicer.
- License: OrcaSlicer (AGPL-3.0) stays a separate program, started through its command line and not shipped with PRINT OS; docs/slicing.md lists what bundling it would require.

### Machine control in the workshop
- New **Machine control** tab on a printer, also opened from a card of the Control page:
  - moves X / Y / Z (0.1 to 50 mm), homing, motors off;
  - heaters with the machine's own limits, fans, lights;
  - calibrations (bed mesh, Z tilt, gantry levelling, bed screws, probe accuracy, PID, then SAVE_CONFIG);
  - Klipper macros with their description, a G-code console, emergency stop.
- Each protocol offers only what the machine reports:
  - **Klipper**: its configured objects and limits;
  - **OctoPrint**: its printer profile;
  - **Marlin**: its M115 capabilities;
  - **Bambu Lab**: its report fields;
  - **PrusaLink and resin printers (SDCP)**: no machine control, with the reason shown.
- Commands are checked before being sent: unknown heater, temperature above the limit, axis not homed, 100 mm at most per move. While printing, moves, calibrations, macros and the console are blocked. Long commands run in the background, and every command is in the audit log.

### Mechanical simulation: faster, reproducible
- **Accuracy levels** (fast, balanced, precise): the mesh size now comes from the wall thickness instead of 1/20 of the part. On the test bracket, the 99th-percentile stress error drops from −13 % to −3 % at the balanced level.
- **gmsh HXT mesher**: 2.6× faster.
- **Solver choice**: CalculiX's iterative solver above 100 000 nodes or when memory is short. On a 137 000-element part: 116.7 s → 40.2 s, solver memory 7.6 GB → 1.1 GB.
- **Faster reading of results**: 3.1 s → 0.9 s.
- **Reuse**: the mesh is reused when the same part is meshed again. Changing only the force magnitude or Young's modulus reuses the solved case, scaled exactly (0.05–0.12 s instead of 13–39 s, same digits).
- **Time of each step** shown with the result. The assistant can choose the accuracy level.
- **Fix: results could change from one run to the next.** CalculiX's direct solver on several threads returned different, sometimes wrong, results for the same input file: tip deflection 12.8 mm or 0.25 mm instead of 13.03 mm, with no error message. It now runs on one thread, and meshes are identical from one run to the next. Measurements in docs/simulation.md (`scripts/bench_simulation.py`).

## 1.7.4 — 2026-11-26

### Simpler interface
- **Fewer buttons, same features**: secondary actions are grouped behind a "⋯" menu (keyboard: arrows, Escape), and each row keeps its main action in sight. Buttons per page in the demo workshop: notifications 49 → 4, queue 28 → 13, automations 22 → 8, maintenance 13 → 7, dashboard 12 → 9, post-processing 9 → 6.
  - Queue: "Launch" + menu (Edit, Move up, Move down, Delete); drag-and-drop still reorders.
  - Notifications: clicking an unread notification marks it as read (blue dot); "Clear read ones" is in the menu.
  - Automations: click a scenario to edit it; "Test now" and "History" are in the menu.
  - Maintenance: "Done" + menu (Edit, Delete); the per-printer "+ Task" button stays only on the printer page (the page header already has "New task").
  - Post-processing timers: main action (Start / Pause / Resume) + menu (+1 min, −1 min, finish the step, cancel the step).
  - Slicing result: "Send to printer", "Add to queue" and one "Download" menu (G-code, 3MF project, settings used).
- Dashboard: at most 6 alerts with a link to the rest, the "Background tasks" card only when a task runs, cards no longer stretch, and every card links with the same "See all".
- Counts are written in the singular or plural ("1 model", "3 models") instead of "model(s)", in the three languages.
- Queue header shows entries and parts to print, the same count as the menu badge.

### Fixes
- **Prices used the euro sign everywhere** (stock, consumables, maintenance log) whatever the currency set in Settings › Costs: they now use that currency.
- **Print cost**: a finished print gets its cost estimated automatically with the workshop rates (marked as such; "Calculate" still recomputes with other inputs). Before, the cost column of the print history stayed empty until "Calculate" was pressed on each print.
- Built-in automations (e.g. "Print finished") were stored in the language active at first start: their names and messages now follow the chosen language, as does the print status in their notifications.
- Downloaded files whose name has accents or symbols now also carry a plain-ASCII name for clients that ignore the UTF-8 one.
- Slicing: the material values passed to OrcaSlicer are shown as "diameter 1.75 mm · density 1.24 g/cm³ · 20 per kg" instead of internal keys; the filament cost explains where its price comes from.
- Phone width: the dashboard cards, the slicing and slicer-profile pages no longer overflow the screen.
- Materials without a colour name but with a colour swatch no longer show "—" next to the swatch.
- **Slicing: wrong print preset suggested** (e.g. "@Elegoo Neptune" for an Elegoo Neptune 4, which OrcaSlicer then refused as "not compatible with this machine preset"). Suggestions now follow the printer series when the vendor files its presets by series (Neptune 4 → "@Elegoo N4"), leave out other nozzle sizes and put "Standard" first. Checked with the real OrcaSlicer 2.5.2 on 60 machine presets taken at random: the first suggestion is accepted for 54 (was 17), refused for 6 (was 34); every machine now gets a suggestion (9 had none).
- Slicing: choosing a printer or a material fills the empty presets (the print preset is the first one OrcaSlicer itself accepts), and changing the printer no longer keeps the previous printer's presets. When OrcaSlicer refuses a combination, a **"Find a compatible print preset"** button tries the next suggestions with OrcaSlicer. A line explains the difference between the material (stock, cost, diameter, density) and the filament preset (temperatures, speeds); the material's brand comes first among filament presets.

## 1.7.3 — 2026-11-26

### Performance
Measured before / after on the same machine (Linux; a 4x slower CPU emulated for the interface):
- **Start-up**: the engine is now installed as a folder instead of a single file that unpacked ~400 MB (FFmpeg, gmsh…) to a temporary folder on every start: engine ready in 0.85 s instead of 3.2 s. The interface also asks for the engine more often while it starts (every 50 ms instead of 250 ms) and sends its first requests together.
- **3D views** (3D Studio, layer preview) are drawn only when something changes instead of 60 times a second: an idle 3D Studio went from a full CPU core (software rendering) to almost nothing.
- **Database**: reads reuse a connection per thread instead of opening one (and re-reading the schema) each time: a simple read went from 0.5 ms to 0.01 ms; dashboard 33 → 12 ms, workshop plan 33 → 20 ms; one client: 7.5 → 2.9 ms per request, 8 clients at once: median 34 → 19 ms. Commits no longer wait for the disk on every write (WAL "NORMAL" mode): the database cannot be corrupted, but after a power cut or system crash the last fraction of a second of changes can be lost.
- **Interface**: each page and the 3D code are loaded when first opened, and only the dictionary of the chosen language: 261 kB of code at start instead of 1.2 MB, 15–25 % less memory, about 10–15 % less script time at start.

### Fixes
- **Tabs keep their state**: going to another tab and back no longer empties the page. Files opened in 3D Studio, forms being filled in, results and scroll position stay as they were (until the app is closed or reloaded). A hidden page pauses what only matters on screen: the camera stream is closed and reopened on return, the 3D view stops drawing, and the data is refreshed once when you come back instead of on every event.

## 1.7.2 — 2026-11-26

### New
- **Mechanical simulation: generic material profiles** (PLA, PETG, ABS, ASA, PC, nylon, TPU 95A, standard resin, tough / ABS-like resin) in the "Properties from a material" list, next to your own materials. They fill in E, ν and the strength with rounded orders of magnitude, each with its limits (layers, humidity, post-cure). They are not a datasheet: use the manufacturer's values when the result matters. The AI assistant sees them too.

## 1.7.1 — 2026-11-26

### Fixes
- Deleting a printer while its camera is being watched now ends the stream and closes the camera connection (it kept streaming the deleted printer's camera).
- Slicing jobs have their own queue: a slice waiting for another one no longer holds a worker of the shared pool, so 3D analysis, repairs, backups and transfers no longer wait behind slices.
- Damaged 3D files (truncated or lying STL, OBJ faces pointing to missing vertices, broken 3MF, NaN / infinite coordinates): a clear message instead of a raw error (`IndexError`, `BadZipFile`, `KeyError: 'world'`…); NaN / infinite coordinates are refused instead of giving a meaningless analysis. Task errors written for the user no longer start with "ValueError:".
- AI assistant: tool arguments are checked against each tool's schema before the call, and print / material records go through the same validation as the interface (a text or a list could be stored in a numeric field, e.g. the filament used). A number written as text is accepted; null for an optional argument means "not given".
- The "printer is free" notification for a queue item with several copies was partly in French in every language.
- Slicing: cancelling (or the time limit) now also stops the processes OrcaSlicer's launcher started (AppImage, wrapper script); before, the slicer could keep running in the background.
- Slicing: changing a job's printer or material no longer keeps the presets that only came from the previous one's links; clearing a preset falls back to the linked one.
- Slicing: a "/" or "\\" in a job's name no longer cuts the downloaded, sent or queued file name ("PLA 1/2" gave "2.gcode").
- **USB (Marlin) printers**: during heat-up, homing or parking the firmware only sends "busy" / temperature lines; PRINT OS took that silence for a lost link and reopened the port, which resets most boards and stops the print. The wait now continues while the board shows it is alive. A command that timed out no longer shifts every later answer by one (a running print was reported idle).
- **Editing a printer** (name, notes…) no longer reconnects it; only a connection change does.
- **Unreachable printer** (network or USB error): an explained error instead of an internal error; "pause everything" goes on with the other printers; starting a print leaves no orphan record.
- **OctoPrint**: "Resuming" and "Finishing" no longer close the running print as cancelled.
- **Moonraker job queue**: when a job starts right after another, the previous one is now closed with its real outcome instead of staying "printing".
- **Bambu Lab**: the MQTT connection is always closed when a connection attempt fails (it kept reconnecting in the background).
- **SDCP**: an error reported while paused no longer ends the print as failed; a command sent while disconnected no longer leaves a pending entry.
- Settings › Simulation with a path too long, a memory entry changed with an empty field, an attachment for a missing conversation: refused with a message instead of an internal error.

## 1.7.0 — 2026-11-23

### New
- **Slicing with OrcaSlicer**: OrcaSlicer 2.5 or later, installed separately, is run in the background (its window never opens). New **Slicing** page: parts from the library, printer and material, presets chosen from suggestions or OrcaSlicer's own list, common settings (layer height, walls, infill, supports, brim, temperatures) and any other OrcaSlicer setting, progress and cancel, results (time, filament, cost, time per feature and per layer, warnings), G-code / 3MF download, send to a printer or add to the queue. "Slice" button in the Library and 3D Studio.
- **Settings › Slicer**: OrcaSlicer path, version and presets, re-check after an update; **PRINT OS presets** (an OrcaSlicer preset + your changes) with import / export in OrcaSlicer's format and import of the presets saved in the OrcaSlicer installed on the computer. Presets can be remembered per printer and material; diameter, density and price per kg come from the material; the build volume is compared with the machine preset.
- **Layer preview**: the sliced G-code in 3D, coloured by feature, with a layer slider, "this layer only" and features that can be hidden.
- **AI assistant and slicing**: 7 new tools (state, preset search, check of a configuration without running anything, job results, and — after confirmation — slice, save a preset, add to the queue) and a "slicing" skill (reading the statistics and OrcaSlicer's error codes, prudent optimisations).

## 1.6.0 — 2026-11-23

### New
- **Every printer brand in one interface** through drivers: new **PrusaLink** (Prusa MK4 / XL / MINI / Core One), **Bambu Lab LAN** (X1 / P1 / A1, community protocol: monitoring, pause, resume, stop) and **USB / serial Marlin** (Creality Ender, Anycubic Kobra, Prusa MK3…: monitoring, start / pause / resume / abort of SD files) drivers, next to SDCP, Moonraker and OctoPrint.
- **Finding printers**: "Find printers" button — Elegoo / Chitu and Bambu Lab answer on the network, USB ports are listed, and an optional scan of the local network finds Klipper / Moonraker, OctoPrint and PrusaLink.
- **What each machine reports** — firmware, protocol version, model, features — shown on its page; firmware changes are written to its log; warning when a protocol version was not tested.
- **Plugins**: drop a Python file in the plugins folder to add another manufacturer (docs/drivers.md); Settings › Printer drivers lists every driver and how far it is checked.
- **Command palette** (Ctrl+K, `/` or the search box at the top): go to any page, run an action (send a print, add a part to the queue, start a post-processing timer, add a printer, back up now, theme, language), open any printer or send it a command, and search everything — keyboard only (↑ ↓ Enter).
- **Keyboard shortcuts**: `g` then a letter goes to a page (`g d` dashboard, `g c` machine control, `g q` queue, `g l` workshop plan…), `?` lists them all, `[` collapses the menu.
- **Machine control** page: every printer at a glance (state, progress, layer, time left, temperatures), filters, and pause / resume / stop on several printers at once (one confirmation, each printer answers on its own, everything in the audit log); "pause everything" button.
- **Menu**: can be collapsed to icons (remembered); counts for running prints and waiting parts.
- **Print queue**: reorder by drag and drop.
- **Notifications** open the print, printer, queue, timer or maintenance task they are about.

### Fixes
- Untranslated texts: copies badge in the queue, "Read" button and level names in notifications.

## 1.5.0 — 2026-11-22

### New
- **English, French and Spanish.** The whole interface (1,247 texts), the engine's messages (errors, notifications, workshop plan, maintenance, camera watch, reports — 553 texts) and the AI assistant's replies follow the chosen language. The language is picked from the operating system at first start and can be changed in Settings › General › Language. Dates, numbers and units follow the language too.

### Fixes
- Saturn 4 Ultra catalog notes brought up to date (monitoring and live camera confirmed on a real machine).

## 1.4.0 — 2026-11-22

Everything new and fixed since the first release (1.0.0), in one version.

### New features
- **Workshop plan**: tells you when to launch each print of the queue and on which machine, so that parts are launched and collected during your working hours. Long prints start in the evening to end when you are back, short ones fill the day, no resin part is left overnight when it can be avoided. Takes into account absences, preparation time, the acceptable wait per technology, due dates, urgent parts, running prints and, optionally, off-peak electricity hours. Calendar (24 h / 48 h / 7 days), list of your interventions, figures compared with the plain queue order, reminder when it is time to launch, order applied to the queue in one click, "next interventions" card on the dashboard. Never starts anything on its own.
- **Print time read from G-code files** attached to the queue (PrusaSlicer, OrcaSlicer, Bambu Studio, Cura, Simplify3D); otherwise taken from earlier prints of the same model. Durations are corrected per machine from the real prints (after 3 prints).
- **Camera failure watch**: the image is checked every N layers (or at an interval) while printing — free local check (black image, frozen stream, part that stops changing) and optional AI opinion on the photo. Alert with the photo attached to the print, Pause and "False alarm" buttons. Alerts only: never pauses on its own; not validated on real failures.
- **Mesh repair** in 3D Studio: welding, degenerate and duplicate faces, non-manifold edges, holes (including holes touching each other), loose debris, orientation (hollowing cavities kept), union of overlapping shells. The repaired model is saved as a new model, analysed again and compared before / after; the original is kept.
- **Simulation**: elapsed time shown during the solve and a Cancel button that really stops CalculiX.
- **AI assistant**: new "workshop plan" and "repair model" tools (34 tools in total).
- **Free software**: PRINT OS is now released under the GNU GPL v3 or later; third-party licenses are listed and attached to each release.

### Bug fixes
- **Moonraker (Neptune 4…)**: a finished print was sometimes recorded as *cancelled* when the machine went straight back to idle. The outcome is now read from Moonraker's job history.
- **Simulation could load forever**: on Windows, a CalculiX build with a missing DLL opened an invisible error window and blocked the solve; it now fails at once with a clear message. A time limit stops a solve that never ends.
- **Simulation failed on round parts** ("nonpositive jacobian" from CalculiX): fixed by using straight-sided quadratic elements.
- **Simulation of an open or self-intersecting surface**: a clear message now points to "Repair" instead of a raw gmsh error.
- **Background jobs**: a job cancelled while waiting is no longer started; the waiting message says which jobs are running.
- Intermittent failure of the print-sending test (stock read too early), which sometimes made the Windows build fail.

### Repository
- Repository, documentation, changelog and issue templates in English (the app's interface stays in French).
- Documentation split into `docs/`; installers built and published automatically for each new version; release notes kept in sync with this changelog.

## 1.3.0 — 2026-11-22

### New
- **Workshop plan**: when to launch each print of the queue and on which machine, so that parts are launched and collected during your working hours (long prints in the evening, no resin part left overnight when it can be avoided). Absences, preparation time, acceptable wait, due dates, urgent parts, optional off-peak hours. Calendar, list of interventions, comparison with the plain queue order, reminders, order applied to the queue. Never starts anything on its own.
- Print time read automatically from a G-code file attached to the queue (PrusaSlicer, OrcaSlicer, Bambu Studio, Cura, Simplify3D); durations corrected per machine from the real prints.
- "Workshop plan" tool for the AI assistant.

### Other
- Documentation moved to `docs/`, changelog, automatic publishing of the installers.
- Print-sending test made reliable (it sometimes failed by reading the stock too early).

## 1.2.0 — 2026-11-22

### New
- **Camera failure watch**: the image is checked every N layers (black image, frozen stream, part that stops changing), with an optional AI opinion. Alert, photo attached to the print, Pause and "False alarm" buttons. Never pauses on its own; not validated on real failures.

### Fixes
- Moonraker (Neptune 4…): a finished print is no longer recorded as cancelled when the machine goes straight back to idle; the outcome is read from Moonraker's job history.
- Simulation: elapsed time shown, Cancel button (CalculiX stopped), time limit; on Windows a missing CalculiX DLL no longer blocks the solve silently.
- Simulation: round parts no longer make CalculiX fail; clear message pointing to "Repair" for an open or self-intersecting surface.

## 1.1.0 — 2026-11-21

### New
- **Mesh repair**: welding, degenerate and duplicate faces, non-manifold edges, holes, debris, orientation (cavities kept), union of overlapping shells. The repaired model is a new model; the original is kept.

## 1.0.0 — 2026-11-21

First published version (pre-release).
- SDCP (Elegoo Saturn 4 Ultra 12K), OctoPrint and Moonraker printers: live monitoring, commands, file upload.
- Live camera and timelapses; Saturn 4 Ultra camera confirmed on a real machine.
- Print queue, maintenance tracking, post-processing timers.
- 3D Studio (analysis, measurements), mechanical simulation (gmsh + CalculiX), materials and stock, history, costs, automations, backups, AI assistant.
