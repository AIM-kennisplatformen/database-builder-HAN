# Publications

## OpenAlex

OpenAlex is a public index of scholarly work, including journal articles, conference papers, books, preprints, and datasets. A work record can provide a title, publication date and type, DOI, authors and their institutional affiliations, topics, keywords, citation counts, and links to available copies. Abstracts and downloadable full text are available for some works. [OpenAlex work fields](https://help.openalex.org/data/works/attributes/) · [OpenAlex authorships](https://help.openalex.org/data/authorships/)

The API supports searching and filtering works, including by institutional affiliation. OpenAlex offers a free API allowance and a free quarterly data snapshot. Higher API usage and daily synchronisation are paid options. [OpenAlex API](https://help.openalex.org/api/) · [OpenAlex pricing](https://help.openalex.org/access/pricing/) · [OpenAlex snapshots and sync](https://help.openalex.org/access/sync/)

We found around 900 HAN publications in OpenAlex. The records we found were scientific publications, which make up a small part of HAN's publication output. The limited coverage and pricing for the access we considered made OpenAlex unsuitable for this project. The other public sources we evaluated had similar coverage and cost limitations.

## SURFsharekit

SURFsharekit is a repository that educational institutions use to deposit research publications, student theses, and teaching materials. Publication records can link files or URLs to metadata such as the title, summary, publication date, authors, keywords, and DOI where available. Institutions can share records with a specific group or publish them through services such as Publinova and the HBO Kennisbank. [SURFsharekit service overview](https://www.surf.nl/en/services/publishing/surfsharekit) · [SURFsharekit publication fields](https://servicedesk.surf.nl/wiki/spaces/WIKI/pages/102836861/Materiaal%2Btoevoegen)

HAN is a SURF partner and uses SURFsharekit as its required publication repository. We found more than 4,000 HAN publications there, with themes and keywords linked to the records. Those links could support colleague discovery by connecting a topic to a publication and its authors, where an author can be reliably matched to a HAN colleague.

SURFsharekit provides APIs for external systems to retrieve records. We could not obtain API access for this project. An Excel export was offered, and its field list remains unverified. [SURFsharekit integration documentation](https://servicedesk.surf.nl/wiki/spaces/WIKI/pages/214958158/Infrastructuur)

## Project decision

We chose to prioritize the project metadata annotation interface within the internship. This lets users add project context to SharePoint documents through group defaults and file-level overrides. Publication import was deferred. [Project metadata annotation issue](https://github.com/AIM-kennisplatformen/database-builder-HAN/issues/20)
