#!/usr/bin/env python3
"""Walk ONE reply from playback event to corpus decision, in a single receipt (item 410).

Every mechanism in this lane is proven on its own - capture, detector, word check, refusals, provenance, retraction,
annotation, attribution, transcription - but no single artefact let a reader follow one row through them. This does.
It reads the REAL log and the REAL capture on disk, states which links were measured live and which are unavailable,
and cross-checks its own answer against the day readout, because there is one truth about a row.

    python3 scripts/chain_receipt.py --at 2026-12-13T10:44:56-05:00
    python3 scripts/chain_receipt.py --at <iso> --json --out /tmp/chain.json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import wave

LOG = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs/play-watch.jsonl")
READOUTS = LOG.parent / "readouts"
SCHEMA = "chatterbox.chain_receipt.v1"


def _rows(log: pathlib.Path) -> list[dict]:
    return [json.loads(l) for l in log.read_text().splitlines() if l.strip()]


def _capture_facts(path: str | None) -> dict:
    if not path:
        return {"available": False, "why": "the row names no capture"}
    p = pathlib.Path(path)
    if not p.is_file():
        return {"available": False, "why": f"{path} is not on disk", "path": path}
    try:
        with wave.open(str(p), "rb") as w:
            return {"available": True, "path": str(p), "seconds": round(w.getnframes() / w.getframerate(), 2),
                    "rate": w.getframerate(), "channels": w.getnchannels()}
    except Exception as e:                                        # noqa: BLE001 - reported, never swallowed
        return {"available": False, "path": path, "why": f"{type(e).__name__}: {e}"}


def _day_readout_facts(readouts: pathlib.Path) -> dict:
    latest = readouts / "latest.json"
    if not latest.is_file():
        return {"available": False, "why": "no latest.json pointer"}
    try:
        ptr = json.loads(latest.read_text())
        path = pathlib.Path(ptr.get("receipt_path") or "")
        d = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        return {"available": False, "why": f"{type(e).__name__}: {e}"}
    counts = d.get("counts") or (d.get("report") or {}).get("counts") or {}
    human = d.get("human_replies") or (d.get("report") or {}).get("human_replies") or {}
    return {"available": True, "receipt_path": str(path),
            "reply_measured": counts.get("reply_measured"),
            "attributed": human.get("attributed_to_a_known_playback"),
            "corpus_eligible": human.get("corpus_eligible"),
            "retractions": counts.get("retractions"),
            "annotations": counts.get("annotations")}


def build(rows: list[dict], at: str, readouts: pathlib.Path) -> dict:
    target = next((r for r in rows if str(r.get("at")) == at
                   and r.get("reply_classification") not in ("annotation", "retraction", "heartbeat",
                                                             "mechanism_started")), None)
    if target is None:
        return {"schema": SCHEMA, "at": at, "error": "no such row in the log"}

    # every correction that touches this row, oldest first: the reader must see them beside the row
    retractions = [r for r in rows if r.get("reply_classification") == "retraction" and str(r.get("retracts_at")) == at]
    annotations = [r for r in rows if r.get("reply_classification") == "annotation" and str(r.get("annotates_at")) == at]
    retracted = bool(retractions)
    turn = target.get("turn_id") or next((a.get("turn_id") for a in annotations if a.get("turn_id")), None)
    positioned = target.get("playback_end_s") is not None and target.get("gap_s") is not None

    if retracted:
        decision = {"corpus_eligible": False, "attributed": False,
                    "why": f"RETRACTED: {retractions[-1].get('reason')}"}
    elif target.get("reply_classification") != "reply_measured":
        decision = {"corpus_eligible": False, "attributed": False,
                    "why": f"classification is {target.get('reply_classification')!r}, not a measured reply"}
    elif not (turn and positioned):
        decision = {"corpus_eligible": False, "attributed": False,
                    "why": ("refused as corpus material: " +
                            ("no turn names this reply" if not turn else "no playback position in its capture"))}
    else:
        decision = {"corpus_eligible": True, "attributed": True,
                    "why": f"tied to turn {turn} and positioned {target.get('gap_s')}s after playback end "
                           f"{target.get('playback_end_s')}s in the same capture"}

    wc = target.get("word_check")
    word_check = ({"available": True, **{k: wc.get(k) for k in ("verdict", "words", "speech_band_share",
                                                               "low_band_share", "decided_by")}}
                  if wc else {"available": False,
                              "why": "this row predates the word check (item 405); its verdict rests on energy alone"})

    capture = _capture_facts(target.get("capture"))
    readout = _day_readout_facts(readouts)

    # The cross-check the item asks for. A cross-check that only places two numbers side by side decides nothing
    # (review finding): the day readout is an aggregate, so the comparison has to be about CONTRADICTIONS that must be
    # impossible if both instruments describe the same log. Each check below can actually fail.
    agreement = None
    if readout.get("available"):
        contradictions: list[str] = []
        day_replies = readout.get("reply_measured")
        day_attributed = readout.get("attributed")
        day_retractions = readout.get("retractions")
        if isinstance(day_replies, int) and isinstance(day_attributed, int):
            if not decision["attributed"] and target.get("reply_classification") == "reply_measured":
                if day_attributed >= day_replies:
                    contradictions.append(
                        f"this row is NOT attributed, so the day readout cannot attribute all {day_replies} of its "
                        f"reply row(s) (it reports {day_attributed})")
            if decision["attributed"] and day_attributed < 1:
                contradictions.append(
                    "this row is attributed but the day readout attributes none of its reply rows")
        if retracted and isinstance(day_retractions, int) and day_retractions < 1:
            contradictions.append("this row is retracted but the day readout reports no retractions")
        agreement = {"day_readout_says": {"reply_measured": day_replies, "attributed": day_attributed,
                                          "corpus_eligible": readout.get("corpus_eligible"),
                                          "retractions": day_retractions},
                     "this_row": {"counts_as_reply": target.get("reply_classification") == "reply_measured",
                                  "retracted": retracted,
                                  "attributed": decision["attributed"],
                                  "corpus_eligible": decision["corpus_eligible"]},
                     "agrees": not contradictions,
                     "contradictions": contradictions,
                     "note": ("the day readout is an aggregate over many rows, so totals are not row values; these "
                              "checks test only what must be impossible if both describe the same log")}


    return {
        "schema": SCHEMA,
        "at": at,
        "playback": {"sink": target.get("playback_sink"), "playback_end_s": target.get("playback_end_s"),
                     "playbacks_in_session": target.get("playbacks_in_session"),
                     "rig_latency_s": target.get("rig_latency_s")},
        "capture": {**capture,
                    "clock_measured": target.get("clock_measured"),
                    "time_basis": target.get("time_basis"),
                    "recorder_lost_s": target.get("recorder_lost_s")},
        "detector": {"reply_classification": target.get("reply_classification"),
                     "reaction_present": target.get("reaction_present"),
                     "reply": target.get("reply"), "gap_s": target.get("gap_s"),
                     "bar_and_winner": target.get("reason"),
                     "downgraded_from": target.get("downgraded_from")},
        "word_check": word_check,
        "corrections": {"retracted": retracted,
                        "retraction_reasons": [r.get("reason") for r in retractions],
                        "annotations": [{"verdict": a.get("verdict"), "turn_id": a.get("turn_id"),
                                         "reason": a.get("reason")} for a in annotations]},
        "corpus_decision": decision,
        "day_readout_cross_check": agreement,
        "proof_boundary": {
            "measured_live": [k for k, v in (("capture on disk", capture.get("available")),
                                             ("detector verdict", True),
                                             ("word check", word_check.get("available"))) if v],
            "replayed_from_log": ["playback event", "corrections", "corpus decision"],
            "unavailable": ([word_check["why"]] if not word_check.get("available") else []) +
                           ([capture["why"]] if not capture.get("available") else []),
        },
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", type=pathlib.Path, default=LOG)
    ap.add_argument("--readouts", type=pathlib.Path, default=READOUTS)
    ap.add_argument("--at", required=True)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", type=pathlib.Path)
    a = ap.parse_args(argv)
    if not a.log.is_file():
        print(f"REFUSED: no log at {a.log}", file=sys.stderr)
        return 3
    receipt = build(_rows(a.log), a.at, a.readouts)
    if a.out:
        a.out.write_text(json.dumps(receipt, indent=2))
    if "error" in receipt:
        print(f"REFUSED: {receipt['error']}", file=sys.stderr)
        return 4
    if a.json:
        print(json.dumps(receipt, indent=2))
        return 0
    d, c, w, x = receipt["detector"], receipt["corpus_decision"], receipt["word_check"], receipt["corrections"]
    print(f"chain receipt  {receipt['at']}")
    print(f"  playback : sink {receipt['playback']['sink']} | end {receipt['playback']['playback_end_s']}s | "
          f"playbacks {receipt['playback']['playbacks_in_session']}")
    print(f"  capture  : {receipt['capture'].get('seconds')}s | clock measured {receipt['capture']['clock_measured']}"
          f" | recorder lost {receipt['capture']['recorder_lost_s']}s")
    print(f"  detector : {d['reply_classification']} | gap {d['gap_s']}s | reply {d['reply']}")
    print(f"  words    : {w.get('verdict')} {w.get('words')!r}" if w.get("available")
          else f"  words    : unavailable - {w.get('why')}")
    print(f"  corpus   : eligible={c['corpus_eligible']} attributed={c['attributed']} -> {c['why']}")
    xc = receipt.get("day_readout_cross_check") or {}
    if xc:
        print(f"  agrees   : {xc.get('agrees')}" + ("" if xc.get("agrees") else
                                                    f" - CONTRADICTS the day readout: {xc.get('contradictions')}"))
    if x["retracted"]:
        print(f"  retracted: {x['retraction_reasons']}")
    if x["annotations"]:
        print(f"  annotated: {x['annotations']}")
    print(f"  boundary : live={receipt['proof_boundary']['measured_live']} "
          f"unavailable={receipt['proof_boundary']['unavailable']}")
    if xc and xc.get("agrees") is False:
        # One truth about a row: if this receipt contradicts the day readout, this receipt is the suspect. Returning 0
        # here is what made the cross-check decorative (item 410 review finding).
        print("DISAGREEMENT: this receipt contradicts the day readout - treat this receipt as a defect, not the "
              "day readout", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
