# TypeDB

A grey-blue **E** circle marks an entity and a yellow **R** circle marks a relation. Italic names mark abstract types, and hollow arrows point to supertypes.
In the detailed diagrams, role compartments list declared roles and their player counts. Relation subtypes inherit roles, and `as` marks a specialised role.
Several entity types connected to the same role are alternatives. A count by a relation limits how often an entity can play that role.
[TypeQL migrations](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/migrations/typedb/versions)

## Domain overview

This overview connects the main domain entities through named relations.
Both hours declaration types require a person, project, and cost centre. RHA also requires a booking unit.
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
HAN stores Microsoft's `accountEnabled` value as `is_active` on `account_link_microsoft`.
It describes whether the Microsoft account is enabled. An absent value means unknown. [Profile publication](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/src/infrastructure/employees/store/profile_publication.py)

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
`project_participation` connects a person to a project and includes `project_management`.
Management links can come from workbook rows or editor annotations.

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

A contact card plays the `contact_channel:information` role in exactly one channel. [Contact-card constraint](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/typedb/versions/008.tql)

A SharePoint document can be annotated before ingestion.
HAN publishes file and standalone annotations to the knowledge graph and records the committed snapshots in PostgreSQL. [Annotation publication](09-data.md#annotation-publication) · [Document identity and processing state](adr/ADR-010-document-processing-state.md)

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

Imported graph facts with a `provenance_id` can be traced through the PostgreSQL `fact_type` and `fact_id` fields.
Account evidence belongs to the account-link relation, and workbook row evidence records the snapshot and worksheet row.
Annotation publication tracks fact support separately by file or standalone annotation. [Provenance lookups](09-data.md#where-to-look)

## Schema migrations

Migration `007` defines the graph model. Migration `008` constrains contact cards to one contact channel, and `009` adds editor metadata.
The migration runner applies the ordered TypeQL files and records the applied revisions in TypeDB. [TypeQL migrations](https://github.com/AIM-kennisplatformen/database-builder-HAN/tree/main/server/migrations/typedb/versions) · [Migration runner](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/server/migrations/typedb/migrate.py)
