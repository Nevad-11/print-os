# Operating PRINT OS Cloud

For whoever runs a server. Settings: [`.env.example`](../../deploy/cloud/.env.example). What must be decided before it is opened to the public: [roadmap](roadmap.md#before-opening-to-the-public).

## A first server

**On one's own computer**, to try it with a real workshop: Docker, then from the root of the repository

```bash
docker compose -f deploy/cloud/setup.yaml run --rm setup
```

```bash
docker compose -f deploy/cloud/compose.yaml up --build -d
```

and http://127.0.0.1:8790. The first command writes `deploy/cloud/.env`: settings, passwords and keys drawn at random. It never touches one that is there. E-mails are written to the log (`docker compose logs cloud`) rather than sent.

**On the Internet, with the public web site**: a new server with Debian or Ubuntu that does nothing else, 4 GB of memory, a domain name, a mail provider and a place for the backups. What to buy, which records to add to the domain, and the order of things: [ouvrir-le-service.md](ouvrir-le-service.md), in French, for the person who opens it. On the server:

```bash
sudo apt-get update && sudo apt-get install -y git && sudo git clone https://github.com/Nevad-11/print-os /opt/printos
```

```bash
sudo /opt/printos/deploy/cloud/install.sh example.org
```

The site is then at `example.org`, the service at `app.example.org`. [`install.sh`](../../deploy/cloud/install.sh) updates the system, installs Docker, closes every port but SSH and the web, refuses SSH passwords if a key is there, keeps the containers away from private networks (`outgoing.sh`), draws the passwords and keys, asks the questions only the operator can answer, starts everything and looks at the result. It can be run again. Its messages, and those of the commands below, are in French like the site.

| In `deploy/cloud`, with `sudo` | |
|---|---|
| `docker compose -f setup.yaml run --rm ask` | asks again for what is still blank; then `docker compose up -d` |
| `./check.sh --mail me@example.org` | addresses, certificate, pages, links, mail provider, backups, settings; fails if something would stop people |
| `./update.sh` | backup, last version, check |
| `docker compose run --rm migrate python -m printos_cloud invite someone@example.org` | a link for someone who has no account yet |
| `… people`, `… plan ADDRESS --plan pro`, `… suspend ADDRESS`, `… restore ADDRESS` | who is there, a plan given without payment, an account closed and opened again |

**The public site** is made of plain files, written at each start from `deploy/cloud/operator.toml` (who runs the service: public, without secrets) and served by the proxy, also when the service is down. It is not written while an answer is missing or the legal texts have not been accepted: `docker compose logs site` says what is missing. Its pages are in `backend/printos_cloud/site/pages`, its legal texts in [docs/legal](../legal/README.md). To look at it anywhere:

```bash
python -m printos_cloud site FOLDER --operator operator.toml --address https://example.org --draft
```

**The name** people read, on the site, in the service, its e-mails and the second-factor application, is `PRINTOS_CLOUD_BRAND`. The pictures of the site and of the welcome page are taken again after a change; the desktop application has its own name.

**On the Internet, without the site**: a Linux server with Docker, a domain name that points to it, its ports 80 and 443 open, and a mail provider.

```bash
docker compose -f deploy/cloud/setup.yaml run --rm setup --domain app.example.org
```

Then, in `deploy/cloud/.env`: the four `PRINTOS_CLOUD_SMTP_…`/`MAIL_FROM` settings, `RESTIC_REPOSITORY` in another place than this server, and a copy of `RESTIC_PASSWORD` and `PRINTOS_CLOUD_SECRET_KEY` kept elsewhere. In `deploy/cloud`:

```bash
docker compose up --build -d
```

`production.yaml` adds to the service [Caddy](https://caddyserver.com), which asks for the certificate and renews it, a backup every night at 3 (UTC), and logs that do not fill the disk. Only invited people may sign up: the very first account is opened with the `invite` command above.

Caddy listens on the network of the server itself, not on Docker's: attempts are limited by the address people come from, and Docker would give its own to all those who come by IPv6.

**Tried** in a container with a certificate made by Caddy: redirect to HTTPS, account opened by the mailed link, Bridge connected, live messages without delay, real address of the visitor kept and a forged one ignored, backup of the night and its failure reported. **Not tried**: a public certificate, a real mail provider, IPv6 (absent there).

## Backups

`deploy/cloud/backup.sh` saves the database and the files into a [restic](https://restic.net) repository, encrypted before they leave the server. Every file the database knows is in it, without stopping the service: files, then database, then the files that came meanwhile. With Docker Compose, once `RESTIC_PASSWORD` (and, for real, `RESTIC_REPOSITORY` in another place than this server) is in `.env`:

```bash
docker compose run --rm backup restic init
```

```bash
docker compose run --rm backup
```

The second one every day: `production.yaml` does it, otherwise the server's own scheduler (cron, systemd). It fails, with a status other than 0, if any step fails: that is what the scheduler must report, together with the absence of a recent snapshot (`restic snapshots --tag printos`). By default 7 days, 5 weeks and 6 months are kept, and the repository is checked each time.

**Keep elsewhere than on the server**: `RESTIC_PASSWORD` (without it no backup can be read), and `PRINTOS_CLOUD_SECRET_KEY`, which is deliberately not in the backup (without it the keys of the AI providers are typed again, and accounts with a second factor open with their recovery codes only). For a repository that a thief of the server cannot erase, use a store that accepts additions only, and run `forget` from another computer.

A daily backup loses at most one day. For less, ask the host of the database for continuous archiving (point-in-time recovery): it belongs to the database server, not to PRINT OS.

## Files in a bucket

By default the models, photos and films are on the disk of the server. An S3-compatible bucket suits a server whose disk is small or is not kept: `PRINTOS_CLOUD_S3_URL=https://host/bucket` (or `https://host/bucket/folder`), `PRINTOS_CLOUD_S3_REGION`, `PRINTOS_CLOUD_S3_KEY_ID`, `PRINTOS_CLOUD_S3_SECRET`. Private, used by nothing else, with a key that may read, write, delete and list there. Choose one near the server: every file goes through the service, and a file being stored holds a connection to the database (`PRINTOS_CLOUD_POOL_SIZE`).

**Backups** are made by the same command. A copy of the bucket is kept in `PRINTOS_CLOUD_DATA_DIR/bucket-copy`, so that only what is new comes each day: it needs as much disk as the files. Without that disk, run the backup from another computer, or use what the host of the bucket offers (versions, a copy elsewhere) next to a daily `pg_dump`. **Restoring** puts the files on to the bucket that is set, which must be empty, whether they came from a folder or from a bucket.

**Moving** a service from its disk to a bucket: set the four settings, then, the service still running on the old ones,

```bash
docker compose run --rm backup bucket.sh
```

```bash
docker compose stop cloud
```

the first command again, for what came meanwhile, and

```bash
docker compose up -d
```

```bash
docker compose run --rm migrate python -m printos_cloud verify --contents
```

Nothing is deleted from the disk: remove `workspaces` there once the last command says that nothing is missing.

The whole of it (deployment with Docker Compose, move to a bucket, backup, everything destroyed, restoration into an empty bucket) was done for real once with the images of this repository, against VersityGW.

## Restoring

Into an **empty** database and an **empty** folder; `restore.sh` refuses anything else, so it can never write over a service in use. On a new server, with the same `.env`:

```bash
docker compose up -d db
```

```bash
docker compose run --rm backup restore.sh
```

```bash
docker compose up -d
```

```bash
docker compose run --rm migrate python -m printos_cloud verify --contents
```

The last one looks for every file the database knows, and reads the models, sliced files and films again to compare them with their SHA-256 (of a picture, only the size is known). `restore.sh ID` restores an older snapshot. Bridges reconnect by themselves, notice that the service has gone back in time, and tell again what they had reported since the backup: prints and their outcome, alerts, films (they keep it 35 days). What people typed in between is lost, and a Bridge associated after the backup must be associated again.

**Do it once a quarter**, on another server, before it is needed. `test_operations.py` does it at each change of the code: backup of a service at work, restore elsewhere, sign-in, files read, isolation still enforced.

## Watching it

- **By e-mail**: with `PRINTOS_CLOUD_OPERATOR_EMAIL`, the service writes to that address when there has been no backup for 26 hours, when the disk is nearly full, when a job fails, when errors are in the log or messages wait. Once, again each day it lasts, and when it is over. It cannot tell that it is down itself: have `/api/health` watched from elsewhere.
- **`/api/health`** answers 200 when the database answers and the scheduled jobs go round, 503 otherwise. For the proxy, the supervisor and an outside monitor. It says nothing else, and needs no session.
- **`/api/metrics`**, in the format of Prometheus, exists only if `PRINTOS_CLOUD_METRICS_TOKEN` is set, for whoever sends it (`Authorization: Bearer …`). Numbers of the whole service only: no name, address, workspace or file.

| Worth an alert | Measure |
|---|---|
| Service or database down | `/api/health`, `printos_database_up` |
| Errors | `increase(printos_errors_total[15m]) > 0`, then read the log |
| Slow | 95 % of `printos_request_seconds` above one second |
| Not enough connections | `printos_db_waiting > 0` for five minutes, `printos_db_refused_total` growing |
| Disk (with a bucket: of the uploads under way only) | `printos_disk_bytes{state="free"}` under 15 % of `size` |
| No backup | `time() - printos_last_backup_time_seconds` above 26 hours, or no such measure (backups of `production.yaml`) |
| A scheduled job that fails or stops | `printos_job_failures_total`, `printos_job_age_seconds` |
| Bridges leaving together | a fall of `printos_bridges_connected` |

The log goes to the standard output. It holds identifiers of workspaces and Bridges, not names or contents of messages.

## What is kept, and for how long

An hourly job deletes, a few thousand rows at a time:

| | Kept |
|---|---|
| Security log (sign-ins, members, exports…) | 365 days (`PRINTOS_CLOUD_SECURITY_LOG_DAYS`, never less than 30: the database refuses) |
| Marks of the events received from Bridges | 30 days. An event sent again later is recognised by its number |
| Commands sent to Bridges | 90 days |
| Prints sent from the browser, once ended (the prints themselves stay in the history) | 365 days |
| Slicing and simulation requests, once ended (their results stay) | 90 days |
| Invitations accepted or expired | 30 days |
| Contracts ended or given up, with the name and address typed | As long as the organisation: proof of what was asked and when |
| Events of the printers, log of the workshop's actions | As long as the workspace, as on the desktop (`PRINTOS_CLOUD_WORKSHOP_LOG_DAYS` to limit them) |
| Everything else in a workspace, the account | Until the person deletes it. Then at once, except in the backups, for as long as those are kept |

These are technical defaults. The durations told to the users are a decision of the operator, with legal advice.

## How much one server holds

`backend/tests/cloud/load.py` plays the Bridges, whose printers all print and say so every second, and the pages opened on them. On 4 shared cores of an Intel Xeon at 2.1 GHz, the service, PostgreSQL 16 and the program that plays the others all on that same computer:

| Printers printing | Pages open | Processor of the service | Answers: median, 95 % | Live display behind by: 95 % |
|---|---|---|---|---|
| 100 | 50 | 18 % of a core | 7 ms, 16 ms | 4 ms |
| 200 | 100 | 35 % of a core | 8 ms, 30 ms | 5 ms |
| 300 | 150 | 58 % of a core | 9 ms, 52 ms | 10 ms |
| 400 | 200 | 106 % of a core | 168 ms, 980 ms | 391 ms |
| 480 | 240 | 110 % of a core | 562 ms, 1.6 s | 1.1 s |

So **about 300 printers at work and 150 open pages** on such a computer. Beyond, everything is slower, nothing is lost or disconnected: one process uses one core and a little more, so a faster core helps, more cores do not. After that comes [more than one instance](architecture.md#more-than-one-instance), which is not written. About 150 MB of memory at that load, plus up to `PRINTOS_CLOUD_COMPUTE_MEMORY_MB` for each 3D analysis under way.

This measure said two things, corrected since: each state of a printer cost several queries (200 printers were too many), and a workshop with more than 60 printers printing was disconnected again and again for sending too much.

**Not measured**: cameras and films (their cost is the bandwidth: a picture of 100 kB twice a second is 1.6 Mbit/s in and as much out, per camera watched), and a real network between the parties.

## Updating

**Notifications on the devices of the members**: `docker compose run --rm migrate python -m printos_cloud push-key` prints a key for `PRINTOS_CLOUD_PUSH_KEY`. Lost or changed, nothing is lost with it: each browser takes a new address the next time PRINT OS is opened there, and gets nothing until then. They need HTTPS, as browsers require it. `cloud.pushes` holds what is waiting (an hour at most).

Bridges and pages reconnect by themselves, so an update is a cut of a few seconds. `update.sh` does it; by hand, in order: backup, `docker compose build`, `docker compose up -d` (migrations first, by the owner role, then the service). A migration is never changed once applied, and the service refuses to start on a database that is behind. To go back after a migration: restore the backup.

`.github/workflows/audit.yml` looks every Monday for known vulnerabilities in the dependencies. It fails when there is one; exceptions are written in it with their reason.
