"""Generation ablation for LectureLens: ONE combined call per chunk vs FIVE separate calls.
Run from the backend/ folder.

    python generation_ablation.py LECTURE_ID --mode separate --max-chunks 1   # small test first
    python generation_ablation.py LECTURE_ID --mode separate
    python generation_ablation.py LECTURE_ID --mode combined                  # same lecture, same way, for tokens

--mode combined  = what LectureLens does now (1 call per chunk: summaries + glossary + quiz)
--mode separate  = 5 calls per chunk (technical summary, simple summary, glossary, MCQs, short answers)
--size N         = chunk size in words (default 1000, the current setting)
--max-chunks N   = only process the first N chunks (use 1 to check token use cheaply)
--yes            = skip the "Run it now?" question

Nothing is uploaded or changed in the database. Uses Groq tokens. If Groq's limit stops the
run, whatever finished is saved with status "stopped" and you can try again later.
Each run appends one row to generation_ablation_results.csv (including total tokens used).
"""
import argparse, csv, json, os, sys, time

RESULTS = "generation_ablation_results.csv"
# Same cap as the combined call (3000) so a failure is not caused by a tighter limit.
# gpt-oss-20b is a reasoning model: its hidden reasoning tokens count against this cap.
SEP_TOKENS = {"technical": 3000, "simple": 3000, "glossary": 3000, "mcq": 3000, "sa": 3000}


def load_segments(lecture_id, path=None):
    if path:
        return json.load(open(path, encoding="utf-8"))
    from api.supabase_client import supabase
    rows = supabase.table("lectures").select("filename,full_transcript").eq("id", lecture_id).execute().data
    if not rows or not rows[0].get("full_transcript"):
        sys.exit(f"No transcript found for lecture {lecture_id}")
    print(f"Lecture {lecture_id[:8]}: {rows[0]['filename']}")
    return json.loads(rows[0]["full_transcript"])


def llm(sm, prompt, max_tokens, retries=5):
    """One Groq call. Returns (text, total_tokens, finish_reason). Retries on rate limit / empty reply."""
    used = 0  # tokens across ALL attempts, including empty replies that were retried
    for attempt in range(retries):
        try:
            r = sm.client.chat.completions.create(
                model=sm.MODEL, messages=[{"role": "user", "content": prompt}],
                temperature=0.4, max_tokens=max_tokens)
            text = (r.choices[0].message.content or "").strip()
            used += getattr(getattr(r, "usage", None), "total_tokens", 0) or 0
            finish = getattr(r.choices[0], "finish_reason", "") or ""
            if not text:
                if attempt == retries - 1:
                    return "", used, finish
                time.sleep(2); continue
            return text, used, finish
        except sm.RateLimitError:
            if attempt == retries - 1:
                raise
            wait = 2 ** attempt
            print(f"  rate limit, waiting {wait}s...")
            time.sleep(wait)


def parse(text):
    text = text.replace("```json", "").replace("```", "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("id", nargs="?"); p.add_argument("--file")
    p.add_argument("--mode", choices=["combined", "separate"], required=True)
    p.add_argument("--size", type=int, default=1000)
    p.add_argument("--max-chunks", type=int, default=None)
    p.add_argument("--yes", action="store_true")
    a = p.parse_args()
    if not a.id and not a.file:
        sys.exit("Give a lecture id or --file")

    import summarization.summarizer as sm
    from utils import prompts
    segs = load_segments(a.id, a.file)
    chunks = sm.chunk_transcript(segs, max_words=a.size)
    if a.max_chunks:
        chunks = chunks[:a.max_chunks]
    per = 1 if a.mode == "combined" else 5
    print(f"Mode {a.mode}, chunk size {a.size}: {len(chunks)} chunks -> {len(chunks)*per} Groq calls.")
    if not a.yes and input("Run it now? [y/N] ").strip().lower() != "y":
        return

    calls = tokens = failed = mcq = sa = gloss = summ_ok = 0
    why = {}
    def note(k, finish):
        why[k] = why.get(k, 0) + 1
        if finish == 'length': why['hit_token_cap'] = why.get('hit_token_cap', 0) + 1
    status = "complete"
    t0 = time.time()
    try:
        for i, ch in enumerate(chunks):
            print(f"Chunk {i+1}/{len(chunks)}...")
            text = ch["text"]
            if a.mode == "combined":
                out, tk, fin = llm(sm, prompts.combined_processing_prompt(text, include_quiz=True, num_mcqs=3, num_short_answers=1), 3000)
                calls += 1; tokens += tk
                d = parse(out)
                if not isinstance(d, dict):
                    failed += 1; note("empty" if not out else "invalid_json", fin)
                else:
                    mcq += len(d.get("mcqs", [])); sa += len(d.get("short_answers", []))
                    gloss += len(d.get("glossary", []))
                    summ_ok += bool(d.get("technical_summary")) + bool(d.get("simple_summary"))
            else:
                for kind, prompt in (("technical", prompts.technical_summary_prompt(text)),
                                     ("simple", prompts.simple_summary_prompt(text)),
                                     ("glossary", prompts.glossary_extraction_prompt(text)),
                                     ("mcq", prompts.mcq_generation_prompt(text, 3)),
                                     ("sa", prompts.short_answer_generation_prompt(text, 1))):
                    out, tk, fin = llm(sm, prompt, SEP_TOKENS[kind])
                    calls += 1; tokens += tk
                    if kind in ("technical", "simple"):
                        if out: summ_ok += 1
                        else: failed += 1; note(kind + "_empty", fin)
                    else:
                        d = parse(out)
                        if not isinstance(d, list):
                            failed += 1; note(kind + ("_empty" if not out else "_invalid_json"), fin)
                        elif kind == "mcq": mcq += len(d)
                        elif kind == "sa": sa += len(d)
                        else: gloss += len(d)
            if i < len(chunks) - 1:
                time.sleep(3)  # same pacing as the real pipeline
    except sm.RateLimitError:
        status = "stopped: rate limit"
        print("\nGroq limit reached. Saving what finished; try again later.")
    sec = time.time() - t0

    row = dict(lecture=(a.id or a.file)[:12], mode=a.mode, chunk_size=a.size, chunks_done=min(len(chunks), calls if a.mode == "combined" else calls // 5),
               llm_calls=calls, llm_seconds=round(sec, 1), total_tokens=tokens, failed_calls=failed, failure_notes=json.dumps(why),
               summaries_ok=summ_ok, mcqs=mcq, short_answers=sa, glossary_terms=gloss, status=status,
               model=sm.MODEL, date=time.strftime("%Y-%m-%d %H:%M"))
    print("\nRESULT:", row)
    new = not os.path.exists(RESULTS)
    with open(RESULTS, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        if new: w.writeheader()
        w.writerow(row)
    print(f"Appended to {RESULTS}")


main()