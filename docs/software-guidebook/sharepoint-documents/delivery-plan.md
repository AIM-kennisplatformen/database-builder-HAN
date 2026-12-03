# Original delivery plan

The local demonstration was planned around three steps: ingest selected SharePoint files, annotate their project links, and return authorized project context and passages in Studio. The [original plan](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/30e90d2/docs/data-sources/document-ingestion-plan/delivery-plan.md) preserves the implementation sequence and initial acceptance scenarios.

| Feature                                  | Requirements and acceptance criteria                                                | Repository documentation                                |
| ---------------------------------------- | ----------------------------------------------------------------------------------- | ------------------------------------------------------- |
| Document ingestion                       | [Issue #19](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/19) | [Ingestion API and processing](ingestion.md)            |
| Project metadata annotation interface    | [Issue #20](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20) | Uses the published document catalogue from ingestion    |
| Access-checked document search in Studio | [Issue #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21) | [Search design and tenant validation](search-design.md) |

The original plan deferred OCR and vision, automatic project metadata extraction, separately shared files, external sources, scheduled processing, resumable runs, concurrent rebuild sharing, broader priority and cost controls, model cutover, verified-deletion purge, and production deployment. The [UBW FRIS workbook import](../../data-sources/ubwfris.md) is a separate workflow.
