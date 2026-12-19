# Configuration

Menu names are given in French as they appear on screen when the interface is in French, with the English name in parentheses.

## Language
The interface starts in the language of the operating system (English, French or Spanish; English otherwise). Change it in **Settings › General › Language**: the interface reloads in that language, and the engine's messages (errors, notifications, workshop plan, reports) and the AI assistant's replies follow it. Texts you entered yourself (part names, notes, automation names created at first start) are not translated.

## Elegoo Saturn 4 Ultra 12K
1. **Imprimantes › Ajouter** (Printers › Add) › catalog entry "Elegoo Saturn 4 Ultra 12K".
2. **SDCP v3** protocol, **Détecter** (Detect) button (UDP 3000) or enter the IP address. Reserve the IP address in your router.
3. Allow PRINT OS in the Windows firewall (outgoing UDP 3000, WebSocket TCP 3030).
4. Enter the **measured power** (power meter) for the electricity cost: Elegoo does not publish it.

## AI assistant
**Paramètres › Intelligence artificielle** (Settings › Artificial intelligence): enter the API key (stored in the Windows Credential Manager), choose the model, then **Tester la connexion** (Test connection). For a local model: start Ollama or LM Studio, enable the "compatible OpenAI" provider, click **Lister** (List) and choose a model **that supports tool calling**.

## Camera and timelapses
Printer page › **Caméra & timelapses**: choose the source (printer camera, RTSP/HTTP network camera or USB webcam), rotation and resolution, then the timelapse settings (interval or per layer, automatic recording of every print). The live view is started from the printer overview.

Same tab › **Surveillance des échecs** (Failure watch): enable it, choose the local check and/or the AI opinion, the frequency (every N layers from layer X, delay after the layer so that the plate is raised) and the minimum gap between two AI opinions (each opinion = one paid request to the configured provider). The status, the latest checks and the **Tester** (Test) button are on the printer overview.

## Workshop plan
Atelier › **Plan de l'atelier** (Workshop › Workshop plan): enter your working hours for each day (several ranges allowed, a range may run past midnight), your absences, the preparation time and the acceptable wait for a finished part (resin / FDM). Optional: off-peak hours and price per kWh (each printer's power is set on its page). Queue items without a duration are not planned: enter the slicer estimate (it is read automatically from an attached G-code file).

### Moving prints by hand

In the **Calendrier** (Calendar), drag a print sideways to change its launch time (quarter-hour steps) or onto another printer's row (only printers of the same technology, or the one fixed in the queue). It is **pinned** (pin icon) and the planner arranges the other prints around it. A pinned print moves later only when the machine cannot start it then (still printing, time already past); a warning says so, or tells you when you will not be there at that time. Double-click it, or use "Libérer" (Release) in the "Placées à la main" (Placed by hand) card, to give it back to the automatic plan. A pin is used up when a copy of the part is printed, and dropped when the part leaves the queue.

### Automatic launch (night prints)

Off by default. Choose it for each printer in **Machines › Launch** on the plan page:

- **Manual launch**: you start each print; the plan reminds you.
- **Plate confirmed**: you clear the plate and click **Program…** on the planned launch, for example in the evening before leaving. You tick "The plate is clear and the machine is ready", and can change the start time. The print then starts **on its own at the planned time, in the night if needed**, so that it ends when you are back. The plan takes this into account: your presence is needed before the launch (to confirm), not at the launch. One confirmation = one print.
- **Fully automatic**: no confirmation at all. Only for a machine that clears its own plate (plate ejector, belt printer); enabling it asks for a confirmation. The next planned print is programmed and started as soon as the printer is free, at the planned time.

Automatic launch requires a connected printer that accepts uploads and remote starts. Attach the sliced file to the queue item. PRINT OS checks its contents against the scheduled copy and uploads it again for every automatic start. A file available only on the printer can still be started manually.

To change a scheduled item, open **Workshop plan → Programmed launches** from its queue row, cancel the launch, then edit the item and schedule it again. Cancelling a fully automatic launch switches that printer to manual so the next planning cycle cannot immediately recreate the cancelled launch. Changing the printer connection or technology also switches it to manual.

**Restoring a backup cancels all programmed starts and resets every printer to manual.** The parts and files remain in the restored queue. Check the physical plate, printer and file before enabling automatic launch again. Wait for active transfers to finish before restoring. Restoring a database cannot stop a physical job that has already started.

Safety, checked when the print is due to start (otherwise it does not start and you get a notification):
- the mode is still on;
- the item is still waiting;
- the printer is online and free;
- with "plate confirmed", no other print has run on that printer since the confirmation;
- the start is not more than 30 minutes late (PRINT OS closed or computer asleep: a print is never started long after the planned time).

