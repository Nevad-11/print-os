# Roadmap of the service

## Working now

The whole path, with the real programs: open the web interface, create an account, create a workspace, associate a Bridge, find a printer on the network and add it, see its state move, follow its prints, pause it after confirmation, send it a sliced file from the queue and start it, watch its camera, start a timelapse and find its film, set the failure watch and receive its alert, ask the assistant and confirm what it proposes, slice a model on the workshop's computer and put it in the queue, have the strength of a part computed there. The Bridge is the desktop application itself (Settings › General › PRINT OS Cloud) or a program without interface. The workshop's past (stock, prints, maintenance) comes from the application in a file, checked before it is imported. Tried with a **simulated** Moonraker printer and a **simulated** network camera, never yet with physical ones through the Bridge; the assistant with a **simulated** model, never yet with a real provider from the service; slicing with a **simulated** OrcaSlicer, never yet with the real one through the Bridge (the desktop's own tests use the real one). Simulation is tried with the real gmsh and CalculiX.

Modules served: dashboard, printers, print queue, workshop plan, prints and their photos, library, 3D viewer, materials and stock, costs, maintenance, post-processing, notifications, search, slicing, simulation, live cameras, timelapses, camera settings and failure watch, automations with their e-mails and webhooks, AI assistant, members, Bridges, subscription (test mode), settings, account.

Known limits: one process; without the desktop application, the Bridge is started from a command line (no installer); files are kept in a folder of the server, not yet in an object store; e-mails have only been tried with the mode that writes them to the log, never with a real mail provider.

## Next, one module at a time

Each step is finished when its routes are served, its isolation test passes, its page works in a browser, and the desktop's tests are still green.

1. **Bridge for everyone**: inside the desktop application, **done** (option, off by default). Left: a small installer with automatic start, for a workshop computer without the application.
2. **Import of a desktop database**: **done** for the modules served ([how](architecture.md#moving-a-desktop-database-to-a-workspace)). Each module added later brings its own tables to the file. Left: the models and photos themselves, which need a transfer larger than a file prepared by hand, probably through the Bridge.
3. **File storage, library, photos, 3D viewer**, with the storage limit: **done** ([how](architecture.md#files)). Left: an S3-compatible store, with the choice of a host.
4. **Sending prints, queue, workshop plan**: **done** ([how](architecture.md#printing-from-the-browser)): file fetched by the Bridge, checked by its hash, started under the Bridge's rules. Automatic starts stay a decision made in the workshop. The files already on a machine can be listed, deleted and started. Left: a trial with a physical printer.
5. **Payment in test mode**: **done** ([how](billing.md#subscriptions-through-stripe)): Stripe's own pages, state always read from Stripe, live keys refused. Left: a trial with a real test account of Stripe; the prices.
6. **Automations, e-mail notifications**, webhooks refused towards internal addresses: **done** ([how](architecture.md#automations)). Reports are listed and asked for from that page. Left: notifications on the phone.
7. **Cameras** through the Bridge: **done** ([how](architecture.md#cameras)): live view on demand, off until the workshop allows it, nothing recorded. **Timelapses**: **done** ([how](architecture.md#timelapses)): encoded in the workshop, only the finished film travels, counted in the storage limit. **Settings and failure watch**: **done** ([how](architecture.md#camera-settings-and-failure-watch)): set from the browser, checked in the workshop, only an alert brings its picture. Left: a trial with a physical camera.
8. **AI assistant**: **done** ([how](architecture.md#ai-assistant)): each workspace's own key, encrypted; private conversations; tools limited to the person's role and to the modules served; same confirmation before any change; monthly limit. Left: a trial with real providers; models of the workshop's own computers, through the Bridge; bringing the desktop's memory into a workspace.
9. **Mesh analysis and repair**: **done** ([how](architecture.md#analysis-repair-and-reports)), computed by the service in limited processes. **Slicing**: **done** ([how](architecture.md#slicing)), by the OrcaSlicer of a computer of the workshop. **Simulation**: **done** ([how](architecture.md#simulation)), by the gmsh and the CalculiX of a computer of the workshop. Every module of the desktop that has a place in the service is now served.
10. **Machine control** (axes, heaters, calibrations, macros): **done** ([how](architecture.md#machines)), with a local permission of its own, without a G-code console, and with heaters that switch off by themselves. Left: a trial with a physical printer.

## Before opening to the public

What is ticked is in the code; the rest is not done, and nothing that opens the service to the public is started without an explicit decision.

- [ ] Hosting in the European Union, domain, HTTPS proxy (`PRINTOS_CLOUD_TRUSTED_PROXIES`), mail provider
- [ ] Encrypted backups of the database **and of the files**, continuous archiving, and a **restore that has been tried**
- [ ] Monitoring, alerts, error reports without personal data
- [x] Second factor, change of e-mail address, leaked-password check ([security](security.md))
- [ ] The e-mails tried with the chosen provider: address of the sender proved (SPF, DKIM, DMARC), bounces followed, one-click refusal
- [ ] Outgoing connections of the server limited by its host's firewall as well (webhooks need ports 443 and 1024 and above, towards the Internet only)
- [ ] `PRINTOS_CLOUD_SECRET_KEY` kept apart from the backups of the database, and its change tried
- [ ] Retention periods: security log, printer logs, Bridge event numbers (`cloud.device_events` grows without end today)
- [ ] Load test: number of Bridges, of open pages and of cameras watched that one process holds, with the bandwidth and the disk that pictures and films cost
- [ ] Updates without interruption, or an announced maintenance window
- [ ] Penetration test by someone else
- [ ] Trial with real printers in at least one workshop, prints started from the browser and connection cut included
- [ ] Rules for cameras: who is told that they may be filmed, and by whom (workplaces have their own law); how long films and the pictures of alerts are kept
- [ ] Terms of sale, privacy notice, data-processing agreement, saying what goes to the AI provider a workspace chooses; accountant's opinion on VAT
- [ ] Prices and limits decided; live payment allowed explicitly
