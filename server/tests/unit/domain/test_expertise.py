import pytest

from domain.models.expertise import (
    ExpertiseHop,
    ExpertiseLink,
    ExpertiseNode,
    ExpertiseNodeKind,
    ExpertiseWeights,
    TopicRelationship,
)
from domain.ports.expertise.search import ExpertiseSearchRequest
from domain.use_cases.expertise import find_experts


def _node(kind: ExpertiseNodeKind, name: str) -> ExpertiseNode:
    return ExpertiseNode(kind=kind, id=name)


def _link(
    source: ExpertiseNode, relationship: str, target: ExpertiseNode
) -> ExpertiseLink:
    return ExpertiseLink(source=source, relationship=relationship, target=target)


def test_finds_people_at_each_depth_and_prefers_direct_then_document_evidence() -> None:
    topic = _node("topic", "Water safety")
    document = _node("document", "Design report")
    project = _node("project", "Flood resilience")
    direct = _node("person", "Direct")
    author = _node("person", "Author")
    manager = _node("person", "Manager")
    transitive = _node("person", "Transitive")
    material = _node("document", "Evaluation")
    links = [
        _link(topic, "interest", direct),
        _link(topic, "topic_assignment", document),
        _link(topic, "topic_assignment", project),
        _link(document, "authoring", author),
        _link(project, "project_management", manager),
        _link(project, "project_material", material),
        _link(material, "authoring", transitive),
    ]

    matches = find_experts(ExpertiseSearchRequest(topic=topic.id), links)

    assert [match.person for match in matches] == [direct, author, manager, transitive]
    assert [match.score for match in matches] == pytest.approx(
        [0.6, 0.456, 0.36, 0.1728]
    )
    assert matches[-1].path == (links[2], links[5], links[6])


@pytest.mark.parametrize("via", [None, "document", "project"])
def test_topic_relationship_priority_at_each_entry_point(
    via: ExpertiseNodeKind | None,
) -> None:
    topic = _node("topic", "Water safety")
    people = [
        _node("person", name)
        for name in ("competency", "responsibility", "topic_assignment", "interest")
    ]
    links: list[ExpertiseLink] = []
    for person in people:
        intermediate = _node(via, person.id) if via is not None else person
        links.append(_link(topic, person.id, intermediate))
        if via is not None:
            relation = "authoring" if via == "document" else "project_management"
            links.append(_link(intermediate, relation, person))

    matches = find_experts(ExpertiseSearchRequest(topic=topic.id), links)

    assert [match.person for match in matches] == people
    assert matches[0].score > matches[1].score == matches[2].score > matches[3].score


def test_weights_can_disable_a_direct_type_and_favor_project_evidence() -> None:
    topic = _node("topic", "Water safety")
    document = _node("document", "Study")
    project = _node("project", "Project")
    direct = _node("person", "Direct")
    author = _node("person", "Author")
    manager = _node("person", "Manager")
    links = [
        _link(topic, "interest", direct),
        _link(topic, "topic_assignment", document),
        _link(topic, "topic_assignment", project),
        _link(document, "authoring", author),
        _link(project, "project_management", manager),
    ]
    request = ExpertiseSearchRequest(
        topic=topic.id,
        weights=ExpertiseWeights(
            direct={TopicRelationship.INTEREST: 0},
            transitive={
                ExpertiseHop.TOPIC_DOCUMENT: {"topic_assignment": 0.2},
                ExpertiseHop.TOPIC_PROJECT: {"topic_assignment": 1},
                ExpertiseHop.PROJECT_PERSON: {"project_management": 0.9},
            },
            hop_decay=0.5,
        ),
    )

    matches = find_experts(request, links)

    assert [match.person for match in matches] == [manager, author]
    assert [match.score for match in matches] == pytest.approx([0.45, 0.1])


def test_depth_limit_and_cycles_keep_one_deterministic_best_path_per_person() -> None:
    topic = _node("topic", "Water safety")
    project = _node("project", "Parent")
    child = _node("project", "Child")
    person = _node("person", "Expert")
    links = [
        _link(topic, "topic_assignment", project),
        _link(project, "project_child", child),
        _link(child, "project_parent", project),
        _link(child, "project_participation", person),
        _link(child, "project_management", person),
        _link(child, "project_management", person),
    ]
    request = ExpertiseSearchRequest(topic=topic.id, max_hops=8, limit=1)

    result = find_experts(request, links)

    assert result == find_experts(request, reversed(links))
    assert len(result) == 1
    assert result[0].path == (links[0], links[1], links[4])
    assert find_experts(ExpertiseSearchRequest(topic=topic.id, max_hops=2), links) == []


def test_omitting_an_unavailable_link_removes_its_evidence_from_ranking() -> None:
    topic = _node("topic", "Water safety")
    document = _node("document", "Design report")
    person = _node("person", "Expert")
    request = ExpertiseSearchRequest(topic=topic.id)
    link = _link(document, "authoring", person)

    assert find_experts(request, [link]) == []


def test_combines_topic_case_variants_and_keeps_stored_evidence_names() -> None:
    topic = _node("topic", "Water safety")
    variant = _node("topic", "WATER SAFETY")
    expert = _node("person", "Expert")
    colleague = _node("person", "Colleague")
    links = [
        _link(topic, "competency", expert),
        _link(variant, "competency", expert),
        _link(topic, "interest", colleague),
    ]
    request = ExpertiseSearchRequest(topic="water safety")

    matches = find_experts(request, links)

    assert matches == find_experts(request, reversed(links))
    assert [match.person for match in matches] == [expert, colleague]
    assert [match.path[0].source for match in matches] == [variant, topic]


@pytest.mark.parametrize("weight", [1.1, float("nan"), -0.5, True])
def test_rejects_out_of_range_weights(weight: float) -> None:
    with pytest.raises(ValueError, match="between 0 and 1"):
        _ = ExpertiseWeights(hop_decay=weight)


def test_rejects_relationship_weights_for_the_wrong_hop() -> None:
    with pytest.raises(ValueError, match="Unsupported relationships"):
        _ = ExpertiseWeights(transitive={ExpertiseHop.TOPIC_PROJECT: {"authoring": 1}})
