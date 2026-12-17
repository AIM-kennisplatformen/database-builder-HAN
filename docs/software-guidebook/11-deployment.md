# Deployment

**Local deployment required.** In the current Compose setup, the browser must run on the Docker host to open the annotation interface and complete Microsoft sign-in through the registered loopback callback. Studio connects to HAN over the shared `han-studio` Docker network on that host. [Network boundaries](10-infrastructure.md#network-boundaries)

The Compose setup runs five single-instance HAN services on one Docker host. The application and data stores share the host's CPU and memory. Each data store keeps its state in a named volume on that host. [Infrastructure diagram](10-infrastructure.md) · [Compose definition](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/compose.yaml)

## Runtime mapping

| Software               | Compose service | Installation and persistent state                                 |
| ---------------------- | --------------- | ----------------------------------------------------------------- |
| Annotation interface   | `han-frontend`  | Local image built from `client/`. Vite serves the browser app.    |
| HAN HTTP and MCP       | `han-backend`   | Local image built from `server/`. One Uvicorn worker serves both. |
| Source and state store | `postgres`      | PostgreSQL image with a named volume for database files.          |
| Knowledge graph        | `typedb`        | TypeDB image with a named volume for graph data.                  |
| Passage index          | `qdrant`        | Qdrant image with a named volume for passage text and vectors.    |

Compose reads the backend environment from the repository root `.env` and sets service addresses for the Compose network. Vite proxies browser API requests to the backend on that network. In host-native development, the backend and Vite run on the host and use the same Compose data services through their published ports. [Backend settings](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/config.py) · [Local setup](https://github.com/AIM-kennisplatformen/database-builder-HAN#annotation-interface)

## Install and update

Start from the repository checkout on the Docker host. Start the three data services and wait for their health checks. Apply the PostgreSQL migration, then the TypeDB migration. Finally, build and start the backend and frontend. [Setup commands](https://github.com/AIM-kennisplatformen/database-builder-HAN#annotation-interface)

The Compose development setup mounts source from the checkout so Uvicorn and Vite reload after edits. Rebuild the backend image after a Python dependency change. For frontend dependency changes, rebuild the image and renew the `node_modules` volume. [Rebuild instructions](https://github.com/AIM-kennisplatformen/database-builder-HAN#annotation-interface)

## Failure and rollback

If the TypeDB migration fails after PostgreSQL succeeds, the two stores can be at different migration levels. Check the migration state of both before retrying. The repository provides separate downgrade tasks for PostgreSQL and TypeDB. A coordinated rollback procedure for the application and its data stores is unspecified. [Migration tasks](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/pyproject.toml)

Compose restarts services according to its restart policy. When the backend starts again, it handles interrupted operations using the persisted state. A host failure affects all five services, and the Compose data volumes are local to that host. [Interrupted operations](12-operation-support.md#interrupted-ingestion) · [Capacity and recovery](10-infrastructure.md#capacity-and-recovery)
