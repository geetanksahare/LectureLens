"""Chunk-size ablation for LectureLens. Run from the backend/ folder.

Counting (free: no LLM, no uploads, nothing changed):
    python chunk_ablation.py count LECTURE_ID [LECTURE_ID ...]
    python chunk_ablation.py count --file transcript.json

Real run (uses Groq tokens; does NOT re-upload, re-transcribe or touch the database):
    python chunk_ablation.py run LECTURE_ID --size 500
    python chunk_ablation.py run LECTURE_ID --size 1500
    python chunk_ablation.py run LECTURE_ID --size 1000     # same-day baseline

LECTURE_ID is the lecture's id in the Supabase `lectures` table (printed in the
backend log as "lecture_id: ...").  The transcript is read from its
`full_transcript` column.  Each real run appends one line to
chunk_ablation_results.csv in the current folder.
"""
import argparse, csv, json, os, sys, time

SIZES = (500, 1000, 1500)
RESULTS = "chunk_ablation_results.csv"


def load_segments(lecture_id=None, path=None):
    if path:
        return json.load(open(path, encoding="utf-8"))
    from api.supabase_client import supabase
    rows = supabase.table("lectures").select("filename,full_transcript").eq("id", lecture_id).execute().data
    if not rows or not rows[0].get("full_transcript"):
        sys.exit(f"No transcript found for lecture {lecture_id}")
    print(f"Lecture {lecture_id[:8]}: {rows[0]['filename']}")
    return json.loads(rows[0]["full_transcript"])


def cmd_count(args):
    from summarization.summarizer import chunk_transcript
    sources = [(None, args.file)] if args.file else [(i, None) for i in args.ids]
    if not args.file and not args.ids:
        sys.exit("Give lecture ids or --file")
    for lid, path in sources:
        segs = load_segments(lid, path)
        words = sum(len(s["text"].split()) for s in segs)
        print(f"  {words} words, {segs[-1]['end']/60:.1f} min")
        print(f"  {'size':>6} {'chunks':>7} {'LLM calls':>10} {'MCQs':>5} {'short':>6} {'pacing s':>9}")
        for w in SIZES:
            n = len(chunk_transcript(segs, max_words=w))
            print(f"  {w:>6} {n:>7} {n:>10} {3*n:>5} {n:>6} {3*(n-1):>9}")
        print()
    print("MCQs/short = what you get if every response parses (3 MCQs + 1 short answer per chunk).")


def cmd_run(args):
    import summarization.summarizer as sm
    segs = load_segments(args.id, args.file)
    orig = sm.chunk_transcript
    size = args.size
    sm.chunk_transcript = lambda s, max_words=size: orig(s, max_words=size)  # patch only this process
    n = len(orig(segs, max_words=size))
    print(f"Chunk size {size}: {n} chunks -> {n} Groq calls (plus {3*(n-1)} s of pauses).")
    if not args.yes and input("Run it now? [y/N] ").strip().lower() != "y":
        return
    t0 = time.time()
    out = sm.process_transcript(segs, include_quiz=True)
    sec = time.time() - t0
    chunks = out["chunks"]
    failed = sum(1 for c in chunks if not c["technical_summary"])
    mcq = sum(len(s["mcqs"]) for s in out["quiz_sections"])
    sa = sum(len(s["short_answers"]) for s in out["quiz_sections"])
    gl = sum(len(c["glossary"]) for c in chunks)
    row = dict(lecture=(args.id or args.file)[:12], duration_min=round(segs[-1]["end"] / 60, 1),
               chunk_size=size, chunks=len(chunks), llm_calls=len(chunks), llm_seconds=round(sec, 1),
               failed_chunks=failed, mcqs=mcq, short_answers=sa, glossary_terms=gl,
               model=getattr(sm, "MODEL", ""), date=time.strftime("%Y-%m-%d %H:%M"))
    print("\nRESULT:", row)
    new = not os.path.exists(RESULTS)
    with open(RESULTS, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new: w.writeheader()
        w.writerow(row)
    print(f"Appended to {RESULTS}")


p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
sub = p.add_subparsers(dest="cmd", required=True)
c = sub.add_parser("count"); c.add_argument("ids", nargs="*"); c.add_argument("--file")
r = sub.add_parser("run"); r.add_argument("id", nargs="?"); r.add_argument("--file")
r.add_argument("--size", type=int, required=True); r.add_argument("--yes", action="store_true")
a = p.parse_args()
if a.cmd == "count": cmd_count(a)
else:
    if not a.id and not a.file: sys.exit("Give a lecture id or --file")
    cmd_run(a)