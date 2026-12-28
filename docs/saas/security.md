# PRINT OS Cloud: security

What is in place, how it is tested, and what is not covered yet. The desktop's own security is described in [security](../security.md) and has not changed.

## In place

| Subject | Measure | Test |
|---|---|---|
| Isolation of workspaces | Membership checked before any route; row-level security on every table; composite foreign keys containing the workspace | `test_isolation.py`: every route as a stranger, someone else's numbers, live messages, direct SQL, concurrent threads |
| Database role | The service's role owns nothing and cannot bypass the policies; the service **refuses to start** with a role that could | `test_service_refuses_a_dangerous_role` |
| Passwords | Argon2id (64 MiB, 3 passes), 10 characters at least, same response time for an unknown account | `test_accounts.py` |
| Sessions | Random token, only its hash stored; `HttpOnly`, `SameSite=Lax`, and `__Host-` + `Secure` over HTTPS; list and revocation in the account page; all closed by a password reset | `test_accounts.py` |
| Forged requests | Every change needs a header a foreign page cannot add, and the right origin | `test_forged_requests_are_refused` |
| Attempts | Counted in the database per address and per account: sign-in, sign-up, reset, association codes, invitations, imports, exports | `test_too_many_attempts`, `test_expired_code_and_guesses` |
| Roles and limits | Checked by the server in the transaction that adds something; the interface only hides what would be refused | `test_roles`, `test_limits_are_checked_by_the_server` |
| Bridge identity | Ed25519 key created in the workshop, fingerprint compared by a person, signature bound to the address dialled | `test_link.py` |
| Bridge permissions | Closed list of commands checked on both sides; machine control, prints, cameras, timelapses and failure watch off until allowed locally, separately; no code, path, address or G-code in any message | `test_messages_outside_the_protocol_close_the_link`, `test_commands` |
| Bridge in the application | Off until a code is accepted; its settings are refused to a phone; own keyring entries for a standalone Bridge | `test_bridge_desktop.py`, `test_desktop_bridge.py` |
| Prints from the browser | Role that may command machines; each request of the Bridge signed for that print and that step; file refused if its size or SHA-256 differs; permission, machine and plate checked again before the start; one go-ahead per print, none without an answer | `test_prints.py`, `test_bridge_prints.py`, `test_bridge_process.py`, `test_queue_in_a_browser` |
| Cameras | Off until allowed on the workshop's computer; role that includes them (`cameras.view`), checked again while watching; link named at random, used once, by the Bridge that was asked; pictures rebuilt without what the camera wrote beside them, never stored or logged; reasons told without any address; only complete JPEG pictures of a limited size are passed on | `test_bridge_cameras.py`, `test_cameras.py`, `test_a_camera_from_the_workshop_to_the_browser`, `test_camera_in_a_browser` |
| Timelapses | Permission of their own on the workshop's computer, and nothing filmed before it; same role as the cameras; each piece signed by the Bridge that follows the printer, for that film and that content, before it is read; one film at a time per Bridge; size, SHA-256 and type checked, storage limit checked in the transaction; no folder or address in what is told of a failure; a film deleted in the workspace is not accepted again | `test_bridge_films.py`, `test_films.py`, `test_a_timelapse_from_the_workshop_to_the_workspace`, `test_timelapses_in_a_browser` |
| Failure watch and camera settings | Permission of its own on the workshop's computer; set by an administrator, read by those who may see the cameras; which camera it is neither sent nor accepted; the opinion of an AI cannot be switched on from the service; errors told without any address; only the picture of an alert leaves, small and rebuilt, checked, counted in the storage limit and kept out of the prints that everyone reads | `test_bridge_watch.py`, `test_watch.py`, `test_an_alert_from_the_workshop_to_the_workspace`, `test_failure_watch_in_a_browser` |
| Revocation | Immediate, link closed | `test_revocation_is_immediate` |
| Workshop secrets | Addresses, serial numbers, access codes and keys stay on the Bridge; the service refuses to store a printer's connection | `test_addresses_and_secrets_stay_in_the_workshop` |
| Imported file | Prepared without addresses, codes, serial numbers or local paths; administrators only; size, types and links checked; at most two at once; everything or nothing | `test_import.py`, `test_bridge_desktop.py` |
| Files | One folder per workspace, reached only through a record of that workspace; sizes checked before and while receiving; limit of the plan checked in the transaction; names never taken from the sender; answers of the API can run nothing in a browser (`sandbox`, `nosniff`) | `test_library.py`, `test_library_in_a_browser` |
| Webhooks | Public servers only: HTTPS, port 443 or 1024 and above, no user name in the address; every address the name gives must be public, and the connection goes to the one that was checked; certificate verified for the name; no redirect followed; fifteen seconds in all; the answer is never shown, and a private address is refused with the same words as an unknown name. `PRINTOS_CLOUD_PRIVATE_WEBHOOKS` lifts this for development and is refused in production | `test_only_public_servers`, `test_what_the_other_server_answers` |
| E-mails of automations | To members only, address confirmed, personal refusal kept by the service; daily limit; subject on one line; the message says which scenario and workspace sent it | `test_automations.py` |
| Automations | Changed by administrators only, in the security log; others do not see the full address of a webhook; messages waiting to leave behind the same row-level security | `test_who_may_change_them`, `test_messages_to_send_stay_in_their_workspace` |
| AI assistant: keys | Encrypted (AES-256-GCM) with a key that is not in the database, tied to the workspace and to the provider; set by an administrator, never shown again nor written in a log; forgotten when the server they were given for changes; the libraries of the providers read neither account nor address from the environment | `test_a_key_is_used_but_never_shown`, `test_a_key_does_not_follow_to_another_server`, `test_changing_the_key_of_the_service`, `test_assistant_in_a_browser` |
| AI assistant: conversations | Visible to one person, by a policy of the database; attachments, search and exports included; other members learn neither what is said nor what was refused | `test_a_conversation_is_private`, `test_what_was_refused_stays_private`, `test_what_is_deleted_with_it` |
| AI assistant: actions | Tools limited to the role, the plan and the modules served, checked again when they run; confirmation by the person before any change, once; nothing the model says gives it another right | `test_a_tool_asks_for_what_its_page_asks`, `test_a_role_changed_meanwhile_counts`, `test_an_action_waits_for_confirmation`, `test_a_command_to_a_machine`, `test_an_action_is_never_done_twice` |
| AI assistant: servers called | Same rules as webhooks (public address checked at each call, certificate of the name, no redirection), five minutes and 32 MB at most for an answer; the two known providers only at their own address | `test_only_public_servers_are_called`, `test_a_server_that_redirects_or_never_ends`, `test_the_certificate_is_the_one_of_the_name`, `test_official_providers_only_at_their_address` |
| 3D files analysed | Read by a process without any secret, limited in memory and time; one per workspace at a time | `test_a_file_that_asks_too_much`, `test_the_process_receives_no_secret`, `test_a_damaged_file`, `test_each_workspace_in_turn` |
| Reports | Pages written by the engine, every value escaped, opened with a policy that runs nothing and keeps them apart from the service | `test_the_report_goes_with_the_message` |
| Logging | Security log per workspace (associations, members, imports, exports, deletions, automations); machine commands also in the engine's audit log, on both sides | `test_accounts.py`, `test_link.py` |
| Personal data | Export and deletion of the account and of a workspace, by the person themself | `test_sessions_password_export_delete`, `test_workspace_deletion` |
| Browser | Strict content policy, no framing, no referrer, `no-store` on the API | `test_accounts.py` |
| Production settings | HTTPS and a mail server are required; no secret has a default value | `test_production_settings_are_checked` |

