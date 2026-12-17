# Constraints

## Technology constraints

- **Knowledge graph.** HAN publishes facts to TypeDB using a TypeQL schema. [Data storage decision](adr/ADR-004-data-storage.md)
- **Local runtime.** The Compose stack uses one API instance with one worker. Startup recovery treats unfinished ingestion operations as work left by the previous process. Interactive Microsoft sign-in uses a registered loopback callback on the Docker host. [Infrastructure](10-infrastructure.md) · [Sign in to HAN](02-functional-overview.md#sign-in-to-han)

## Organizational constraints

The local demonstration uses existing access and configured services within the project's budget for subscriptions. [Project resource constraints](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/f0e8c9be034e1819ff4b2427d2d2226f716a995a/docs/software-guidebook/04-constraints.md#organizational-constraints)

## First-party dependencies

**Studio.** The local Compose integration uses the shared `han-studio` network.
HAN requires both the Studio service key and a valid HAN identity token for expertise requests. The verified token identity must match the Microsoft Graph reader identity. [Infrastructure](10-infrastructure.md) · [Studio authentication and expertise APIs](07-external-interfaces.md#studio-authentication-api)

## Third-party dependencies

| Dependency        | Constraint                                                                                                                                                                                                                                                                                                                                                                                     |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Microsoft Graph   | HAN uses interactive delegated credentials. Tenant configuration and the signed-in user's access determine which groups, drives, and files Graph returns. [Microsoft Graph document access](../data-sources/msgraph/documents.md)                                                                                                                                                              |
| UBW FRIS          | The available workbooks contain demo data. The importer is limited to the fields supplied in the IB and RHA exports. [Workbook formats and field meanings](../data-sources/ubwfris.md)                                                                                                                                                                                                         |
| Embedding service | Document ingestion requires an OpenAI-compatible embedding endpoint. HAN's default endpoint is Nebius, and the configured model's vector dimensions must match the Qdrant collection. [API settings](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/config.py) · [Passage storage](sharepoint-documents/processing-and-storage.md#storage-responsibilities) |
