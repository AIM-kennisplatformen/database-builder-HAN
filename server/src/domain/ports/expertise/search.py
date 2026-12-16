"""Search for expertise visible to the authenticated reader."""

from dataclasses import dataclass, field
from typing import Literal, Protocol

from domain.models.expertise import ExpertiseWeights


@dataclass(frozen=True, kw_only=True)
class ExpertiseSearchRequest:
    topic: str
    weights: ExpertiseWeights = field(default_factory=ExpertiseWeights)
    max_hops: int = 3
    limit: int = 10

    def __post_init__(self) -> None:
        topic = self.topic.strip()
        if not topic:
            raise ValueError("Expertise topic must not be blank")
        if type(self.max_hops) is not int or not 1 <= self.max_hops <= 8:
            raise ValueError("Expertise max_hops must be an integer from 1 to 8")
        if type(self.limit) is not int or not 1 <= self.limit <= 50:
            raise ValueError("Expertise limit must be an integer from 1 to 50")
        object.__setattr__(self, "topic", topic)


@dataclass(frozen=True, kw_only=True)
class ExpertiseContactChannel:
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()
    websites: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class ExpertisePerson:
    kind: Literal["person"] = "person"
    name: str | None = None
    given_name: str | None = None
    surname: str | None = None
    contact_channels: tuple[ExpertiseContactChannel, ...] = ()


@dataclass(frozen=True, kw_only=True)
class ExpertiseProject:
    kind: Literal["project"] = "project"
    name: str | None = None
    contact_channels: tuple[ExpertiseContactChannel, ...] = ()


@dataclass(frozen=True, kw_only=True)
class ExpertiseDocument:
    kind: Literal["document"] = "document"
    file_name: str
    title: str | None = None


@dataclass(frozen=True, kw_only=True)
class ExpertiseTopic:
    kind: Literal["topic"] = "topic"
    name: str


type ExpertiseEntity = (
    ExpertisePerson | ExpertiseProject | ExpertiseDocument | ExpertiseTopic
)


@dataclass(frozen=True, kw_only=True)
class ExpertiseEvidence:
    source: ExpertiseEntity
    relationship: str
    target: ExpertiseEntity


@dataclass(frozen=True, kw_only=True)
class ExpertiseMatch:
    person: ExpertisePerson
    score: float
    path: tuple[ExpertiseEvidence, ...]


@dataclass(frozen=True, kw_only=True)
class ExpertiseSearchResult:
    topic: str
    matches: list[ExpertiseMatch]
    document_coverage: Literal["complete", "partial"] | None = None


class ExpertiseSearch(Protocol):
    async def find(
        self, request: ExpertiseSearchRequest, user_id: str
    ) -> ExpertiseSearchResult: ...
