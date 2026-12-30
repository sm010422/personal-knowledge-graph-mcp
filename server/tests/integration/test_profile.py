from datetime import date, timedelta

import pytest

from pkg_mcp.formatting import render_profile
from pkg_mcp.repository import KnowledgeGraph
from pkg_mcp.schema import EntityType, RelationType

pytestmark = pytest.mark.integration


@pytest.fixture
async def graph(kg: KnowledgeGraph) -> KnowledgeGraph:
    await kg.upsert_entity(
        EntityType.PERSON, "Alex", {"isSelf": True, "role": "backend developer", "city": "Seoul"}
    )
    await kg.upsert_entity(EntityType.PERSON, "Sam")
    await kg.upsert_entity(EntityType.PROJECT, "Orbit", {"status": "active", "summary": "궤도"})
    await kg.upsert_entity(EntityType.PROJECT, "Ledger", {"status": "paused"})
    await kg.upsert_entity(EntityType.TECHNOLOGY, "Kubernetes")
    await kg.upsert_entity(EntityType.TECHNOLOGY, "Redis")
    await kg.upsert_entity(EntityType.TECHNOLOGY, "Rust")
    await kg.upsert_entity(EntityType.TECHNOLOGY, "Unused")
    await kg.upsert_entity(EntityType.ORGANIZATION, "Acme")
    await kg.upsert_entity(EntityType.ORGANIZATION, "OldCo")
    await kg.upsert_entity(EntityType.DECISION, "Neo4j over Postgres")
    await kg.upsert_entity(EntityType.GOAL, "Get a backend job", {"status": "active"})
    soon = (kg.today() + timedelta(days=3)).isoformat()
    await kg.upsert_entity(EntityType.EVENT, "Acme interview", {"date": soon})
    await kg.upsert_entity(EntityType.EVENT, "Far away", {"date": "2099-01-01"})

    await kg.add_relation("Orbit", RelationType.USES, "Kubernetes")
    await kg.add_relation("Ledger", RelationType.USES, "Kubernetes")
    await kg.add_relation("Ledger", RelationType.USES, "Redis")
    await kg.add_relation("Alex", RelationType.KNOWS, "Rust")
    await kg.add_relation("Alex", RelationType.APPLIED_TO, "Acme", {"status": "interview"})
    await kg.add_relation("Alex", RelationType.WORKED_AT, "OldCo", valid_from=date(2024, 1, 1))
    await kg.end_relation("Alex", RelationType.WORKED_AT, "OldCo", valid_to=date(2025, 1, 1))
    await kg.add_relation("Orbit", RelationType.HAS_DECISION, "Neo4j over Postgres")
    await kg.add_relation("Acme interview", RelationType.CONCERNS, "Acme")
    return kg


async def test_profile_sections(graph: KnowledgeGraph) -> None:
    profile = await graph.profile()

    assert profile.me is not None and profile.me.name == "Alex"
    assert profile.project_total == 2
    assert [(t.name, t.project_count, t.known) for t in profile.technologies] == [
        ("Kubernetes", 2, False),
        ("Redis", 1, False),
        ("Rust", 0, True),
    ]
    # Ended affiliations are left out.
    assert [(a.relation, a.organization.name) for a in profile.affiliations] == [
        (RelationType.APPLIED_TO, "Acme")
    ]
    assert profile.decisions[0].projects == ["Orbit"]
    assert [e.name for e in profile.events] == ["Acme interview"]

    text = render_profile(profile)
    assert "**Alex**" in text
    assert "role: backend developer" in text
    assert "Seoul" not in text  # only allowlisted Person keys reach the digest
    assert "APPLIED_TO Acme {status: interview}" in text
    assert "Kubernetes (2), Redis (1), Rust (knows)" in text
    assert "OldCo" not in text


async def test_profile_limits(graph: KnowledgeGraph) -> None:
    profile = await graph.profile(project_limit=1, technology_limit=1)
    assert len(profile.projects) == 1 and profile.project_total == 2
    assert len(profile.technologies) == 1


async def test_lone_person_without_flag(kg: KnowledgeGraph) -> None:
    await kg.upsert_entity(EntityType.PERSON, "Solo")
    assert (await kg.profile()).me.name == "Solo"  # type: ignore[union-attr]


async def test_ambiguous_people_without_flag(kg: KnowledgeGraph) -> None:
    await kg.upsert_entity(EntityType.PERSON, "A")
    await kg.upsert_entity(EntityType.PERSON, "B")
    profile = await kg.profile()
    assert profile.me is None
    assert "No Person with isSelf=true" in render_profile(profile)


async def test_empty_graph(kg: KnowledgeGraph) -> None:
    profile = await kg.profile()
    assert profile.me is None and profile.projects == [] and profile.entity_total == 0
