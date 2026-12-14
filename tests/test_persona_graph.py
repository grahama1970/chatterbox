"""Item 455: multimodal persona graph - script memories, media nodes, ToM edges, endpoint-only traversal."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import persona_graph as pg


class _Resp:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload
        self.text = str(payload)

    def json(self):
        return self._payload


class _Client:
    def __init__(self, resps):
        self.resps = list(resps)
        self.calls = []

    def post(self, path, json=None):
        self.calls.append((path, json))
        return self.resps.pop(0)


def test_compose_script_requires_every_element_interaction_and_sensation():
    text = pg.compose_script_text(
        "Cat knocks the kettle off",
        "Alex's kitchen, winter evening; stove on, kettle boiling on the front burner",
        [{"element": "Miso (grey cat)", "state": "on the counter", "interaction": "jumps at the kettle handle and knocks it off the burner",
          "senses": {"sight": "grey fur puffed, tail lashing", "sound": "clatter of the steel kettle hitting tile"}},
         {"element": "Kettle (steel, boiling water)", "state": "front burner", "interaction": "falls toward Alex, spilling boiling water over Alex's right wrist",
          "senses": {"touch": "boiling water searing the right wrist", "temperature": "stove heat and steam"}},
         {"element": "Alex", "state": "at the counter", "interaction": "scalded on the right wrist, runs to cold water",
          "senses": {"sound": "sharp yelp, faucet running"}},
         {"element": "Jordan", "state": "next room", "interaction": "drives Alex and Miso to the vet",
          "senses": {"smell": "burnt kettle steam in the car"}}],
        "Miso's paw is bandaged; Alex's wrist is wrapped.")
    assert text.startswith("SCRIPT: Cat knocks the kettle off")
    assert "Setting: Alex's kitchen" in text
    assert "- Miso (grey cat) [on the counter]: jumps at the kettle handle" in text
    assert "senses: sight=grey fur puffed, tail lashing; sound=clatter of the steel kettle hitting tile" in text
    assert "Outcome: Miso's paw is bandaged" in text
    with pytest.raises(RuntimeError):
        pg.compose_script_text("t", "s", [{"element": "Miso"}], "o")           # no interaction
    with pytest.raises(RuntimeError):
        pg.compose_script_text("t", "s", [{"element": "Miso", "interaction": "  "}], "o")
    with pytest.raises(RuntimeError):
        pg.compose_script_text("t", "s", [], "o")
    with pytest.raises(RuntimeError):
        pg.compose_script_text("t", "", [{"element": "a", "interaction": "b"}], "o")
    with pytest.raises(RuntimeError):   # a memory with no sensation is refused
        pg.compose_script_text("t", "s", [{"element": "a", "interaction": "b"}], "o")
    with pytest.raises(RuntimeError):   # unknown sense key
        pg.compose_script_text("t", "s", [{"element": "a", "interaction": "b", "senses": {"vibe": "x"}}], "o")


def test_store_media_node_upserts_media_vertex_and_validates():
    c = _Client([_Resp(200, {"collection": "persona_memory_media", "inserted": 1, "updated": 0, "errors": [], "total": 1})])
    rec = pg.store_media_node("alex", "youtube_snippet", "Kettle falls on cat",
                              "Video clip shows the kettle tipping off the burner beside the grey cat",
                              source="https://youtube.com/watch?v=abc123", start_s=12.0, end_s=19.5, client=c)
    path, body = c.calls[0]
    assert path == "/upsert" and body["collection"] == "persona_memory_media"
    doc = body["documents"][0]
    assert doc["schema"] == "persona_memory.media_node.v1" and doc["media_kind"] == "youtube_snippet"
    assert doc["persona_id"] == "alex-pentester-spyke" and doc["start_s"] == 12.0 and doc["end_s"] == 19.5
    assert "media:youtube_snippet" in doc["tags"] and "persona:alex" in doc["tags"]
    assert rec["node_id"].startswith("persona_memory_media/")
    with pytest.raises(RuntimeError):   # video snippet requires a range
        pg.store_media_node("alex", "youtube_snippet", "t", "d", source="u", client=_Client([]))
    with pytest.raises(RuntimeError):
        pg.store_media_node("alex", "video_snippet", "t", "d", start_s=5, end_s=5, client=_Client([]))
    with pytest.raises(RuntimeError):
        pg.store_media_node("alex", "hologram", "t", "d", client=_Client([]))
    with pytest.raises(RuntimeError):
        pg.store_media_node("alex", "image", "t", "  ", client=_Client([]))


def test_link_nodes_edge_shape_and_validation():
    c = _Client([_Resp(200, {"collection": "persona_memory_edges", "inserted": 1, "updated": 0, "errors": [], "total": 1})])
    rec = pg.link_nodes("persona_memory/cat-memory", "persona_memory/vet-memory", "same_character", weight=0.9,
                        rationale="Both memories are about Miso the cat; the vet trip followed the kettle burn.",
                        tom_tags=["tom:emotion:fear"], persona="alex", client=c)
    path, body = c.calls[0]
    assert path == "/upsert" and body["collection"] == "persona_memory_edges"
    edge = body["documents"][0]
    assert edge["_from"] == "persona_memory/cat-memory" and edge["_to"] == "persona_memory/vet-memory"
    assert edge["relationship_type"] == "same_character" and edge["weight"] == 0.9
    assert edge["schema"] == "persona_memory.tom_edge.v1" and "tom-edge" in edge["tags"]
    assert rec["relationship_type"] == "same_character"
    with pytest.raises(RuntimeError):   # node id must be collection/key
        pg.link_nodes("cat-memory", "persona_memory/vet", "same_character", rationale="x", client=_Client([]))
    with pytest.raises(RuntimeError):   # unknown relationship
        pg.link_nodes("persona_memory/a", "persona_memory/b", "frenemies", rationale="x", client=_Client([]))
    with pytest.raises(RuntimeError):   # rationale required
        pg.link_nodes("persona_memory/a", "persona_memory/b", "same_character", rationale=" ", client=_Client([]))


def test_upsert_documents_wraps_errors():
    with pytest.raises(RuntimeError):
        pg.upsert_documents("x", [], client=_Client([]))
    with pytest.raises(RuntimeError):
        pg.upsert_documents("x", [{"a": 1}], client=_Client([_Resp(422, {"detail": "bad"})]))
    for unacked in ({}, {"ok": True}, {"ok": False}, {"collection": "x", "inserted": 0, "updated": 0, "errors": ["e"], "total": 1},
                    {"collection": "x", "inserted": 1, "updated": 0, "errors": [], "total": 2},
                    {"collection": "x", "inserted": -1, "updated": 2, "errors": [], "total": True},
                    {"collection": "x", "inserted": 1, "updated": 0, "errors": [], "total": 1.0}):
        with pytest.raises(RuntimeError):   # any 200 without the positive ack is refused
            pg.upsert_documents("x", [{"a": 1}], client=_Client([_Resp(200, unacked)]))


def test_store_memory_script_writes_script_text_through_persona_memory(monkeypatch):
    import persona_memory as pm
    captured = {}

    def fake_store(persona, text, **k):
        captured.update({"persona": persona, "text": text, **k})
        return {"stored": True, "record_id": "pm-77"}
    monkeypatch.setattr(pm, "store_persona_story", fake_store)
    rec = pg.store_memory_script("alex", "Kitten on the stairs",
                                 "Hallway stairs, morning",
                                 [{"element": "kitten Miso", "state": "on the landing", "interaction": "ambushes bare feet",
                                   "senses": {"touch": "soft paw pads and needle claws on bare toes", "sound": "tiny skitter then a purr"}},
                                  {"element": "Alex", "state": "walking down", "interaction": "yelps and laughs",
                                   "senses": {"sound": "surprised laugh"}}],
                                 "Miso purrs after the ambush.", emotion="joy", shared_experience="kitten-feet",
                                 related_agents=["jordan"], query="kitten")
    assert captured["text"].startswith("SCRIPT: Kitten on the stairs")
    assert captured["emotion"] == "joy" and captured["related_agents"] == ["jordan"]
    assert rec["node_id"] == "persona_memory/pm-77" and rec["text"] == captured["text"]


def test_traverse_uses_list_and_by_keys_endpoints_only():
    c = _Client([
        _Resp(200, {"documents": [
            {"_from": "persona_memory/cat", "_to": "persona_memory/vet", "relationship_type": "same_character",
             "rationale": "both about Miso", "weight": 0.9, "_key": "e1"},
            {"_from": "persona_memory/cat", "_to": "persona_memory_media/img", "relationship_type": "depicts",
             "rationale": "photo of Miso", "weight": 1.0, "_key": "e2"}]}),
        _Resp(200, {"documents": []}),   # incoming edges
        _Resp(200, {"documents": [{"_id": "persona_memory/vet", "_key": "vet", "text": "vet script"}]}),
        _Resp(200, {"documents": [{"_id": "persona_memory_media/img", "_key": "img", "title": "Miso",
                                   "description": "photo", "media_kind": "image"}]}),
    ])
    out = pg.traverse("persona_memory/cat", depth=1, limit=9, client=c)
    assert c.calls[0] == ("/list", {"collection": "persona_memory_edges",
                                    "filters": {"_from": "persona_memory/cat"}, "limit": 9})
    assert c.calls[1] == ("/list", {"collection": "persona_memory_edges",
                                    "filters": {"_to": "persona_memory/cat"}, "limit": 9})
    assert c.calls[2][0] == "/recall/by-keys" and c.calls[2][1]["collection"] == "persona_memory"
    assert c.calls[3][0] == "/recall/by-keys" and c.calls[3][1]["collection"] == "persona_memory_media"
    neigh = {n["identity"]: n for n in out["neighbors"]}
    assert neigh["persona_memory/vet"]["relationship"] == "same_character"
    assert neigh["persona_memory/vet"]["text"] == "vet script"
    assert neigh["persona_memory_media/img"]["media_kind"] == "image"
    assert neigh["persona_memory_media/img"]["title"] == "Miso"
    with pytest.raises(RuntimeError):
        pg.traverse("cat", client=_Client([]))
    with pytest.raises(RuntimeError):
        pg.traverse("persona_memory/cat", depth=1, client=_Client([_Resp(500, {"detail": "x"})]))


def test_compose_script_rejects_non_string_fields():
    base = {"element": "Miso", "interaction": "jumps at the kettle", "senses": {"sight": "grey fur"}}
    with pytest.raises(RuntimeError):
        pg.compose_script_text("t", "s", [{**base, "interaction": 7}], "o")
    with pytest.raises(RuntimeError):
        pg.compose_script_text("t", "s", [{**base, "senses": {"sight": 7}}], "o")
    with pytest.raises(RuntimeError):
        pg.compose_script_text("t", "s", [{**base, "state": 3}], "o")


def test_traverse_refuses_mismatched_direction_and_contradictory_identity():
    wrong_direction = _Client([_Resp(200, {"documents": [{"_from": "persona_memory/vet", "_to": None,
                                                          "relationship_type": "same_character"}]})])
    with pytest.raises(RuntimeError):
        pg.traverse("persona_memory/cat", depth=1, client=wrong_direction)
    non_object_row = _Client([_Resp(200, {"documents": [None]})])
    with pytest.raises(RuntimeError):
        pg.traverse("persona_memory/cat", depth=1, client=non_object_row)
    contradictory = _Client([
        _Resp(200, {"documents": [{"_from": "persona_memory/cat", "_to": "persona_memory/vet",
                                    "relationship_type": "same_character"}]}),
        _Resp(200, {"documents": []}),
        _Resp(200, {"documents": [{"_id": "persona_memory/other", "_key": "vet", "text": "wrong doc"}]}),
    ])
    with pytest.raises(RuntimeError):
        pg.traverse("persona_memory/cat", depth=1, client=contradictory)
    bad_edge = _Client([_Resp(200, {"documents": [{"_from": "persona_memory/cat", "_to": "not-a-node-id",
                                                    "relationship_type": "same_character"}]})])
    with pytest.raises(RuntimeError):
        pg.traverse("persona_memory/cat", depth=1, client=bad_edge)
    missing_doc = _Client([
        _Resp(200, {"documents": [{"_from": "persona_memory/cat", "_to": "persona_memory/vet",
                                    "relationship_type": "same_character"}]}),
        _Resp(200, {"documents": []}),
        _Resp(200, {"documents": []}),   # by-keys found nothing
    ])
    with pytest.raises(RuntimeError):
        pg.traverse("persona_memory/cat", depth=1, client=missing_doc)


def test_recall_with_edges_attaches_multi_hop_neighbours(monkeypatch):
    import persona_memory as pm
    monkeypatch.setattr(pm, "recall_persona_memories", lambda persona, q, k=6, client=None: {"memories": [
        {"text": "cat memory", "record_id": "37518999490", "tags": ["persona:alex"], "edges": []}]})
    monkeypatch.setattr(pg, "traverse", lambda nid, depth=2, limit=12, client=None: {"node_id": nid, "neighbors": [
        {"identity": "persona_memory/37519021716", "relationship": "same_character"},
        {"identity": "persona_memory_media/alex-image-miso-on-the-counter", "relationship": "depicts"}]})
    out = pg.recall_with_edges("alex", "cat kettle", k=2)
    assert out[0]["record_id"] == "37518999490"
    assert [e["identity"] for e in out[0]["edges"]] == ["persona_memory/37519021716",
                                                        "persona_memory_media/alex-image-miso-on-the-counter"]
