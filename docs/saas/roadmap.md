# Roadmap of the service

## Working now

The whole path, with the real programs: open the web interface, create an account, create a workspace, associate a Bridge, find a printer on the network and add it, see its state move, follow its prints, pause it after confirmation, send it a sliced file from the queue and start it, watch its camera, start a timelapse and find its film, set the failure watch and receive its alert, ask the assistant and confirm what it proposes, slice a model on the workshop's computer and put it in the queue, have the strength of a part computed there, bring the computer's models, photos and notes. The Bridge is the desktop application itself (Settings › General › PRINT OS Cloud) or a program without interface. The workshop's past (stock, prints, maintenance) comes from the application in a file, checked before it is imported. Tried with a **simulated** Moonraker printer and a **simulated** network camera, never yet with physical ones through the Bridge; the assistant with a **simulated** model, never yet with a real provider from the service; slicing with a **simulated** OrcaSlicer, never yet with the real one through the Bridge (the desktop's own tests use the real one). Simulation is tried with the real gmsh and CalculiX.

Modules served: dashboard, printers, print queue, workshop plan, prints and their photos, library, 3D viewer, materials and stock, costs, maintenance, post-processing, notifications, search, slicing, simulation, live cameras, timelapses, camera settings and failure watch, automations with their e-mails and webhooks, AI assistant, members, Bridges, subscription (test mode), settings, account.

Known limits: one process; the Bridge on its own is a folder to unpack, not an installer, not signed, and is in no release yet (the next one will hold it, for Windows); e-mails have only been tried with the mode that writes them to the log, never with a real mail provider.

## Next, one module at a time

Each step is finished when its routes are served, its isolation test passes, its page works in a browser, and the desktop's tests are still green.

