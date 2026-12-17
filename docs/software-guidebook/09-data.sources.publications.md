# Publications

OpenAlex and SURFsharekit are possible sources of information about HAN publications.
HAN currently imports publication data from neither source.

## OpenAlex

OpenAlex is a public index of scholarly work, including journal articles, conference papers, books, preprints, and datasets. A work record can provide a title, publication date and type, DOI, authors and their institutional affiliations, topics, keywords, citation counts, and links to available copies. Abstracts and downloadable full text are available for some works. [OpenAlex work fields](https://help.openalex.org/data/works/attributes/) · [OpenAlex authorships](https://help.openalex.org/data/authorships/)

### Pricing

Prices below are in US dollars and were checked on 4 December 2026.
OpenAlex releases its metadata under CC0 and offers a free quarterly snapshot. Its API has a free daily usage allowance, with prepaid usage and annual plans for higher volumes or synchronisation. [OpenAlex pricing](https://help.openalex.org/access/pricing/) · [Snapshot and sync options](https://help.openalex.org/access/sync/)

| Access option | Price                         | API budget or entitlement                                                                                 |
| ------------- | ----------------------------- | --------------------------------------------------------------------------------------------------------- |
| Free          | $0                            | $0.10/day without a key or $1/day with a free account and API key.                                        |
| Prepaid usage | Buy credits in $1 increments. | Used after the daily free allowance runs out. Credits expire three months after the most recent purchase. |
| Member        | $5,000/year                   | $20/day in API usage.                                                                                     |
| Member+       | $10,000/year                  | $100/day in API usage, plus daily snapshots and API change filters.                                       |
| Partner       | From $20,000/year             | From $200/day in API usage, plus daily snapshots and API change filters.                                  |

Single-record API lookups by ID or DOI are free.
The rates per 1,000 calls are $0.10 for list and filter requests, $1 for standard keyword or semantic searches, and $10 for cached PDF downloads. [API operation rates](https://help.openalex.org/access/example-costs/)

For scale, listing 900 records by institutional affiliation at 100 results per page would take about nine requests and use about $0.0009 of API budget, within the free daily allowance.
Keeping a local copy current using the provider's change filters requires Member+ or Partner. [API operation rates](https://help.openalex.org/access/example-costs/) · [API sync filters](https://help.openalex.org/access/sync/)

### Reliability and coverage

OpenAlex aggregates records from sources such as Crossref, DataCite, PubMed, and repositories.
It also derives fields by matching author profiles, mapping affiliation strings to Research Organization Registry (ROR) records, and classifying topics from titles and abstracts.
Affiliation matching can miss an institution or assign the wrong one, so a filter on HAN affiliation can omit relevant works. [How OpenAlex builds its data](https://help.openalex.org/data/how-its-built/) · [Affiliation matching limitations](https://help.openalex.org/access/fixing-errors/affiliations/)

OpenAlex's November 2026 audit estimated 97.1% precision and 91.6% recall for assigning works to researchers' main profiles, based on a language-model review of 2,640 profiles.
The estimate measures author profile matching within OpenAlex.
For colleague discovery, confirm the author's identity using a verified ORCID or HAN's records, and check the affiliation on the publication or its source record before linking the work to a colleague. [Author disambiguation and audit method](https://help.openalex.org/data/authors/disambiguation/)

A 2025 study found comparable coverage of references to indexed works across OpenAlex, Scopus, and Web of Science in a set of 16.8 million publications shared by all three.
It also found fewer abstracts and examples of misassigned ORCIDs in OpenAlex.
The comparison used 2023 data from the shared corpus. Current coverage of HAN's output requires a separate assessment. [Independent reference and metadata coverage study](https://link.springer.com/article/10.1007/s11192-025-05293-3)

### Data freshness

OpenAlex rebuilds its data nightly and says most corrections appear in its API within one to two days.
New works depend on when publishers or repositories supply the metadata and when OpenAlex harvests it.
The free snapshot is released quarterly, while Member+ and Partner provide daily snapshots and API filters for newly added or changed records. [Correction timing](https://help.openalex.org/how-to/when-corrections-go-live/) · [How works get indexed](https://help.openalex.org/how-to/getting-indexed/) · [Snapshot and sync options](https://help.openalex.org/access/sync/)

For a work, `publication_date` describes the publication, `created_date` records when OpenAlex first indexed it, and `updated_date` records changes to the OpenAlex record.
A recent `updated_date` can reflect a new citation to an older work. [Work attributes](https://help.openalex.org/data/works/attributes/) · [Provenance timestamps](https://help.openalex.org/data/common-attributes/)

### HAN assessment

In the project assessment, we found around 900 HAN publications in OpenAlex. The records we found were scientific publications, which make up a small part of HAN's publication output. The limited coverage and pricing for the access we considered made OpenAlex unsuitable for this project. The other public sources we evaluated had similar coverage and cost limitations.

## SURFsharekit

SURFsharekit is a repository that educational institutions use to deposit research publications, student theses, and teaching materials. Publication records can link files or URLs to metadata such as the title, summary, publication date, authors, keywords, and DOI where available. Institutions can share records internally or through public channels. [SURFsharekit service overview](https://www.surf.nl/en/services/publishing/surfsharekit) · [SURFsharekit publication fields](https://servicedesk.surf.nl/wiki/spaces/WIKI/pages/102836861/Materiaal%2Btoevoegen)

### Reliability and coverage

HAN requires its publications to be deposited in SURFsharekit, which makes the repository the authoritative source for HAN's institutional publication records.
HAN's annual reports document the move from Metis in 2024 and the continuation of the institution-wide rollout in 2026. [HAN Annual Report 2024](https://www.han.nl/over-de-han/organisatie/jaarverslag-en-verantwoording/81695-HAN-Jaarverslag-2024_Bestuurverslag.pdf#page=64) · [HAN Annual Report 2025](https://www.han.nl/over-de-han/organisatie/jaarverslag-en-verantwoording/85606-HAN-Jaarverslag-2025_Bestuursverslag.pdf#page=50)

SURFsharekit uses structured metadata and role-based publishing permissions. Site managers and support staff can review submitted records, and institutions can configure permissions and metadata templates.
The deposit requirement gives HAN a direct way to register and correct its output. Actual coverage still depends on deposits being made, and metadata accuracy depends on how records are entered, migrated, and reviewed.
Use the repository record as evidence of HAN registration. For a claim about peer review or the version of record, check the publisher or venue. [SURFsharekit roles and permissions](https://servicedesk.surf.nl/wiki/spaces/WIKI/pages/102836826/Rechten%2Btoekennen) · [SURFsharekit workflow](https://servicedesk.surf.nl/wiki/spaces/WIKI/pages/102826627/SURFsharekit) · [SURFsharekit metadata infrastructure](https://servicedesk.surf.nl/wiki/spaces/WIKI/pages/214958158/Infrastructuur)

### Data freshness

Current coverage depends on the time between publication, deposit, any required review, and release to the selected channel.
SURFsharekit distinguishes drafts and submissions awaiting review from published records, and published records may be open, internal, or archived.
File access is set separately, so public metadata can be visible while the full text is restricted or under embargo. [SURFsharekit record statuses](https://servicedesk.surf.nl/wiki/spaces/WIKI/pages/102836830/Statussen) · [SURFsharekit file access and embargoes](https://servicedesk.surf.nl/wiki/plugins/viewsource/viewpagesrc.action?pageId=111706186)

The project assessment does not establish how soon HAN's publications are registered after release.
An Excel export represents the records available at export time, so record the export date separately from the publication dates when assessing freshness.

### HAN assessment

In the project assessment, we found more than 4,000 HAN publications in SURFsharekit, with themes and keywords linked to the records. Those links could support colleague discovery by connecting a topic to a publication and its authors, where an author can be reliably matched to a HAN colleague.

SURFsharekit provides APIs for external systems to retrieve records. We could not obtain API access for this project. An Excel export was offered, and its field list remains unverified. [SURFsharekit integration documentation](https://servicedesk.surf.nl/wiki/spaces/WIKI/pages/214958158/Infrastructuur)

## Project decision

We chose to prioritize the project metadata annotation interface within the internship. This lets users add project context to SharePoint documents through group defaults and file-level overrides. Publication import was deferred.
