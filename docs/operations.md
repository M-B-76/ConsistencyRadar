# Operations

## Running

```bash
python -m pip install -e ".[dev]"      # add ,postgres for PostgreSQL
uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

The dashboard is served at `/app/`, the API documentation at `/docs`.
Migrations run at startup; a database created before migrations existed is
upgraded in place.

### Docker

```bash
docker compose up --build
RUN_EXECUTION=worker docker compose --profile worker up --build   # with a worker
```

The SQLite database and uploads live in the `radar-data` volume (`/data`).
The port is bound to `127.0.0.1`; expose it deliberately and enable
authentication when you do. Variables come from your shell or a `.env` file
next to `docker-compose.yml`.

### Backups

Back up the database and the storage folder together (they reference each
other):

```bash
docker run --rm -v consistencyradar_radar-data:/data -v "$PWD":/backup alpine \
  tar czf /backup/radar-data.tgz -C /data .
```

Without Docker, copy `consistency_radar.db` (or dump PostgreSQL) and the
`SOURCE_STORAGE_PATH` folder while no analysis is running.

## The LLM host (Ollama)

On the machine with the GPU:

```bat
:: Windows (cmd as Administrator)
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
setx OLLAMA_HOST 0.0.0.0:11434
:: quit Ollama from the tray, start it again, then allow only the API machine:
netsh advfirewall firewall add rule name="Ollama - Consistency Radar" dir=in action=allow protocol=TCP localport=11434 remoteip=<api-machine-ip>
```

Ollama has no authentication: the firewall rule is its only protection. Keep
the network profile "Private". Check from the API machine with
`GET /health/ollama`.

For more than a firewall rule, put an authenticating reverse proxy in front of
Ollama and set `OLLAMA_API_KEY` on the API machine; it is sent as
`Authorization: Bearer <key>` with every chat, embedding, and health request.
A minimal nginx example (Ollama listening on `127.0.0.1:11434` only):

```nginx
server {
    listen 11435;
    location / {
        if ($http_authorization != "Bearer change-this-long-random-key") { return 401; }
        proxy_pass http://127.0.0.1:11434;
        proxy_read_timeout 600s;
    }
}
```

Then use `OLLAMA_BASE_URL=http://<host>:11435`.

Performance notes measured on a GPU that holds only part of the 7B model:

- `OLLAMA_NUM_CTX=2048` (default) took generation from 0.3 to about 10
  tokens/s compared with Ollama's larger default context.
- The first answer after a model load can be very slow; requests time out
  after 300 s and are retried once.
- Expect about 10 s per comparison and 5 minutes per long document.

## Authentication

| Mode | Use |
|---|---|
| `AUTH_MODE=none` | Single user on a trusted machine (default without `API_TOKEN`). |
| `AUTH_MODE=token` + `API_TOKEN` | A small team sharing one secret. |
| `AUTH_MODE=users` | Personal accounts and per-project roles. |

For `users`, create the first administrator, then add users from the API
(`POST /api/users`) and members per project in the dashboard:

```bash
consistency-radar create-user admin --admin
```

Roles: viewer (read), editor (upload, analyse, rules, review), owner
(settings, deletion, members). Set `SESSION_COOKIE_SECURE=true` behind HTTPS.

External LLM providers (Azure) are refused for a project until its owner
enables "Allow sending this project's claims to external LLM providers".

## Workers

With `RUN_EXECUTION=worker` the API only queues analysis runs. Start one or
more workers with the same `DATABASE_URL` and LLM settings:

```bash
consistency-radar worker               # runs until interrupted
consistency-radar worker --once        # drain the queue and exit
```

A stalled run (no progress for `ANALYSIS_TIMEOUT_SECONDS` + 60 s) is queued
again, at most twice. Runs can be cancelled from the dashboard or with
`POST /api/projects/{id}/analysis-runs/{run_id}/cancel`.

## Monitoring

- `GET /health`: API and database (503 when the database is unavailable).
- `GET /health/ollama`: LLM host reachability and installed models.
- `GET /metrics`: Prometheus metrics (requests, findings, runs, evidence
  checks); token or administrator required when authentication is on.
- `LOG_FORMAT=json`: one JSON object per line with ids, counts, and timings.
- `NOTIFY_WEBHOOK_URL`: a message when a run finds new HIGH (configurable)
  findings.

Suggested alerts: `radar_analysis_runs{status="failed"}` increasing,
`/health` or `/health/ollama` returning 503.
