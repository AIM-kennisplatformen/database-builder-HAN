# Software Guidebook

Start with [Context](01-context.md) and the [Functional Overview](02-functional-overview.md) to see what HAN does and who uses it.
Use [Software Architecture](06-software-architecture.md) to trace a workflow across processes and stores, and [Code](08-code.md) to find where a responsibility belongs in the source tree.

| I need to…                                                       | Start here                                                                                                       |
| ---------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| Understand quality goals and constraints                         | [Quality Attributes](03-quality-attributes.md), [Constraints](04-constraints.md), [Principles](05-principles.md) |
| Find an API contract or import format                            | [External Interfaces](07-external-interfaces.md)                                                                 |
| Trace a stored fact or passage to its origin                     | [Data](09-data.md)                                                                                               |
| Start the local stack or inspect a failed import                 | [Infrastructure](10-infrastructure.md), [Operation and Support](12-operation-support.md)                         |
| Find build and publishing workflows                              | [Deployment](11-deployment.md)                                                                                   |
| Find an architectural decision and see whether it is implemented | [Decision Log](13-decision-log.md)                                                                               |

## Maintaining the guidebook

Record context that the code cannot show, such as stakeholder requirements, scope boundaries, agreed decisions, and findings from real data or tenant validation.
Use sources that readers can find in the repository or online.
Keep the reasons behind significant choices, including the constraints that shaped them, the alternatives the team considered, and the trade-offs it accepted when the project record supports them.
Use short maps and links when information is spread across routes, adapters, schemas, or tests.
Link to the owning source for exact contracts, fields, settings, and versions.

Distinguish current behavior, accepted designs, and open work.
In an ADR, record the choice and its evidence. Leave the reasoning section empty when the evidence establishes only what was chosen.
