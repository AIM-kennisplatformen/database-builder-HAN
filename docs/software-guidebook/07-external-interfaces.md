# External Interfaces

## Ingestion API

Use the running FastAPI server's `/docs` for current request shapes and response schemas. The checked-in requests show how to start a sync, upload an IB or RHA workbook, or select files for ingestion. [API examples](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/examples/api/v1)

Long-running imports report progress through server-sent events. Keep the operation ID from the stream to retrieve the durable outcome under the same Graph identity. [Document operation example](sharepoint-documents/selection-and-api.md#follow-an-operation) · [Operation lookup](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/api/routes/operations.py)

## Inputs

| Interface                | Where to find the contract                                                                                                                                                                                                                                                                                               |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Microsoft Graph          | [Employee calls and fields](../data-sources/msgraph/employees.md) and [Teams and SharePoint calls and fields](../data-sources/msgraph/documents.md). Both use the server's interactive delegated Graph client. [Client setup](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/main.py) |
| UBW FRIS workbook upload | [IB and RHA headers and semantics](../data-sources/ubwfris.md). Import uses uploaded exports.                                                                                                                                                                                                                            |
| Embedding service        | The ingestion pipeline passes prepared SharePoint passages to the configured OpenAI-compatible endpoint. Check the configuration for where content is sent and which model and vector dimensions the index uses. [Settings](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/config.py) |

## Planned Studio interface

The MCP service will provide user-scoped discovery context to Studio. Use the architecture issue for the open graph tool contract and the SharePoint design for reader identity checks, file-key matching, and passage trace handling. [MCP design #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17) · [SharePoint search design](sharepoint-documents/search-design.md)
