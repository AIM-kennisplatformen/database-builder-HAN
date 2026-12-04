# Constraints

- **Project window and staffing.** The agreed window is 31 August 2026 to 15 January 2027, with one backend developer. The delivery is a local demonstration.
- **Funding.** The project has no usable budget for new paid service subscriptions. Existing access and configured services define what can be demonstrated.
- **Required platform.** The project assignment calls for a TypeQL model and TypeDB knowledge graph. Linux AMD64 is the recorded runtime target. [Runtime decision](adr/ADR-001-runtime-and-deployment-target.md)
- **Tenant access.** Microsoft Graph access in this project uses interactive delegated credentials. The initial Microsoft Search probe received HTTP 403, so the reader-access lookup still needs validation with the available HAN tenant permissions. [Repository instructions](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/AGENTS.md) · [Tenant validation](sharepoint-documents/search-design.md#deferred-decisions-and-validation-gates)
- **Available data.** UBW FRIS is available as demo exports. New user-provided data comes from project annotation, and the current ingestion code bounds the external data used for the demonstration. [Workbook evidence](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/9#issuecomment-7380589549) · [Data Scope](02-functional-overview.md#data-scope)
