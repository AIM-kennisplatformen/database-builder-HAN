# Functional Overview

The current priorities for the local Studio demonstration are SharePoint project and passage search and expert discovery.
The [Context chapter](01-context.md) shows the actors and system boundaries.

## Data Scope

External data is limited to the fields and content the current ingestion code already reads.

- [Microsoft Graph employee profiles](../data-sources/msgraph/employees.md) supply identity, work contact details, employment context, and self-reported skills, responsibilities, and interests.
- [Teams and SharePoint files](../data-sources/msgraph/documents.md) supply file metadata and searchable passages from selected files.
- [UBW FRIS workbooks](../data-sources/ubwfris.md) supply project and employee associations and reported hour figures from IB and RHA exports. Available workbooks are demo data.

The planned [SharePoint project annotation interface](#sharepoint-project-annotation-journey) is the sole source of additional data. Editors enter project titles, descriptions, topic tags, and project links or exclusions for inventoried files.

## Core Capabilities

1. **Search SharePoint for projects and passages**
   - The planned Studio workflow lets HAN staff ask about projects or find passages that answer a question. Results come from Teams and SharePoint files the staff member can currently access.
   - See the [SharePoint Search Journey](#sharepoint-search-journey) and [issue #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21).
2. **Find colleagues by topic**
   - Authenticated HAN staff will be able to find contactable colleagues with a source-backed match reason and a clear connection type.
     A stakeholder discussion confirmed this goal and the candidate data points.
     Source coverage and match quality still need validation.
   - Key workflow: [Expert Discovery Journey](#expert-discovery-journey).
3. **Find related HAN projects**
   - Staff will be able to inspect projects related to a topic to judge whether a new project in that area makes sense.
     A stakeholder discussion confirmed this goal.
     Project discovery will use the project information available from the workbooks and editor annotations.
   - Key workflow: [Project Discovery Journey](#project-discovery-journey).
4. **Annotate SharePoint projects**
   - An authorized editor will be able to describe a project and link it to Teams and SharePoint files so staff can find the project and its source files in Studio.
   - See the [SharePoint Project Annotation Journey](#sharepoint-project-annotation-journey).

## Feature Summary

| Feature                       | Description                                                                          | Status      |
| ----------------------------- | ------------------------------------------------------------------------------------ | ----------- |
| SharePoint search             | Find project context and cited passages from files the reader can access.            | Planned     |
| Expert discovery              | Find colleagues relevant to a topic, with contact details and source-backed reasons. | Planned     |
| Project discovery             | Find related HAN projects and inspect their context.                                 | Planned     |
| SharePoint document ingestion | Index selected Teams and SharePoint files with source references.                    | Implemented |
| SharePoint annotation         | Edit annotations, copy team defaults, and save multiple file annotations to TypeDB.  | Implemented |
| Standalone annotation         | Add projects, people, topics, and their relationships in a shared workspace.         | Implemented |
| Personal project hours        | Review hours spent and remaining allocation on projects.                             | Unscheduled |
| Colleague capacity            | Check a colleague's available capacity.                                              | Unscheduled |
| Team billability              | Review billability for a team.                                                       | Unscheduled |

Stakeholder discussion confirmed the three HR-related user goals and candidate data points.
The demonstration can exercise import of reported hours with demo workbooks.
Calculating remaining allocation from booked hours requires the applicable allocation, and answering a weekly capacity question requires capacity data for that period.
Future work on any of these journeys needs to validate source semantics and who can view individual or team figures. [Earlier scope and validation notes](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/efc6188b51c82b06efa0ec4d7669bfbb3dcdacba/docs/software-guidebook/02-functional-overview.md#key-screens) · [Interpreting workbook evidence](09-data.md#interpreting-source-evidence)

## User Journeys

These journeys describe the intended behavior of the planned capabilities above.

### SharePoint Search Journey

1. An authenticated HAN staff member asks in Studio about a project or for passages that answer a question.
2. Before retrieving project context or passages, the service checks the staff member's current file access through Microsoft Graph using their delegated identity.
3. Studio returns verified project links with their source references or relevant passages with a SharePoint link and the best available source location, such as a page or worksheet.
4. If Graph verifies only some files, Studio reports the limited coverage and uses only the verified files. A failed access check or identity mismatch returns an explicit error and withholds document data.

The [document ingestion API](sharepoint-documents/ingestion.md) is implemented and its acceptance checklist is complete in [issue #19](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/19).
Project links depend on the planned [SharePoint Project Annotation Journey](#sharepoint-project-annotation-journey).
The delegated Graph lookup still needs validation in the HAN tenant, and the Studio integration is tracked in [issue #21](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/21).

### Expert Discovery Journey

1. An authenticated HAN staff member asks in a locally run Studio instance for colleagues relevant to a topic or work problem.
2. Studio requests graph context through the HAN MCP server and conveys which authenticated user made the request.
3. The response presents a list of relevant colleagues. Each visible result has a name, work email address, a reason for the match, and a traceable source for its connection to the topic.
4. The result identifies the evidence behind the match, such as a self-reported skill, responsibility, or interest from the employee profile or a traceable project association. Department and function are valuable additional context when available.
5. The staff member uses the information to decide whom to contact outside the system.

A source-backed explanation is required for each match.
A colleague without enough information to contact them is omitted from staff-facing results.
The list need not be ranked.

The local demonstration still needs to validate coverage, available links between records, and match quality using the data above.
The MCP identity and authorization design remains open under [issue #17](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/17).

### Project Discovery Journey

1. An authenticated HAN staff member asks in Studio which projects exist related to a topic.
2. Studio requests graph context through the HAN MCP server and conveys which authenticated staff member made the request.
3. The response lists relevant projects with a title, a reason for the match, and a traceable source for the connection to the topic. It includes a description and topic tags when supplied by an editor and relevant workbook details when available.
4. The staff member uses the information to decide whether a new project in that topic makes sense.

### SharePoint Project Annotation Journey

The interface lists the groups returned for the signed-in Graph operator and shows drives with names.
Opening a drive or folder loads its contents on demand. [Browsing API](07-external-interfaces.md#annotation-browsing-api)

The team page can also start ingestion for selected files and folders and follow the operation. [Start ingestion](sharepoint-documents/selection-and-api.md#start-ingestion-from-the-annotation-interface)

Open the side panel from **Edit team defaults** or **Edit** beside a file or folder.
Checking an individual file for ingestion also opens its annotation with the file's Document and optional title ready to edit.
Select an entity to see the relations it can play, then use an existing entity or create one inline where the relation permits it. [Annotation editing API](07-external-interfaces.md#annotation-editing-api)
Existing entities can be linked and given new annotation metadata. Their existing fields are read-only. Reopening an annotation looks up the current names of linked entities.
A contact card is edited inside its contact channel after selecting a person, project, or organization as the owner.

**Fill empty sections** fills entities and relations independently.
When copied relations need local entities, the editor includes the referenced entities even if the entities section already has values.
**Replace all values** uses both sections from the team defaults.
A file copy updates the draft in the browser.
A folder copy asks for confirmation, then saves folder templates and stages descendant file drafts in the browser for review. [Editor](https://github.com/AIM-kennisplatformen/database-builder-HAN/blob/main/client/src/annotations/AnnotationPanel.tsx)

Use **Defaults** beside a drive or **Edit document defaults** in a folder's editor to suggest project material, document contribution, authoring, and topic assignment for its documents. Each relation type comes from the nearest ancestor that defines it. The document editor previews the suggestions and their source. **Copy** and **Copy all** stage the selected relations in the browser draft, then **Save annotation** publishes them. New people and projects created in a default carry the same identity when copied into multiple documents.

**Save annotation** writes the open file's annotation to TypeDB.
The file tree marks browser drafts and failed saves. All drafts are selected for batch saving by default. Uncheck any draft to save only the remaining selection.
Files save independently, and drafts that fail remain available for correction or retry. Delete a saved annotation or template from its editor. Deleting a document default changes future suggestions. Annotations already copied and saved stay published until their own editor changes or deletes them.
The Document shown in a file annotation represents the open file. Relation pickers can link existing entities.
Saving again replaces the contribution from that file and retains facts supported by other sources.
The effective project-default workflow is planned. [Annotation publication](09-data.md#annotation-publication)

1. An editor selects a group with inventoried Teams or SharePoint files and enters a project title, description, and topic tags.
2. The editor sets or updates the group's default project. For an individual file, the editor can override the default with a different project or exclude the file from project linking.
3. Before saving, the service checks the editor's current group membership and, for individual file edits, current access to the file.
4. The interface shows the effective project link or exclusion and indicates when a file inherits the group default. The system records who made the change and when.

The planned Studio search uses the effective project links and their source references when answering questions about projects.
The [annotation requirements in issue #20](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20) define this workflow.

### Standalone Annotation Journey

Open **Standalone annotations** from the app navigation to create or open a named draft. The workspace is shared across teams.
Select a project, person, or topic, then add its supported relations. An existing organization can own a contact channel or play the employer role in an employment relation.
While editing, changes are cached in the browser. **Save annotation** writes the contribution to TypeDB under the annotation's identity. [Standalone annotation API](07-external-interfaces.md#standalone-annotation-api)

## Domain Glossary

| Term                 | Definition                                                                                                                                                                                                                  |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Expertise connection | A sourced association between a colleague and a topic, such as a recorded skill or participation in a related project. A project association does not by itself establish that the colleague has a verified personal skill. |
| Document             | A SharePoint file identified by its drive and item IDs that can be annotated before ingestion. [Annotation schema](09-data.typedb.md#annotations)                                                                           |
| Project annotation   | An editor's project title, description, and topic tags, together with the rules that link inventoried files to the project.                                                                                                 |
