# Infrastructure

The local stack runs FastAPI on the host and PostgreSQL, TypeDB, and Qdrant with Compose. The API reads settings from the repository root `.env` and the process environment.
Keep database connection settings consistent between Compose and the API. Microsoft Graph sign-in needs the configured tenant, client, and redirect URI, and SharePoint passage ingestion needs credentials for the configured embedding service. [Compose services](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/compose.yaml) · [API settings](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/config.py)

From the repository root, start the databases. Then run the migration and API tasks from `server/`.

```sh
docker compose up -d --wait
cd server
uv run --locked poe migrate-up
uv run --locked poe server
```

Use one API instance with one worker for the demonstration. Startup recovery treats running operations as interrupted work from the previous process. [Server tasks](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/pyproject.toml) · [Startup recovery](12-operation-support.md#interrupted-ingestion)
