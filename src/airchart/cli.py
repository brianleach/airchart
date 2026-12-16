"""Command line entry point: airchart <stage> ..."""

import argparse
import json
import logging

from . import build, config, discover, forum, pipeline, profile, spend, triage
from .state import State

log = logging.getLogger("airchart")


def selected_candidates(ids: list[str] | None) -> list[dict]:
    cands = discover.load_candidates()
    return [cands[i] for i in ids] if ids else [c for c in cands.values() if c.get("keep")]


def triage_candidates(state: State, ids: list[str] | None) -> list[dict]:
    """Run triage only, so the queue can be ranked before any video is downloaded or transcribed."""
    rows = []
    for cand in selected_candidates(ids):
        try:
            t = triage.triage_one(state, cand)
        except spend.BudgetExceeded:
            raise
        except Exception as exc:  # one unreachable upload must not stop the survey
            log.error("%s failed: %s", cand["source_id"], exc)
            rows.append({"source_id": cand["source_id"], "url": cand["url"], "title": cand.get("title"),
                         "duration": cand.get("duration"), "error": str(exc)})
            continue
        rows.append({
            "source_id": cand["source_id"], "url": cand["url"], "title": cand.get("title"),
            "duration": cand.get("duration"), "contains_dial_mtv": t["contains_dial_mtv"],
            "segment_kind": t["segment_kind"], "worth_media_extraction": t["worth_media_extraction"],
            "air_date": t.get("air_date") or t.get("regex_date"), "date_source": t.get("date_source"),
            "region": t.get("region"), "vj": t.get("vj"),
            "countdown_start_seconds": t.get("countdown_start_seconds"),
            "countdown_end_seconds": t.get("countdown_end_seconds"),
            "preliminary_entries": len(t.get("preliminary_entries") or []),
        })
        log.info("%s: %s, worth extraction: %s", cand["source_id"], t["segment_kind"], t["worth_media_extraction"])
    path = config.DATA / "triage_summary.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, indent=2, ensure_ascii=False))
    return rows


def run_candidates(state: State, ids: list[str] | None, use_llm: bool) -> list[dict]:
    selected = selected_candidates(ids)
    results = []
    for cand in selected:
        try:
            rec = pipeline.process(state, cand, use_llm=use_llm)
            if rec:
                results.append(rec)
                log.info("%s: %d entries", cand["source_id"], len(rec.get("entries", [])))
                pipeline.cleanup_source(state, cand["source_id"])
        except spend.BudgetExceeded:
            raise  # every later candidate would hit the same wall; stop the batch instead of logging each one
        except Exception as exc:  # one bad upload must not stop the batch; the state DB records the failure
            log.error("%s failed: %s", cand["source_id"], exc)
    return results


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="airchart")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover", help="search YouTube and the Internet Archive; writes data/candidates.json")
    d.add_argument("--per-query", type=int, default=50)
    d.add_argument("--no-ia", action="store_true")
    a = sub.add_parser("add", help="add known URLs as manual candidates")
    a.add_argument("urls", nargs="+")
    x = sub.add_parser("extract", help="triage and extract kept candidates (or --ids)")
    x.add_argument("--ids", nargs="*")
    x.add_argument("--skip-llm", action="store_true", help="only download, transcribe and sample frames")
    x.add_argument("--triage-only", action="store_true",
                   help="classify candidates and write data/triage_summary.json without downloading media")
    f = sub.add_parser("ingest-forum", help="parse a forum thread URL or text file into records")
    f.add_argument("source")
    f.add_argument("--region", choices=list(profile.active().regions))
    sub.add_parser("export", help="resolve, merge and write JSON/CSV/SQLite/review queue")
    r = sub.add_parser("run", help="end to end on given URLs: add, extract, export")
    r.add_argument("urls", nargs="+")
    sub.add_parser("status", help="list failed stages")
    sub.add_parser("spend", help="tokens used against AIRCHART_TOKEN_BUDGET, by call type")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(levelname)s %(message)s")
    for noisy in ("httpx", "httpx2", "urllib3", "requests_cache", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    state = State()
    if args.cmd == "discover":
        cands = discover.discover(state, args.per_query, include_ia=not args.no_ia)
        kept = sum(1 for c in cands.values() if c.get("keep"))
        print(json.dumps({"candidates": len(cands), "kept": kept}))
    elif args.cmd == "add":
        print(json.dumps(discover.add_manual(args.urls)))
    elif args.cmd == "extract":
        if args.triage_only:
            rows = triage_candidates(state, args.ids)
            print(json.dumps({"triaged": len(rows),
                              "contains_dial_mtv": sum(1 for r in rows if r.get("contains_dial_mtv")),
                              "worth_extraction": sum(1 for r in rows if r.get("worth_media_extraction")),
                              "summary": str(config.DATA / "triage_summary.json")}))
        else:
            print(json.dumps({"processed": len(run_candidates(state, args.ids, not args.skip_llm))}))
    elif args.cmd == "ingest-forum":
        print(json.dumps({"countdowns": len(forum.ingest(state, args.source, args.region))}))
    elif args.cmd == "export":
        print(json.dumps(build.export(state)))
    elif args.cmd == "run":
        ids = discover.add_manual(args.urls)
        run_candidates(state, ids, use_llm=True)
        print(json.dumps(build.export(state)))
    elif args.cmd == "status":
        for stage, key, err in state.failures():
            print(f"{stage}\t{key}\t{err}")
    elif args.cmd == "spend":
        print(json.dumps(spend.summary(), indent=2))
