# Infrastructure

The diagram shows where HAN runs in the local Compose setup and how the host browser, Studio, and external services connect.

```plantuml
{{#include diagrams/local-deployment.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/local-deployment.puml}}
```

</details>

## Environments

- **Development.** The developer's machine runs the stack. Developers can also run the backend and Vite as host processes while Compose runs the data stores. [Local setup](https://github.com/AIM-kennisplatformen/database-builder-HAN#annotation-interface)
- **Automated testing.** Server CI starts PostgreSQL, TypeDB, and Qdrant on a GitHub Actions runner with test settings. The workflow removes the containers and their volumes after the test run. [Server CI workflow](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/.github/workflows/server.yml)

## Network boundaries

- **Host browser.** The frontend, backend HTTP listener, and Microsoft sign-in callback are published on host loopback. Vite serves the annotation interface and proxies API traffic to the backend on the Compose network. The sign-in callback reaches the backend through a separate loopback port. [Compose port mappings](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/compose.yaml) · [Vite proxy](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/client/vite.config.ts) · [Sign in to HAN](02-functional-overview.md#sign-in-to-han)
- **Studio.** The HAN backend also joins `han-studio`, a shared Docker network. Studio uses `http://han-backend:8001` on that network for sign-in and MCP, with HAN enforcing the credentials for each interface. [External interfaces](07-external-interfaces.md#interfaces-han-exposes)
- **Data stores.** PostgreSQL, TypeDB, and Qdrant communicate with the backend over the default Compose network. Compose also publishes their ports on all host interfaces by default. Host-native tools can use those ports, and reachability from other machines depends on the host firewall and network. [Compose networking](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/compose.yaml) · [Docker port publishing](https://docs.docker.com/engine/network/port-publishing/#setting-the-default-bind-address-for-containers)

## Capacity and recovery

One backend worker and one instance of each data store share the host's CPU, memory, and disk.
All application containers and their local data depend on the same host. Named Docker volumes persist across container recreation. Off-host backup arrangements and recovery objectives are unconfirmed. [Compose services and volumes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/compose.yaml)

Compose waits for the three database health checks before starting the backend and applies its container restart policy after a process exits. HAN handles interrupted operations on startup. [Operation recovery](12-operation-support.md#interrupted-ingestion)

## Provisioning

The HAN checkout contains the Compose definition, image builds, and database migrations. [Compose definition](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/compose.yaml) · [Deployment and setup](11-deployment.md)
