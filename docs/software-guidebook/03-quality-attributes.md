# Quality attributes

Staff need to understand why a colleague matched a topic, and operators need to see what happened when an import fails.
This chapter uses the ISO/IEC 25010:2023 product quality model to describe how to check those behaviors in HAN.
Manual checks describe expected outcomes in a running setup. Automated checks describe behavior covered by repository tests. [Functional overview](02-functional-overview.md) · [ISO/IEC 25010:2023](https://www.iso.org/standard/78176.html)

## Functional suitability — Functional correctness

The evidence behind an expertise match helps staff decide whom to contact.
A person's role in a project or document can explain a match, and the result should show that relationship.

| Check                                                                                                                                                             | Expected outcome                                                                                    |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| **Manual.** In a configured Studio instance, ask for colleagues connected to a HAN topic with known evidence. Compare the answer with the recorded relationships. | The answer identifies relevant colleagues and describes the relationships that support the matches. |
| **Automated.** Rank a topic with a document link before and after the document acquires a recorded author.                                                        | The author appears once the path is complete. The evidence shows the topic link and authorship.     |
| **Automated.** Reprocess a file with an inherited project link, an override, or an exclusion.                                                                     | The effective project decision stays the same after reprocessing.                                   |

[Expertise ranking test](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/infrastructure/test_expertise.py) · [Project annotation tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/annotations/test_project_annotations.py)

## Performance efficiency — Time behaviour

An employee sync can spend time waiting for Microsoft Graph.
The event stream lets an operator see that work is still in progress.

| Check                                                                                                         | Expected outcome                                                                                                                                              |
| ------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Manual.** Start an employee sync and record the time to the first event and to the final outcome.           | The stream identifies the operation early and reports whether the sync completed or failed. The two measurements capture the initial wait and total duration. |
| **Automated.** Run an employee sync against recorded Graph responses that make profile lookup retry and fail. | The stream emits waiting events about ten seconds apart during the retry, with the current phase and operation ID, then reports the failure.                  |

[Employee sync tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/employees/test_sync.py) · [Diagnose a slow sync](12-operation-support.md#diagnose-a-slow-employee-sync)

## Reliability — Recoverability

An interrupted or failed import leaves an outcome the operator can inspect.
When a document rebuild fails, HAN keeps the previous complete passage generation active.

| Check                                                                            | Expected outcome                                                                                               |
| -------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| **Automated.** Rebuild a previously indexed file and make vectorization fail.    | The earlier generation stays active and HAN records the failed attempt.                                        |
| **Automated.** Start the server with an unfinished document ingestion operation. | Startup marks the operation interrupted and records failures for the selected files still awaiting processing. |

[Document ingestion tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/documents/test_ingestion.py) · [Interrupted ingestion](12-operation-support.md#interrupted-ingestion)

## Security — Authenticity and confidentiality

HAN verifies the Studio caller's identity before dispatching an MCP request.
Expertise lookup uses the reader's current SharePoint access to determine which file annotations may support a result. [Studio authentication and expertise API](07-external-interfaces.md#studio-authentication-api)

| Check                                                                                            | Expected outcome                                                                                            |
| ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------- |
| **Automated.** Resolve a valid Studio identity token, then try an invalid or expired token.      | A valid token resolves to the identity verified by Microsoft Graph. Invalid or expired tokens are rejected. |
| **Automated.** Send an expertise request with a missing or expired identity token.               | MCP returns HTTP 401 before calling the tool.                                                               |
| **Automated.** Rank expertise with the supporting file absent from the reader's confirmed files. | Matches that depend on the file's annotation are omitted.                                                   |

[Studio authentication tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/test_studio_auth.py) · [MCP request tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/test_expertise_mcp.py) · [Expertise access test](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/infrastructure/test_expertise.py)

## Maintainability — Analysability

Operators can use an operation ID to look up an import outcome after the progress stream has ended. [Operation lookup](12-operation-support.md#find-an-operation)

| Check                                                                                                                                                              | Expected outcome                                                                                            |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------- |
| **Manual.** Save the operation ID from a document ingestion run with a failed file. Look up the outcome after the stream ends, using the identity that started it. | The saved outcome identifies the affected file and the failed processing stage.                             |
| **Automated.** Ingest two files with a recorded embedding failure for one of them, then retrieve the operation outcome.                                            | The outcome reports one success and one failure and identifies the failed file and its vectorization stage. |

[Document ingestion tests](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/tests/integration/api/routes/documents/test_ingestion.py)

## Validation limits

The automated checks cover selected HAN behavior, including the expertise access rules with controlled test data.
The manual checks require a configured HAN installation and Microsoft Graph access. The Studio check also requires the HAN integration to be configured.
Production response times, throughput, availability, and data freshness require measurements with representative data and usage.
