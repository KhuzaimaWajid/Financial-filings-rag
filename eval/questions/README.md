# Writing the real evaluation set (100 answerable + 20 unanswerable)

`fixtures.jsonl` is a small set for the **synthetic** fixture corpus. It keeps CI honest about
parsing, SQL and fusion. It cannot tell you how well the system works on real 10-Ks. For that you
need questions written against the filings you ingested, by a person who has read them. Nobody
can generate this set for you without reading the documents; a model-written question set
measures the model's idea of a good question, not your users'.

## Workflow

1. Ingest real filings: `python -m app.cli ingest --universe backend/data/universe_100.txt` and wait
   until `python -m app.cli status` shows them `ready`.
2. Open a filing, pick a fact, and write the question the way a user would ask it. Do not copy the
   filing's sentence into the question; paraphrase, or the test only measures keyword matching.
3. Find the evidence chunk and get a ready-made JSON snippet:

       python -m app.cli find-evidence "single supplier"

   It prints the matching chunks and an `evidence` object. Pick a phrase that is **specific**
   (a figure, a name) and sits **inside one sentence or one table row**, because a phrase that
   spans two chunks will never match.
4. Add the line to a new file in this folder, e.g. `real-10k.jsonl` (all `*.jsonl` files are loaded).
5. Check: `python eval/run_eval.py --validate` fails with the question id for any evidence
   that is not in the database.

## Line format

    {"id": "r001", "question": "...", "answerable": true,
     "evidence": [{"ticker": "AAPL", "fiscal_year": 2025, "section": "Item 7", "contains": "..."}],
     "answer_contains": ["416.2"], "tags": ["numeric"]}

* `section` is optional; a prefix match (`Item 7` matches `Item 7. MD&A`).
* Several `evidence` items mean any one of them is enough.
* `answer_contains`: strings the final answer must include (the key figure). Leave empty when the
  answer is prose.
* Unanswerable: `"answerable": false`, no `evidence`.

## What makes a set worth trusting

* **Mix of types** (tag them): `exact_term` (names, figures), `semantic` (paraphrase, little word
  overlap), `table` (answer lives in a table), `year_specific`, `no_company` (company not named).
  Per-tag recall is where hybrid search should beat vector-only, and where it does not.
* **Unanswerable questions that are tempting.** Easy refusals ("capital of France") prove little.
  Use near misses: a real company but a metric it never reports, a year that is not ingested, a
  forecast, a premise that is false, something that needs live data.
  Tags: `near_miss`, `missing_year`, `false_premise`, `forecast`, `realtime`, `unknown_company`.
* **Verify unanswerable ones really are.** Search the filing text for the key terms first. If the
  answer is in there, the "wrong" answer is the right one.
* **Do not tune on the questions you report.** Split off 20-30 questions you never look at while
  changing chunking, prompts or fusion, and report those. Otherwise the number you publish
  measures how well you fitted it.
* 100 questions give a wide margin of error: a result of 90% has roughly a +-6 point 95%
  interval. A difference of two or three points between two configurations is noise.

## Baselines

`eval/baseline.json` holds the floors the CI gate enforces, one block per embedder. After the
first run on real data, read the report, then record it: `python eval/run_eval.py --update-baseline`.
