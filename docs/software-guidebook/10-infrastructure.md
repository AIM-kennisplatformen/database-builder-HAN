# Infrastructure

The local Compose stack runs the FastAPI backend and the Vite annotation frontend in separate containers alongside PostgreSQL, TypeDB, and Qdrant.
Compose mounts local source files in both application containers so Uvicorn and Vite pick up edits during development.
HAN's backend also joins `han-studio`, which lets Studio reach `http://han-backend:8001` without joining HAN's database network.
The API reads settings from the repository root `.env` and the process environment. [Container setup](https://github.com/AIM-kennisplatformen/database-builder-HAN#annotation-interface) · [API settings](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/config.py)

Microsoft sign-in in Compose prints the sign-in URL to the backend logs.
The published host loopback callback port forwards to the Graph SDK listener in the HAN container.
For a host-native API, start just the data services and run the migration and API tasks from `server/`.

```sh
docker compose up -d --wait postgres typedb qdrant
cd server
uv run --locked poe migrate-up
uv run --locked poe server
```

Use one API instance with one worker for the demonstration. Startup recovery treats running operations as interrupted work from the previous process. [Server tasks](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/pyproject.toml) · [Startup recovery](12-operation-support.md#interrupted-ingestion)