Physical actions keep the desktop's rules: explicit confirmation naming the machine, state checked before sending, audit log. Nothing was relaxed in the drivers.

## What a leak would give

- **The database**: names, e-mail addresses, workshop data; **the data folder**: models, photos, timelapses and pictures of alerts, not encrypted by the service (use an encrypted disk). The addresses of the webhooks too, some of which hold a key of another service. The conversations with the assistant and the files sent to it too, readable by whoever holds the database: they are private between members, not hidden from the operator. Not the passwords or sessions (hashes), nor the keys of AI providers without `PRINTOS_CLOUD_SECRET_KEY`, nor any way to reach a printer or impersonate a Bridge (public keys only).
- **The service itself**: the data that passes through it, the keys of the AI providers, and, for Bridges that allowed it, pause/resume/stop. Where prints from the browser are allowed, someone in control of the service could also send **a file of their choosing** to a free printer and start it: a print file commands the machine, heaters included, and its hash proves only that it is the file the service sent. Hence a permission of its own, off by default, given on the Bridge after a confirmation that says what it allows. Not the workshop's network, nor the files of its computers, nor code execution.
- **A Bridge's computer**: that workshop's printers, as today with the desktop. In the cloud, only that Bridge's own reports; revoking it is enough.

## Not covered yet

A text that the assistant reads (attached file, name of a print, note) can try to give it orders. It gains nothing the person may not do, and nothing is changed without their confirmation: **the card must be read before accepting it**. What the model reads goes to the provider the workspace chose.

Needed before opening to the public (order in the [roadmap](roadmap.md)): second factor, change of e-mail address, checking passwords against known leaks, retention periods for logs, encrypted backups with a tested restore, monitoring and alerts, dependency audit in CI, external penetration test.

## European users (GDPR)

Technical basis present: data located per workspace, export, deletion, minimal collection (no analytics, no third-party script). To be done by the operator, with legal advice: privacy notice, register of processing, contracts with the host and the mail provider, what is sent to the AI provider of each workspace (under that workspace's own contract), hosting location, retention periods, breach procedure, data-processing agreement for professional customers.
