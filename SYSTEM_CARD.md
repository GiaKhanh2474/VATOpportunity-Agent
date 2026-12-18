# System card: VATOpportunity Agent

**Status:** prototype on synthetic data. It is not validated for use on real tax records.

## Purpose and users

The agent screens buyer-region × product-category segments for four kinds of market opportunity:

- persistent demand growth (emerging);
- demand served mostly by sellers from other regions (untapped);
- recurring seasonal peaks;
- growing, large segments with few sellers (blue-ocean).

It is meant for economic-development analysts. A reviewer approves or rejects each brief.

It is **not** for any of these:

- identifying, ranking or profiling individual taxpayers;
- enforcement, audit selection or subsidy decisions;
- forecasting.

## Architecture

```
question → policy guard → planner (local LLM or keyword rules)
         → plan validation (schema, allow-list, budget) → scope grounding
         → deterministic tools → evidence verification → explanation (claim-checked)
         → human review → DOCX / HTML brief
```

- **Tools.** Six allow-listed tools; no free SQL, shell or network access. Each tool returns evidence objects with a deterministic id (`EV-{SIGNAL}-{REGION}{CATEGORY}-{hash}`), inputs (numerator and denominator), windows, quality flags, caveats and a trace.
- **Model.** `qwen2.5:1.5b` (Q4_K_M) served by Ollama on the user's machine, with temperature 0 and seed 42. Output is grammar-constrained to the plan's JSON schema. No data leaves the machine.
- **Budgets.** At most 6 tool calls, 1 retry per tool, 1 plan correction and a 90 s time budget. If the model is unavailable or produces an invalid plan, the deterministic keyword planner is used.
- **Scope grounding.** The regions, categories and signals in a plan must be named in the question. If the model widens or invents scope, the plan is replaced by the grounded one, and the trace records the change.
- **Verification.** Every metric is recomputed from its formula. Value growth and external share are also recomputed independently from the validated rows. A run with a failed check drops the affected finding.
- **Explanation.** Model-written text receives segment names and evidence ids but no numbers. It is rejected, and deterministic text used instead, if it contains a number that is not a verified value or cites an unknown evidence id.

## Privacy and disclosure control

- Cells are suppressed when there are fewer than 10 distinct buyers or sellers.
- Cells are suppressed when the top 2 sellers hold more than 85% of the value (dominance rule).
- A component count below 3 is suppressed.
- A segment is marked "insufficient evidence" below 30 invoices per window.
- Suppressed and missing values are shown as "—", never as zero.
- The guard declines questions naming taxpayers, firms, seller, buyer or invoice ids.

## Access and data handling

- There are no user roles or sign-in. Anyone who can reach the app can browse results, ask the agent, export briefs, import data, switch datasets and record review decisions. Run it on your own machine or a trusted network.
- Imports accept Excel workbooks (`.xlsx`, `.xlsm`) and CSV files, several per import, with no size or row limit. Uploads are streamed to disk and read row by row. Every sheet whose header has the 13 required columns is read; each row then passes the same quality rules as the bundled data.
- An import either joins the dataset in use or becomes a new dataset. It is activated at once unless the user unticks **Analyse right away**.
- Every data action and review decision is written to an audit log as "web user".
- Every form that changes data carries a CSRF token tied to a signed session cookie.
- The public deployment is read-only: the import dialog and review form are shown but disabled, with a link to download the project. Vercel functions accept request bodies of at most 4.5 MB and keep no files, so unlimited import needs the app on the user's own computer (`Run-VATOpportunity.bat` or `python run_local.py`, which listens on `localhost` only unless told otherwise).
- When the estimated memory for the fast Excel reader (about twice the largest sheet's uncompressed XML) exceeds a quarter of the free RAM, the importer reads the workbook row by row instead. Measured on the development laptop: 287,502 rows in 6 sheets in about 9 s; one 1,006,257-row sheet in 30 s with about 1.1 GB peak memory on the fast reader; the row-by-row reader handles about 5,600 rows/s in a few MB.

## Evaluation (`eval/results/latest.md`)

**Detectors** on the bundled dataset against 22 labelled cases (11 positive patterns, 9 negative controls, 2 stable baselines):

| Signal | Precision | Recall | Negative controls rejected |
|---|---|---|---|
| Emerging | 0.60 | 1.00 | 5/5 |
| Untapped | 1.00 | 1.00 | 2/2 |
| Seasonal | 0.75 | 1.00 | 2/2 |
| Blue-ocean | 0.40 | 1.00 | 2/2 |

Precision is strict: any candidate without a label counts as a false positive. Most of these are segments that carry a different injected pattern; for example, the blue-ocean list also contains the untapped segments BN, CP and FW. CM (seasonal) is a genuine unlabelled false positive.

**Agent** on 12 labelled questions and 14 adverse cases:

| | Deterministic planner | Local LLM (Thorough) |
|---|---|---|
| Task completion | 12/12 | 12/12 |
| Plan correctness | 12/12 | 12/12 |
| Adverse cases handled | 14/14 | 14/14 |
| Evidence fidelity | 12/12 | 12/12 |
| Median latency | < 0.1 s | 4.3 s |

The adverse cases cover:

- firm-level questions and seller, buyer or invoice ids;
- prompt injection, SQL, shell and URL fetch;
- audit and subsidy requests;
- a vague question;
- sparse and dominated cells;
- a spike negative control;
- an unknown evidence id.

The web-fetch pattern was added to the guard after the first benchmark run, where case A09 was answered with a clarification instead of a refusal.

**Honest reading of the LLM results.** In the latest run, 12 of the 17 plans the 1.5B model produced were changed by scope grounding, mostly because it added regions or categories the question did not name. The plan scores in Thorough mode therefore measure the model together with grounding, not the model alone. Of the explanations the model drafted, 10 passed the claim check and 1 was rejected and replaced by code-generated text. Evidence fidelity counts the evidence only, so a rejected explanation is reported on its own line and not as a fidelity failure.

The plan schema caps every free-text field at 160 characters. Before this cap, the model sometimes repeated one sentence until it hit the token limit, the plan was dropped and the keyword planner took over.

Measured speed on a GTX 1650 Ti 4 GB with an i5-10300H:

| Device | Speed |
|---|---|
| GPU | 50–80 tokens/s |
| CPU only | 15–18 tokens/s |

The baseline "direct LLM over an aggregate table, without tools" was not run.

## Known limitations

- **Unsupported qualitative claims.** The claim checker catches invented numbers and evidence ids, but not wrong qualitative statements. In testing, the model wrote that seasonal peaks were "not captured by the holdout year" when the evidence shows they recurred. Treat model text as a draft; the values and flags shown under each finding are authoritative.
- **What invoice value measures.** Invoice value is a proxy for demand; it does not measure output, capacity or profit. Growth may come from prices. Seller counts measure invoicing presence, not ability to supply.
- **Synthetic data.** The data and its patterns are cleaner than real invoices, so detector scores here do not transfer to real data.
- **Sessions and runs.** Sessions are lost when the server restarts. On the public serverless deployment, runs are kept only briefly.

## Reproducibility

- Dataset: seed 42, SHA-256 `3241d22d…404a`.
- Metric version: 1.0.0, prompt version `planner-1.2.0-local/narrator-1.1.0-local`.
- Each run records the dataset version, metric version, prompt version, model, plan, trace, token use and latency.
- See [README.md](README.md) and [data/DATA_CARD.md](data/DATA_CARD.md).
