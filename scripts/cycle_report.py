#!/usr/bin/env python3
"""Count chain runs and their refusals across run directories.

Item 366. A refusal now writes receipt.json, so refusals can be counted instead of living in a terminal log.
This report separates successful runs from refused ones and counts refused runs by code and by the stage they
stopped in - the same discipline item 365 applied to the watcher's refusal codes.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

DEFAULT_ROOT = pathlib.Path("/mnt/storage12tb/skills/chatterbox-speak/outputs")


STAGE_FILES = {1: "1-record.json", 2: "2-capture.json", 3: "3-detect.json",
               4: "4-label.json", 5: "5-readback.json"}


def _load(path: pathlib.Path) -> tuple[dict | None, dict | None]:
    """Return (document, problem). A file that does not parse is a PROBLEM, never a zero value."""
    if not path.exists():
        return None, {"file": path.name, "problem": "missing"}
    try:
        return json.loads(path.read_text()), None
    except Exception as exc:
        return None, {"file": path.name, "bytes": path.stat().st_size, "problem": f"unparseable: {exc}"}


def reconstruct(run_dir: pathlib.Path) -> dict:
    """Rebuild what a receipt-less run established, FROM ITS FILES, with per-field provenance.

    Item 369. Two runs reached stage 5 without writing a receipt. Their outcome is determinable from stage files -
    but only the fields those files actually establish, and with the file named for each one. A stage file that is
    truncated is a PROBLEM: the run stays undetermined rather than reconstructed from damaged input.
    """
    fields: dict = {}
    provenance: dict = {}
    problems: list[dict] = []

    record, prob = _load(run_dir / STAGE_FILES[1]); problems += [prob] if prob else []
    turn_id = (record or {}).get("turn_id")

    capture, prob = _load(run_dir / STAGE_FILES[2]); problems += [prob] if prob else []
    for key in ("clock_measured", "recorder_lost_s", "playback_end_in_capture_s", "clicks_detected"):
        if capture and key in capture:
            fields[key] = capture[key]
            provenance[key] = STAGE_FILES[2]

    detect, prob = _load(run_dir / STAGE_FILES[3]); problems += [prob] if prob else []
    for key in ("gap_s", "refusal_code", "reaction_present"):
        if detect and key in detect:
            fields[key] = detect[key]
            provenance[key] = STAGE_FILES[3]
    if detect and (detect.get("transcript") or {}).get("text"):
        fields["transcript"] = detect["transcript"]["text"]
        provenance["transcript"] = STAGE_FILES[3]

    label, prob = _load(run_dir / STAGE_FILES[4]); problems += [prob] if prob else []
    if label and "labels_written" in label:
        fields["labels_written"] = label["labels_written"]
        provenance["labels_written"] = STAGE_FILES[4]

    readback, prob = _load(run_dir / STAGE_FILES[5]); problems += [prob] if prob else []
    if readback:
        rows = readback.get("rows") or []
        row = next((r for r in rows if r.get("turn_id") == turn_id), None)
        if row:
            reaction = row.get("next_turn") or {}
            for key in ("label", "label_rule", "transcript", "gap_s", "content_wer"):
                if reaction.get(key) is not None:
                    fields[key] = reaction[key]
                    provenance[key] = STAGE_FILES[5]

    # A MISSING stage file is a run that stopped earlier; a DAMAGED one is unusable input. Conflating them marked
    # eight runs "readback unusable" that had simply never reached stage 5 (measured 2026-12-12 on the first
    # version of this function).
    def damaged(name: str) -> bool:
        return any(p.get("file") == name and p.get("problem", "").startswith("unparseable")
                   for p in problems)

    readback_broken = damaged(STAGE_FILES[5])
    label_broken = damaged(STAGE_FILES[4])
    if readback_broken:
        # Refute branch: reconstruction from damaged input is not reconstruction.
        outcome = "undetermined_readback_unusable"
    elif fields.get("transcript") and fields.get("gap_s") is not None:
        outcome = "settled_complete"
    elif fields.get("refusal_code"):
        outcome = f"settled_refused_{fields['refusal_code']}"
    elif label_broken:
        outcome = "settled_without_label_file"
    else:
        # A run that never reached stage 5 is KNOWN stopped, not undetermined: its files say exactly how far it
        # got. "Undetermined" is reserved for damaged or contradictory evidence, so the count keeps its meaning.
        reached = max((n for n, f in STAGE_FILES.items() if (run_dir / f).exists()), default=0)
        outcome = (f"stopped_after_stage_{reached}" if reached else "undetermined_insufficient_evidence")

    return {"run": run_dir.name, "outcome": outcome, "fields": fields, "provenance": provenance,
            "problems": problems}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=pathlib.Path, default=DEFAULT_ROOT)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write-reconstructed", nargs="?", const="*", default=None, metavar="RUN",
                    help="write receipt.json for a receipt-less run ONLY when its files settle the outcome; "
                         "'*' means every such run. The receipt is marked reconstructed with its provenance.")
    ap.add_argument("--root-write", action="store_true",
                    help="required with --write-reconstructed: writing into a real outputs tree is explicit")
    args = ap.parse_args(argv)

    if args.write_reconstructed is not None:
        if not args.root_write:
            print("refusing to write into a real outputs tree without --root-write", file=sys.stderr)
            return 2
        targets = sorted(args.root.glob("cycle-*"))
        if args.write_reconstructed != "*":
            targets = [t for t in targets if t.name == args.write_reconstructed]
            if not targets:
                print(f"no run directory named {args.write_reconstructed} under {args.root}", file=sys.stderr)
                return 2
        written, skipped = [], []
        for d in targets:
            if (d / "receipt.json").exists():
                continue
            rec = reconstruct(d)
            if not rec["outcome"].startswith("settled"):
                # Refute branch: no partial receipt, and the reason names the unusable file.
                why = (f"{rec['outcome']}; problems: "
                       f"{'; '.join(p['file'] + ' -> ' + p['problem'] for p in rec['problems']) or 'none recorded'}")
                skipped.append({"run": d.name, "why": why})
                continue
            receipt = {
                "schema": "chatterbox.corpus_cycle.v1",
                # Marked, not veiled: this receipt was derived from stage files, never produced by the run itself.
                "reconstructed": True,
                "chain_complete": True,
                "outcome": rec["outcome"],
                "provenance": rec["provenance"],
                "source_files": sorted({d.name for d in d.glob("[0-9]-*.json")}),
                "fields": rec["fields"],
                "problems_in_source_files": rec["problems"],
            }
            (d / "receipt.json").write_text(json.dumps(receipt, indent=2))
            written.append({"run": d.name, "receipt": str(d / "receipt.json")})
        print(json.dumps({"written": written, "skipped": skipped}, indent=2))
        return 0

    complete, reconstructed_complete, refused, pre_coding, unreadable = 0, 0, 0, 0, []
    codes: dict[str, int] = {}
    stages: dict[str, int] = {}
    runs_all = sorted(args.root.glob("cycle-*"))
    runs = sorted(args.root.glob("cycle-*/receipt.json"))
    for path in runs:
        try:
            receipt = json.loads(path.read_text())
        except Exception as exc:
            unreadable.append(f"{path.parent.name}: {exc}")
            continue
        if receipt.get("chain_complete"):
            complete += 1
            if receipt.get("reconstructed"):
                reconstructed_complete += 1
            continue
        refused += 1
        code = receipt.get("refusal_code")
        if not code:
            # Item 367 (b): receipts written before refusal codes existed are a NAMED era, not a guess. They are
            # excluded from the rate and counted beside it, so a refusal rate cannot silently absorb rows whose
            # cause nobody recorded.
            pre_coding += 1
            code = "pre_coding_era"
        codes[str(code)] = codes.get(str(code), 0) + 1
        stage = str(receipt.get("refused_at_stage") or "unknown")
        stages[stage] = stages.get(stage, 0) + 1

    # Item 368. Run directories with no receipt at all used to be a single exclusion number. Each one is now named
    # with the evidence its stage files actually establish - and one that reached stage 5 is reported as
    # OUTCOME UNDETERMINED, because a missing receipt cannot be read as success.
    STAGES = {1: "1-record.json", 2: "2-capture.json", 3: "3-detect.json",
              4: "4-label.json", 5: "5-readback.json"}
    pre_receipt_runs = []
    for d in runs_all:
        if (d / "receipt.json").exists():
            continue
        present = [f for n, f in STAGES.items() if (d / f).exists()]
        deepest = max((n for n, f in STAGES.items() if (d / f).exists()), default=0)
        if deepest == 0:
            classification = "no_stage_files"
        elif deepest == 5:
            classification = "reached_stage_5_receipt_missing_outcome_undetermined"
        else:
            classification = f"stopped_after_stage_{deepest}"
        cap = d / "capture.wav"
        rec = reconstruct(d)
        # The file-derived outcome replaces the coarse classification whenever the files actually settle it; a run
        # whose stage files are damaged keeps its undetermined label AND says which file is at fault.
        # Settled evidence replaces the coarse label. A DAMAGED stage file is undetermined (refute branch). A run
        # that simply stopped earlier keeps its stopped_after_stage_N code: it is KNOWN stopped, which is not the
        # same thing as "we cannot tell", and merging the two would inflate the undetermined count.
        if (rec["outcome"].startswith("settled") or rec["outcome"].startswith("stopped")
                or rec["outcome"].startswith("undetermined")):
            classification = rec["outcome"]
        pre_receipt_runs.append({
            "run": d.name,
            "deepest_stage_evidence": deepest,
            "stage_files_present": present,
            "classification": classification,
            "reconstructed": rec,
            "capture": str(cap) if cap.exists() else None,
            "capture_bytes": cap.stat().st_size if cap.exists() else None,
        })
    without_receipt = len(runs_all) - len(runs)
    pre_receipt_counts: dict[str, int] = {}
    for r in pre_receipt_runs:
        pre_receipt_counts[r["classification"]] = pre_receipt_counts.get(r["classification"], 0) + 1
    coded_refusals = refused - pre_coding
    # Same shape as the watcher report (item 358): named numerator, named denominator, explicit exclusions.
    refusal_rate = {
        "value": round(coded_refusals / len(runs), 3) if runs else None,
        "numerator": {"name": "refused_with_code", "count": coded_refusals},
        "denominator": {"name": "runs_with_receipt", "count": len(runs)},
        "excluded": {"pre_coding_era": pre_coding,
                     "runs_without_receipt": without_receipt,
                     "pre_receipt_breakdown": pre_receipt_counts},
    }
    out = {"root": str(args.root), "runs_with_receipt": len(runs),
           "chain_complete": complete, "chain_complete_reconstructed": reconstructed_complete,
           "chain_complete_original": complete - reconstructed_complete, "refused": refused,
           "refused_with_code": coded_refusals, "pre_coding_era": pre_coding,
           "refusal_codes": codes, "refused_at_stage": stages,
           "refusal_rate": refusal_rate,
           "unreadable_receipts": unreadable, "runs_without_receipt": without_receipt,
           "pre_receipt_runs": pre_receipt_runs,
           "pre_receipt_breakdown": pre_receipt_counts,
           "settled_runs": [r["run"] for r in pre_receipt_runs
                            if str(r["classification"]).startswith("settled")],
           "stopped_runs": [r["run"] for r in pre_receipt_runs
                            if str(r["classification"]).startswith("stopped")],
           # Derived, not asserted: a run is undetermined only when its files cannot settle it.
           "undetermined_runs": [r["run"] for r in pre_receipt_runs
                                 if str(r["classification"]).startswith("undetermined")]}
    print(json.dumps(out, indent=2) if args.json else
          f"runs {out['runs_with_receipt']} (complete {complete}, refused {refused}, "
          f"without receipt {without_receipt})\n"
          f"codes  {json.dumps(codes)}\nstages {json.dumps(stages)}\n"
          f"pre-receipt {json.dumps(pre_receipt_counts)}\n"
          f"refusal rate {refusal_rate['value']} = {coded_refusals}/{len(runs)} "
          f"(excluded: pre-coding era {pre_coding}, runs without receipt {without_receipt})"
          + (f"\nUNREADABLE {unreadable}" if unreadable else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
