"""Item 454: persona memory recall, delivery, on-demand story store, MEMORY: reply parsing, sweep."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import persona_memory as pm
import audible_exchange as ae
import audible_memory as am


class _Resp:
    def __init__(self, status=200, payload=None, text=None):
        self.status_code = status
        self._payload = payload
        self.text = text if text is not None else str(payload)

    def json(self):
        return self._payload


class _Client:
    def __init__(self, post_resps=None, get_resps=None):
        self.post_resps = list(post_resps or [])
        self.get_resps = list(get_resps or [])
        self.calls = []

    def post(self, path, json=None):
        self.calls.append(("post", path, json))
        return self.post_resps.pop(0)

    def get(self, path, params=None):
        self.calls.append(("get", path, params))
        return self.get_resps.pop(0)


def test_recall_uses_persona_id_and_parses_items():
    c = _Client(post_resps=[_Resp(200, {"items": [
        {"_key": "k1", "data": {"retrieval_text": "Alex has a grey cat named Miso.", "persona_id": "alex-pentester-spyke",
                                 "record_type": "tom_observation", "tags": ["persona:alex", "tom:emotion:fear"],
                                 "edges": [{"to": "jordan-compliance-spyke"}]}},
        {"_key": "k2", "text": "Jordan's favorite tea is lapsang souchong.", "tags": ["persona:alex"]},
    ]})])
    d = pm.recall_persona_memories("alex", "what is the cat's name and the favorite tea", k=4, client=c)
    assert c.calls[0][0] == "post" and c.calls[0][1] == "/recall"
    body = c.calls[0][2]
    assert body["persona_id"] == "alex-pentester-spyke" and body["collections"] == ["persona_memory"]
    assert body["explain_graph"] is True and body["k"] == 4
    assert [m["text"] for m in d["memories"]] == ["Alex has a grey cat named Miso.", "Jordan's favorite tea is lapsang souchong."]
    assert d["memories"][0]["edges"] == [{"to": "jordan-compliance-spyke"}]
    assert d["memories"][0]["tags"] == ["persona:alex", "tom:emotion:fear"]


def test_recall_fails_on_http_error_missing_items_unknown_persona():
    with pytest.raises(RuntimeError):
        pm.recall_persona_memories("alex", "q", client=_Client(post_resps=[_Resp(500, {"detail": "x"})]))
    with pytest.raises(RuntimeError):
        pm.recall_persona_memories("alex", "q", client=_Client(post_resps=[_Resp(200, {"found": False})]))
    with pytest.raises(RuntimeError):   # a malformed item row is not an empty recall
        pm.recall_persona_memories("alex", "q", client=_Client(post_resps=[_Resp(200, {"items": [None]})]))
    with pytest.raises(RuntimeError):
        pm.recall_persona_memories("nobody", "q", client=_Client())
    with pytest.raises(RuntimeError):
        pm.recall_persona_memories("alex", "   ", client=_Client())


def test_delivery_from_memory_tags():
    memories = [
        {"tags": ["persona:alex", "delivery:tone:careful_concerned", "delivery:intensity:high",
                  "delivery:exaggeration:0.7", "delivery:volume_db:9.5", "delivery:planned_pauses:true"]},
        {"tags": ["delivery:tone:neutral", "delivery:unknown:x"]},
    ]
    d = pm.delivery_for("alex", memories)
    assert d["tone"] == "careful_concerned" and d["intensity"] == "high"
    assert d["exaggeration"] == 0.7 and d["volume_db"] == 9.5 and d["planned_pauses"] is True
    assert pm.delivery_for("alex", []) == {}


def test_store_persona_story_document_shape_and_errors():
    c = _Client(post_resps=[_Resp(200, {"stored": True, "collection": "persona_memory", "_key": "pm-1"})])
    rec = pm.store_persona_story("alex", "Last winter Miso knocked the kettle off the stove and Alex was scalded.",
                                 query="what happened last time with the kettle", session_id="audible-1",
                                 turn_id="audible-1-t2", emotion="fear", shared_experience="cat-kettle",
                                 related_agents=["jordan"], client=c)
    assert c.calls[0][1] == "/store"
    body = c.calls[0][2]
    assert body["collection"] == "persona_memory"
    doc = body["document"]
    assert doc["persona_id"] == "alex-pentester-spyke"
    assert doc["record_type"] == "tom_observation" and doc["source_kind"] == "dream" and doc["synthetic"] is True
    assert doc["text"].startswith("Last winter Miso")
    assert "persona:alex" in doc["tags"] and "on_demand_story" in doc["tags"]
    assert "tom:emotion:fear" in doc["tags"] and "tom:shared_experience:cat-kettle" in doc["tags"]
    assert "relates:jordan" in doc["tags"]
    assert doc["provenance"]["kind"] == "on_demand_story"
    assert rec["stored"] is True and rec["record_id"] == "pm-1"
    for bad in ({"ok": True}, {"stored": True}, {"stored": 1, "_key": "k"}, {"stored": False, "_key": "k"},
                {"stored": True, "collection": "lessons", "_key": "k"}):
        with pytest.raises(RuntimeError):
            pm.store_persona_story("alex", "story", client=_Client(post_resps=[_Resp(200, bad)]))
    with pytest.raises(RuntimeError):
        pm.store_persona_story("alex", "story", client=_Client(post_resps=[_Resp(422, {"detail": "bad"})]))
    with pytest.raises(RuntimeError):
        pm.store_persona_story("alex", "   ", client=_Client())


def test_parse_agent_reply_splits_memory_story_lines():
    spoken, stories = ae.parse_agent_reply(
        "hey alex, [chuckle] Miso is on the counter again. Alex, shall we pour?\n"
        "MEMORY: Alex has a grey cat named Miso.\n"
        "memory: Last winter Miso knocked the kettle off and Alex was scalded.")
    assert spoken == "hey alex, [chuckle] Miso is on the counter again. Alex, shall we pour?"
    assert stories == ["Alex has a grey cat named Miso.",
                       "Last winter Miso knocked the kettle off and Alex was scalded."]
    spoken2, stories2 = ae.parse_agent_reply("MEMORY: only a story")
    assert spoken2 == "" and stories2 == ["only a story"]


def test_build_context_injects_memories_delivery_and_memory_instruction():
    ctx = ae.build_context(
        [("prompt", "the kettle is on.")],
        memories=[{"text": "Alex has a grey cat named Miso.", "tags": ["persona:alex", "tom:emotion:fear",
                                                                      "relates:jordan", "delivery:tone:careful_concerned"],
                   "edges": [{"relationship": "same_character", "identity": "persona_memory/37519021716",
                              "text": "SCRIPT: Vet trip after the kettle burn ..."}]}],
        delivery={"tone": "careful_concerned", "intensity": "high"})
    assert "YOUR PERSONA MEMORIES" in ctx
    assert "Alex has a grey cat named Miso." in ctx
    assert "tom:emotion:fear" in ctx and "relates:jordan" in ctx
    assert "linked [same_character]" in ctx and "Vet trip after the kettle burn" in ctx
    assert "MEMORY:" in ctx
    assert "DELIVERY: intensity=high, tone=careful_concerned" in ctx
    ctx_none = ae.build_context([("prompt", "hi")], memories=[])
    assert "none recalled for this topic yet" in ctx_none and "MEMORY:" in ctx_none


def test_sweep_session_stores_only_new_memory_lines(monkeypatch):
    turns = [{"speaker": "alex", "text": "MEMORY: Alex has a grey cat named Miso.", "ts": 1},
             {"speaker": "alex", "text": "MEMORY: Miso knocked the kettle off.", "ts": 2},
             {"speaker": "jordan", "text": "Hey alex, shall we pour?", "ts": 3}]
    monkeypatch.setattr(am, "read_turns", lambda sid, **k: {"turns": turns})
    monkeypatch.setattr(pm, "recall_persona_memories", lambda persona, q, **k: (
        {"memories": [{"text": "Alex has a grey cat named Miso."}]} if persona == "alex" else {"memories": []}))
    stored = []

    def fake_store(persona, story, **k):
        stored.append((persona, story))
        return {"stored": True, "record_id": f"pm-{len(stored)}"}
    monkeypatch.setattr(pm, "store_persona_story", fake_store)
    out = pm.sweep_session("audible-x", ["alex", "jordan"])
    assert out["scanned"] == 3
    assert stored == [("alex", "Miso knocked the kettle off.")]
    assert out["skipped_existing"] == 1 and len(out["stored"]) == 1


def test_sweep_session_propagates_recall_failure(monkeypatch):
    monkeypatch.setattr(am, "read_turns", lambda sid, **k: {"turns": [
        {"speaker": "alex", "text": "MEMORY: Alex has a grey cat named Miso.", "ts": 1}]})

    def boom(persona, q, **k):
        raise RuntimeError("recall down")
    monkeypatch.setattr(pm, "recall_persona_memories", boom)
    with pytest.raises(RuntimeError):
        pm.sweep_session("audible-x", ["alex"])


def test_render_line_passes_delivery_and_drops_intensity_with_inline_tags(monkeypatch, tmp_path):
    import json
    calls = []
    wav = tmp_path / "r.wav"
    wav.write_bytes(b"x")

    def fake_run(cmd, **k):
        calls.append(list(cmd))

        class R:
            returncode = 0
            stdout = json.dumps({"ok": True, "wav": str(wav)})
            stderr = ""
        return R()
    monkeypatch.setattr(ae.subprocess, "run", fake_run)
    out = tmp_path / "out.wav"
    ae.render_line("hey alex, [chuckle] hi", out, voice="jordan",
                   delivery={"tone": "careful_concerned", "intensity": "high", "exaggeration": 0.4,
                             "volume_db": 9})
    speak = calls[0]
    assert "--tone" in speak and "careful_concerned" in speak
    assert "--intensity" not in speak          # inline tags win over --intensity (base-affect conflict)
    assert "--exaggeration" in speak
    assert any("volume=9.0dB" in str(x) or "volume=9dB" in str(x) for x in calls[1])
    calls.clear()
    ae.render_line("plain text with no tags", out, voice="jordan", delivery={"intensity": "low"})
    assert "--intensity" in calls[0] and "low" in calls[0]


def test_write_persona_memory_models_uses_story_and_tom_models(monkeypatch):
    prompts = []

    def fake_expert(model, prompt, allow_metered=False):
        prompts.append((model, prompt, allow_metered))
        if model.startswith("hemmingway/"):
            return '{"story": "Jordan drove Alex and Miso to the vet after the kettle fell."}'
        return '{"emotion": "fear", "shared_experience": "kettle-vet", "related_agents": ["alex", "bob"], "metatags": ["tom:rapport:shared-risk"]}'

    stored = {}

    def fake_store(persona, story, **k):
        stored.update({"persona": persona, "story": story, **k})
        return {"stored": True, "record_id": "pm-9"}
    monkeypatch.setattr(pm, "store_persona_story", fake_store)
    rec = pm.write_persona_memory_models("jordan", "Miso knocked the kettle; Jordan drove to the vet",
                                         query="the vet trip", session_id="audible-2", turn_id="audible-2-t3",
                                         expert=fake_expert)
    assert [p[0] for p in prompts] == ["hemmingway/hemmingway-1.5", "deepseek/deepseek-flash"]
    assert stored["story"] == "Jordan drove Alex and Miso to the vet after the kettle fell."
    assert stored["emotion"] == "fear" and stored["shared_experience"] == "kettle-vet"
    assert stored["related_agents"] == ["alex"]          # bob is not an audible agent
    assert stored["extra_tags"] == ["tom:rapport:shared-risk"]
    assert rec["record_id"] == "pm-9" and rec["story_model"] == "hemmingway/hemmingway-1.5"


def test_write_persona_memory_models_keeps_facts_and_refuses_altered_numbers(monkeypatch):
    seen = []

    def fake_expert(model, prompt, allow_metered=False):
        seen.append((model, prompt))
        if model.startswith("hemmingway/"):
            return "{\"story\": \"Alex's cat Miso knocked the kettle and the vet bill was 240.\"}"
        return '{"emotion": "fear", "shared_experience": "kettle-vet", "related_agents": ["alex"], "metatags": []}'

    monkeypatch.setattr(pm, "store_persona_story",
                        lambda persona, story, **k: {"stored": True, "record_id": "pm-10"})
    rec = pm.write_persona_memory_models("alex", "Miso knocked the kettle; the vet bill was $240.",
                                         expert=fake_expert)
    assert "240" in rec["story"]
    story_prompt = seen[0][1]
    assert "EXACTLY" in story_prompt and "do not add, drop, or change any fact" in story_prompt
    # a story that drops/altered a seed fact is refused, not silently stored
    bad = lambda model, prompt, allow_metered=False: (
        '{"story": "Miso knocked the kettle and the vet bill was huge."}' if model.startswith("hemmingway/")
        else '{"emotion": "fear", "shared_experience": "kettle-vet", "related_agents": [], "metatags": []}')
    with pytest.raises(RuntimeError, match="altered facts"):
        pm.write_persona_memory_models("alex", "Miso knocked the kettle; the vet bill was $240.", expert=bad)


def test_write_persona_memory_models_fails_loud_when_story_missing():
    with pytest.raises(RuntimeError):
        pm.write_persona_memory_models("alex", "seed", expert=lambda m, p, allow_metered=False: '{"story": ""}')
    with pytest.raises(RuntimeError):   # non-string story
        pm.write_persona_memory_models("alex", "seed", expert=lambda m, p, allow_metered=False: '{"story": 7}')


def test_write_persona_memory_models_rejects_bad_tom_output():
    def story_then(tom_payload):
        def fake(model, prompt, allow_metered=False):
            return '{"story": "Miso knocked the kettle off."}' if model.startswith("hemmingway/") else tom_payload
        return fake
    for bad in ('{}', '{"emotion": 3}', '{"related_agents": "alex"}', '{"metatags": [1]}', '{"related_agents": [7]}',
                '{"emotion": null, "shared_experience": "x", "related_agents": [], "metatags": []}',
                '{"emotion": "fear", "related_agents": [], "metatags": []}'):
        with pytest.raises(RuntimeError):
            pm.write_persona_memory_models("alex", "seed", expert=story_then(bad))