When PRINT OS is running during the two minutes before a scheduled start, it can send a reminder. A start scheduled immediately may have no advance warning. A request notification means a transfer was requested. The start notification follows the monitored transition to printing. If the application closes during an automatic transfer, check the machine before resetting the pending job.

The computer running PRINT OS must stay on and awake until the start.

## Correcting a print record

Editing a completed print adjusts the difference in hours and stock, including changes of machine or material. Reopening it reverses its contribution until it closes again. Stock is capped at zero and refunds are limited to what was debited. Automatic costs use current workshop rates when inputs change. Custom costs are retained, marked for recalculation and excluded from totals until recalculated. Deleting a record still retains prior stock usage.

These rules apply to new edits. An earlier incorrect counter or stock balance may include manual adjustments and cannot reliably be reconstructed. Compare it with the machine counter or physical stock before correcting a starting balance.

## Print queue, maintenance, post-processing
- **File d'attente** (Print queue): attach the sliced file to the part to send it from PRINT OS; without a file, choose "Je lance depuis l'écran de la machine" (I start it from the machine's screen). Attached files are included in backups and deleted once the last copy is printed.
- **Entretien** (Maintenance): Entretien › Nouvelle tâche (New task), pick a suggestion, then enter the interval from the manufacturer's manual. If the maintenance was not done today, enter the usage already accumulated. The "hours" counter is the total recorded print time, not the time the screen was on.
- **Post-traitement** (Post-processing): first create your presets (durations from the resin datasheet and your station), optionally tied to a resin.

## Phone and tablet

**Paramètres › Général › Téléphone** (Settings › General › Phone): tick "Autoriser l'accès depuis le réseau local", then scan the QR code with the phone's camera. The phone must be on the same Wi-Fi network as the computer, and PRINT OS must stay open on the computer.

- **Windows firewall**: the first time, Windows asks whether `printos-backend` may use the network: allow it on **private networks**, and make sure the Wi-Fi network is set as private (Windows Settings › Network › Wi-Fi › network properties).
- **Home screen**: in the phone's browser, menu › "Add to Home screen" (Safari: Share › "Add to Home Screen"). The icon opens PRINT OS full screen and stays paired.
- **Several addresses**: if the computer has several networks (Ethernet, Wi-Fi, VPN), choose the one the phone can reach in the list under the QR code.
- **Port**: 8770 by default; change it only if another program already uses it.
- **A lost phone**: "Révoquer les appareils" (Revoke devices) cuts every paired device at once; scan the new QR code on the ones you keep.
- **Do not open the port on your internet router**: from outside, use the Tailscale access below.

### From anywhere (Tailscale)

PRINT OS includes [Tailscale](https://tailscale.com): a private network between your own devices, free for personal use. Nothing to install on the computer.

1. Under the local-network QR code, tick **"Activer l'accès depuis n'importe où"** (Turn on access from anywhere).
2. Click **"Se connecter à Tailscale"** (Sign in to Tailscale): the sign-in page opens in the browser (or scan the small code to sign in from the phone). Use a Google, Microsoft, Apple or GitHub account. Once only: the computer stays connected afterwards.
3. On the phone, install the **Tailscale** app (App Store or Google Play) and sign in with the **same account**.
4. Scan the new QR code. PRINT OS then opens over 4G/5G or any Wi-Fi, as long as Tailscale is on on the phone.

Optional: for a secure `https://` address (and the full-screen app on Android), open the [Tailscale admin console](https://login.tailscale.com/admin/dns) › DNS and turn on **MagicDNS** and **HTTPS Certificates**; PRINT OS switches to it by itself. Without it, the address is `http://`, still encrypted by Tailscale between the phone and the computer.

The computer appears as `printos` in your Tailscale devices. "Déconnecter de Tailscale" (Disconnect from Tailscale) signs it out and forgets it. Windows may ask once to let `printos-tailnet` use the network: accepting allows direct connections (faster); refusing still works through Tailscale's relays. No PRINT OS address is published on the internet (no Funnel), and no logs are sent to Tailscale.

## Slicing (OrcaSlicer)

Install OrcaSlicer 2.5 or later from its official page, then open **Settings › Slicer**: PRINT OS finds it in `Program Files` (or give the path of `orca-slicer.exe`) and reads its presets. In the **Slicing** tab of the 3D Studio, choose the printer and material once and click "Remember these presets": the next slices start from them. Details: [slicing](slicing.md).

## Simulation
Install CalculiX (e.g. through PrePoMax) and enter the path to `ccx.exe` in **Paramètres › Simulation** (Settings › Simulation). gmsh is bundled.

Material properties: pick one of your materials (if its E is filled in) or a **generic profile** (PLA, PETG, ABS, ASA, PC, nylon, TPU, resins). The generic values are rounded orders of magnitude for printed parts, not datasheet values; they are in `backend/printos/simulation/presets.py`.

[← Back to the README](../README.md)