1. **Bridge for everyone**: inside the desktop application, **done** (option, off by default). On its own, set up by questions and started with the computer, **done** ([how](architecture.md#the-bridge-on-its-own)). The release workflow attaches it for Windows. Left: a release, and signing it for Windows and macOS.
2. **Import of a desktop database**: **done** for the modules served ([how](architecture.md#moving-a-desktop-database-to-a-workspace)). Each module added later brings its own tables to the file. The models, the photos of the prints and the assistant's notes follow through the Bridge: **done** ([how](architecture.md#models-photos-and-the-assistants-notes)).
3. **File storage, library, photos, 3D viewer**, with the storage limit: **done** ([how](architecture.md#files)). On the server's disk or in an S3-compatible bucket ([how](operations.md#files-in-a-bucket)). Left: a trial with the store of the chosen host.
4. **Sending prints, queue, workshop plan**: **done** ([how](architecture.md#printing-from-the-browser)): file fetched by the Bridge, checked by its hash, started under the Bridge's rules. Automatic starts stay a decision made in the workshop. The files already on a machine can be listed, deleted and started. Left: a trial with a physical printer.
5. **Payment in test mode**: **done** ([how](billing.md#subscriptions-through-stripe)): Stripe's own pages, state always read from Stripe, live keys refused. Left: a trial with a real test account of Stripe; the prices.
6. **Automations, e-mail notifications**, webhooks refused towards internal addresses: **done** ([how](architecture.md#automations)). Reports are listed and asked for from that page. **Notifications on the telephone**: **done** ([how](architecture.md#notifications-on-a-device)). Left: a trial with a real telephone, which needs HTTPS and a domain.
7. **Cameras** through the Bridge: **done** ([how](architecture.md#cameras)): live view on demand, off until the workshop allows it, nothing recorded. **Timelapses**: **done** ([how](architecture.md#timelapses)): encoded in the workshop, only the finished film travels, counted in the storage limit. **Settings and failure watch**: **done** ([how](architecture.md#camera-settings-and-failure-watch)): set from the browser, checked in the workshop, only an alert brings its picture. Left: a trial with a physical camera.
8. **AI assistant**: **done** ([how](architecture.md#ai-assistant)): each workspace's own key, encrypted; private conversations; tools limited to the person's role and to the modules served; same confirmation before any change; monthly limit. The models of the workshop's own computers (Ollama, LM Studio) answer through the Bridge. Left: a trial with real providers, and with a real model server.
9. **Mesh analysis and repair**: **done** ([how](architecture.md#analysis-repair-and-reports)), computed by the service in limited processes. **Slicing**: **done** ([how](architecture.md#slicing)), by the OrcaSlicer of a computer of the workshop. **Simulation**: **done** ([how](architecture.md#simulation)), by the gmsh and the CalculiX of a computer of the workshop. Every module of the desktop that has a place in the service is now served.
10. **Machine control** (axes, heaters, calibrations, macros): **done** ([how](architecture.md#machines)), with a local permission of its own, without a G-code console, and with heaters that switch off by themselves. Left: a trial with a physical printer.

## Before opening to the public

What is ticked is in the code; the rest is not done, and nothing that opens the service to the public is started without an explicit decision.

- [x] Settings, HTTPS and nightly backup of a server in a few commands ([how](operations.md#a-first-server)); the public web site with it, and a look at the whole before it opens. Left: the accounts ([list, in French](ouvrir-le-service.md))
- [x] Encrypted backups of the database **and of the files**, with a restore tried at each change of the code ([how](operations.md#backups)). Left to the operator: a place for them
- [x] What to watch: health and measures without personal data ([how](operations.md#watching-it)). The service writes to the operator when it needs someone. Left to the operator: a monitor outside that reads `/api/health`
- [x] Second factor, change of e-mail address, leaked-password check ([security](security.md))
- [x] An organisation renamed, shared between several owners or handed over, with someone for the invoices only (Members page)
- [x] Second factor asked of every member of an organisation, by its owner ([security](security.md))
- [x] E-mails of the automations refused in one click, from the mailbox itself ([how](architecture.md#automations))
- [ ] The e-mails tried with the chosen provider: address of the sender proved (SPF, DKIM, DMARC), bounces followed
- [x] Outgoing connections of the containers limited by the server's firewall as well: the Internet only, never private networks (`outgoing.sh`)
- [ ] `PRINTOS_CLOUD_SECRET_KEY` kept apart from the backups of the database (its change is done by `rekey`, covered by tests)
- [x] Retention periods, with settings for the ones that are a decision ([list](operations.md#what-is-kept-and-for-how-long)). Left: the durations told to users, with legal advice
- [x] Load test: about 300 printers at work and 150 open pages for one process ([results](operations.md#how-much-one-server-holds)). Left: cameras and films, whose cost is the bandwidth of the chosen host
- [x] Updates: a cut of a few seconds, Bridges and pages reconnect by themselves ([how](operations.md#updating))
- [x] Weekly search for known vulnerabilities in the dependencies (`audit.yml`, not yet run on GitHub)
- [ ] Penetration test by someone else (hostile values on every route and simultaneous requests are tested, by those who wrote the code)
- [ ] Trial with real printers in at least one workshop, prints started from the browser and connection cut included
- [ ] Rules for cameras: who is told that they may be filmed, and by whom (workplaces have their own law); how long films and the pictures of alerts are kept
- [x] A public web site, and a welcome page for visitors, with the links of the operator: program to download, terms, privacy, contact (`PRINTOS_CLOUD_…_URL`, shown once filled in)
- [ ] Terms of sale, privacy notice, data-processing agreement: [written](../legal/README.md), filled in from the answers of the operator; to be read by a lawyer before anything is sold; accountant's opinion on VAT
- [x] Subscription ended in three clicks, withdrawal online and refunded, yearly renewal announced ([how](billing.md#ending-a-contract)). Left, before a consumer pays: a lawyer's opinion, prices shown with tax
- [ ] The name: PRINTOS is a registered trademark of HP in the United States; another one is safer before a domain is bought
- [ ] Prices: [proposed](offer.md), to be tried on a few workshops; live payment allowed explicitly
