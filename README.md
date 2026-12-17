# database-builder-HAN

Database builder Application for the HAN app

The [Software Guidebook](docs/software-guidebook/00-index.md) explains the system's goals and provides a chapter-by-chapter guide for developers.

## Annotation interface

Run the HAN backend and frontend with Compose from the repository root.
Start PostgreSQL, TypeDB, and Qdrant first, then run migrations and start the application containers.

```sh
docker compose up -d --wait postgres typedb qdrant
docker compose run --rm han-backend sh -c 'alembic -c alembic.ini upgrade head && python -m migrations.typedb.migrate up'
docker compose up -d --build han-backend han-frontend
```

Open the frontend at `http://localhost:5173` or the API at `http://localhost:8001`.
Compose mounts the backend source and frontend project from the local checkout.
Uvicorn reloads on Python source changes, and Vite updates the frontend as you edit.
Rebuild the backend image after changing its Python dependencies.
After changing frontend dependencies, run `docker compose up -d --build --renew-anon-volumes han-frontend` to refresh its `node_modules` volume.
Stop a host-native HAN API before switching the same databases to the container.
Set `HAN_API_PORT` if another application uses port `8001`.
Studio joins the `han-studio` Docker network and reaches HAN at `http://han-backend:8001` regardless of the published API port.

For Microsoft sign-in, keep `GRAPH__REDIRECT_URI` set to the existing registered `http://localhost:<port>` callback and set `HAN_GRAPH_CALLBACK_PORT` to the same port if it differs from `8101`.
Use the same loopback callback for Studio and ingestion in the container setup.
Before starting sign-in, run the watcher in a separate terminal from `server/` on the Docker host.
It opens new Microsoft sign-in URLs in your default browser.

```sh
uv run poe watch-microsoft-login
```

Press Ctrl+C to stop watching.
To sign in manually, open the current Microsoft URL from `docker compose logs -f han-backend` in a browser on the Docker host.
The host loopback port forwards the callback to the Microsoft SDK listener in the HAN backend container.

For host-native development, start the databases as above and run `uv run poe server` from `server/`.
From `client/`, run `npm ci` and `npm run dev`, then open the URL printed by Vite+.
The dev server proxies API requests to `http://127.0.0.1:8001` by default.
Set `VITE_API_PROXY_TARGET` if the API runs at a different address.
After changing the API contract, run `uv run poe openapi` from `server/` to refresh [the OpenAPI schema](server/openapi.json).
Then run `npm run generate:api` from `client/` and include both generated files in the contract change.

## Streamed progress

Employee sync and document ingestion return server-sent events. Set `STREAM_PROGRESS_INTERVAL_SECONDS` in the server environment to control the minimum time between employee-sync progress events. The default is `0.25` seconds. Set it to `0` to send every progress event. The first progress event and the final complete or error event are sent immediately. Document ingestion's per-file events bypass this limiter.

UBW FRIS snapshot uploads return one JSON response after ingestion, with the operation ID in the success or ingestion-error response.

## Delete endpoints

Delete endpoints are disabled by default and hidden from OpenAPI unless enabled. Set the matching server environment variable to `true` and restart the server:

- `DELETE_ENDPOINTS__EMPLOYEE=true` enables `DELETE /api/v1/employees/sync`.
- `DELETE_ENDPOINTS__UBWFRIS=true` enables both UBWFRIS snapshot delete endpoints.

Disabled endpoints remain mounted but are hidden from OpenAPI and return 404. Enabled endpoints also require an authenticated Microsoft Graph user.

These endpoints clear global stored data for their use case and remove the matching operation history:

- `DELETE /api/v1/employees/sync` clears employee source rows and sync history. It returns 409 while a sync is running or whenever user overrides exist; overrides are preserved.
- `DELETE /api/v1/ubwfris/snapshots/ib` clears all IB snapshots and import history.
- `DELETE /api/v1/ubwfris/snapshots/rha` clears all RHA snapshots and import history.

The snapshot endpoints return 409 while an ingestion for the affected data is running.

Document ingestion uses `POST /api/v1/documents/groups/{group_id}/ingestion`, which owns one durable operation across discovery, selection, and processing, with per-drive checkpoints and per-document publication. Standalone metadata ingestion and metadata reset endpoints are no longer available. Run one application instance with one worker; startup recovery treats running ingestion rows as interrupted work from the previous process.
