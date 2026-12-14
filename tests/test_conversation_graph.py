"""Item 459: conversation-end analyze -> node graph pass."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import conversation_graph as cg


FACT = {
    "persona": "alex", "title": "The car on vet night", "setting": "Subaru Outback, curb outside the building",
    "elements": [{"element": "Outback", "state": "frosted windshield",
                  "interaction": "carries Miso and Alex to the vet", "senses": {"touch": "cold seat"}}],
    "outcome": "Jordan drives it to the vet and home", "emotion": "fear", "shared_experience": "vet-night-car",
    "related_agents": ["jordan"], "links_to": ["37519021716"], "relationship": "related_experience",
}


def test_extract_new_facts_parses_model_json():
    seen = {}

    def expert(model, prompt, allow_metered=False):
        seen["model"] = model
        seen["prompt"] = prompt
        return '{"facts": [{"persona": "alex", "title": "t"}]}'
    facts = cg.extract_new_facts([{"speaker": "alex", "text": "what car did you drive?"}],
                                 {"alex": [{"record_id": "r1", "text": "vet script"}]}, expert=expert)
    assert facts == [{"persona": "alex", "title": "t"}]
    assert "what car did you drive" in seen["prompt"] and "vet script" in seen["prompt"]
    with pytest.raises(RuntimeError):
        cg.extract_new_facts([{"speaker": "alex", "text": "x"}], {}, expert=lambda m, p, allow_metered=False: '{"x": 1}')


def test_extract_new_facts_empty_transcript_returns_empty():
    assert cg.extract_new_facts([], {}) == []


def test_validate_fact_rejects_bad_shapes():
    cg._validate_fact(FACT, ["alex", "jordan"])
    for bad in ({**FACT, "persona": "sparta"}, {**FACT, "title": ""}, {**FACT, "elements": []},
                {**FACT, "elements": [{"element": "x"}]}, {**FACT, "relationship": "frenemies"},
                {**FACT, "links_to": "r1"}, {**FACT, "related_agents": "jordan"}, "not-a-dict"):
        with pytest.raises(RuntimeError):
            cg._validate_fact(bad, ["alex", "jordan"])


def test_graph_conversation_stores_scripts_and_links_existing_memories():
    stored, links = [], []

    def fake_store(persona, title, setting, elements, outcome, **k):
        stored.append(title)
        return {"stored": True, "record_id": "new-1", "node_id": "persona_memory/new-1"}

    def fake_link(f, t, rel, **k):
        links.append((f, t, rel))
        return {"edge_id": f"persona_memory_edges/{rel}"}

    out = cg.graph_conversation(
        turns=[{"speaker": "alex", "text": "what car did you drive?"}, {"speaker": "jordan", "text": "my outback"}],
        personas=["alex", "jordan"],
        expert=lambda m, p, allow_metered=False: '{"facts": [' + __import__("json").dumps(FACT) + ']}',
        recall=lambda p, q: [{"record_id": "37519021716", "text": "SCRIPT: Vet trip after the kettle burn"}],
        store_script=fake_store, link=fake_link)
    assert stored == ["The car on vet night"]
    assert links == [("persona_memory/37519021716", "persona_memory/new-1", "related_experience")]
    assert out["created"][0]["record_id"] == "new-1" and out["edges"] == ["persona_memory_edges/related_experience"]


def test_graph_conversation_links_to_top_memory_when_links_to_empty():
    links = []
    fact = {**FACT, "links_to": []}
    cg.graph_conversation(
        turns=[{"speaker": "alex", "text": "hi"}], personas=["alex"],
        expert=lambda m, p, allow_metered=False: '{"facts": [' + __import__("json").dumps(fact) + ']}',
        recall=lambda p, q: [{"record_id": "top-1", "text": "top memory"}],
        store_script=lambda *a, **k: {"stored": True, "record_id": "new-2", "node_id": "persona_memory/new-2"},
        link=lambda f, t, rel, **k: links.append((f, t, rel)) or {"edge_id": "e"})
    assert links == [("persona_memory/top-1", "persona_memory/new-2", "related_experience")]


def test_graph_conversation_no_facts_creates_nothing():
    out = cg.graph_conversation(turns=[{"speaker": "alex", "text": "hi"}], personas=["alex"],
                                expert=lambda m, p, allow_metered=False: '{"facts": []}',
                                recall=lambda p, q: [{"record_id": "r1", "text": "x"}])
    assert out["created"] == [] and out["edges"] == [] and out["facts"] == 0
