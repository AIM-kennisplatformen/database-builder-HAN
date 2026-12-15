# TypeDB

A grey-blue **E** circle marks an entity and a yellow **R** circle marks a relation. Italic names mark abstract types, and hollow arrows point to supertypes.
In the detailed diagrams, role compartments list declared roles and their player counts. Relation subtypes inherit roles, and `as` marks a specialised role.
Several entity types connected to the same role are alternatives. A count by a relation limits how often an entity can play that role.
[TypeQL migrations](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/migrations/typedb/versions)

## Domain overview

This overview connects the main domain entities through named relations.
Hours declarations have three required role players.
The detailed views show subtype roles, cardinalities, and metadata annotations.
Select the diagram to zoom in.

```plantuml
{{#include diagrams/data/typedb/domain-overview.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/domain-overview.puml}}
```

</details>

## Person identities

A keyed account-link relation connects each external account to a person.
A person can have multiple Microsoft accounts and at most one UBWFRIS account.
HAN stores Microsoft's `account_enabled` value as `is_active` on `account_link_microsoft` and uses it as an employment indicator.
An absent value means unknown.

```plantuml
{{#include diagrams/data/typedb/person-identities.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/person-identities.puml}}
```

</details>

## Contact and employment

An employment relation carries the job title. Separate contact cards may share an email address.

```plantuml
{{#include diagrams/data/typedb/contact-employment.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/contact-employment.puml}}
```

</details>

## Organisational structure

A unit can have multiple parents. The schema permits cycles.

```plantuml
{{#include diagrams/data/typedb/organization.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/organization.puml}}
```

</details>

## Projects

### Structure and identity

A child can belong to several parent projects.
IB and RHA use the same UBWFRIS project codes.
Editor-created projects use manual identifiers.
The first published project name is stored directly on the project.
Source-reported project names, statuses, and types remain available in the retained workbook rows.

```plantuml
{{#include diagrams/data/typedb/project-structure.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/project-structure.puml}}
```

</details>

### Involvement

`project_material` connects a document to a project.
`document_contribution` connects a person to a document and includes `authoring`.
`project_participation` connects a person to a project and includes `project_management`, which represents workbook managers.

```plantuml
{{#include diagrams/data/typedb/project-involvement.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/project-involvement.puml}}
```

</details>

## Hours reporting

RHA records when hours were entered, which can be later than when the work took place.
Its required booking unit may differ from the employee's employing unit.
The child project and main department are included when their source codes differ from the row's project and booking unit.
IB remaining hours come from the workbook. Choose which snapshots to use before summing figures across overlapping exports. [Workbook fields and semantics](../data-sources/ubwfris.md#how-han-uses-the-data)

```plantuml
{{#include diagrams/data/typedb/hours-reporting.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/hours-reporting.puml}}
```

</details>

## Annotations

A contact card plays the `contact_channel:information` role in exactly one channel. TypeDB migration `008` applies that constraint to existing schemas and requires existing cards to satisfy it. [Contact-card migration](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/typedb/versions/008.tql)

A SharePoint document can be annotated before ingestion.
Editor annotations are saved in PostgreSQL for later publication to the knowledge graph. [Saved annotations](09-data.md#saved-annotations) · [Document identity and processing state](adr/ADR-010-document-processing-state.md) · [Planned editor interface](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20)

### Topics

People, projects and documents can share a topic, such as data management.

```plantuml
{{#include diagrams/data/typedb/topics.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/topics.puml}}
```

</details>

### Metadata

Each metadata entry adds one text key and value to a person, project, document, topic, or contribution of any subtype. Publication records the latest editor and revision timestamp on the entry.

```plantuml
{{#include diagrams/data/typedb/metadata.puml}}
```

<details>
<summary>View PlantUML source</summary>

```text
{{#include diagrams/data/typedb/metadata.puml}}
```

</details>

## Source evidence

Graph facts that participate in PostgreSQL source tracking expose a `provenance_id`.
The PostgreSQL `fact_type` and `fact_id` fields identify the graph type and its provenance value.
Account source evidence belongs to the account-link relation.
Workbook row facts retain their snapshot and row references in PostgreSQL.
[Graph provenance storage](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/postgres/versions/013_graph_provenance.py) · [Workbook fact support view](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/postgres/versions/014_workbook_resolution.py)

## Schema replacement

Migrations `001`–`005` retain the historical schema definitions.
Migration `006` removes that schema, and `007` defines the current graph model.
This replacement requires an empty graph database and source re-ingestion.
A database with the earlier `006`–`013` revisions requires a fresh graph database with its migration ledger recreated.
[Migration runner](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/typedb/migrate.py)
