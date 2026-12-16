import pytest
from pydantic import ValidationError

from domain.models.expertise import (
    ExpertiseLink,
    ExpertiseNode,
    ExpertiseNodeKind,
    ExpertiseSearchRequest,
    ExpertiseWeights,
)
from domain.use_cases.expertise import find_experts


def _node(kind: ExpertiseNodeKind, name: str) -> ExpertiseNode:
    return ExpertiseNode(kind=kind, id=name, label=name)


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

    matches = find_experts(ExpertiseSearchRequest(topic=topic.id), links).matches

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

    matches = find_experts(ExpertiseSearchRequest(topic=topic.id), links).matches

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
    request = ExpertiseSearchRequest.model_validate(
        {
            "topic": topic.id,
            "weights": {
                "direct": {"interest": 0},
                "transitive": {
                    "topic_document": {"topic_assignment": 0.2},
                    "topic_project": {"topic_assignment": 1},
                    "project_person": {"project_management": 0.9},
                },
                "hop_decay": 0.5,
            },
        }
    )

    matches = find_experts(request, links).matches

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
    assert len(result.matches) == 1
    assert result.matches[0].path == (links[0], links[1], links[4])
    assert (
        find_experts(ExpertiseSearchRequest(topic=topic.id, max_hops=2), links).matches
        == []
    )


def test_omitting_an_unavailable_link_removes_its_evidence_from_ranking() -> None:
    topic = _node("topic", "Water safety")
    document = _node("document", "Design report")
    person = _node("person", "Expert")
    request = ExpertiseSearchRequest(topic=topic.id)
    link = _link(document, "authoring", person)

    assert find_experts(request, [link]).matches == []


@pytest.mark.parametrize(
    ("weights", "invalid_field"),
    [
        ({"direct": {"competency": 1.1}}, "competency"),
        ({"transitive": {"topic_project": {"authoring": 1}}}, "authoring"),
        (
            {"transitive": {"topic_document": {"topic_assignment": float("nan")}}},
            "topic_assignment",
        ),
        ({"hop_decay": -0.5}, "hop_decay"),
    ],
)
def test_rejects_invalid_relationship_weights(
    weights: dict[str, object], invalid_field: str
) -> None:
    with pytest.raises(ValidationError, match=invalid_field):
        _ = ExpertiseWeights.model_validate(weights)
