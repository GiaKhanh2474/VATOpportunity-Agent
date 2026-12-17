# Data card: synthetic VAT e-invoice lines

**SYNTHETIC DATA — DEMONSTRATION ONLY.** All regions, categories, buyers, sellers and invoices are fictional.

| Item | Value |
|---|---|
| File | `data/synthetic_vat_invoices.csv` |
| Generator | `data/generator.py` v1.0.0, specification `data/scenarios.yaml` |
| Seed | 42 |
| Rows | 47,208 invoice lines |
| Period | 2023-01 to 2025-12 (36 complete months) |
| SHA-256 | `3241d22da0403416610039abf0a7e0cf92ab2742956723f91bb42bd84e0f404a` |
| Regions | A–F (6) |
| Categories | H Home Furnishings, J Industrial Fasteners, K Packaged Foods, L Logistics Services, M Medical Consumables, N Electrical Components, P Precision Instruments, W Workwear & Textiles |
| Segments | 48 buyer-region × category cells |

## Schema

`invoice_id, line_id, invoice_date, buyer_id, seller_id, buyer_region, seller_region, product_category, quantity, net_amount, VAT_rate, VAT_amount, status`

`status` is `valid`, `cancelled` or `credit`. Credit notes carry negative amounts.

## How it was made

Each segment has:

- a baseline number of invoices per month;
- an annual growth rate;
- a share of local sellers;
- pools of local and external sellers and of buyers, drawn from ranges in `scenarios.yaml`.

Monthly noise is added. Labelled mechanisms are then injected into chosen segments, and the labels are written to `data/truth_manifest.json`, which the agent never reads.

**Positive patterns (11)**

| Signal | Segments |
|---|---|
| Emerging | CP, AK, EN |
| Untapped | CP, BN, FW |
| Seasonal | DH (Nov–Dec), AW (June), FK (February) |
| Blue-ocean | EL, BJ |

**Negative controls (9)**

| Segment | Control |
|---|---|
| DK | One-month spike |
| BM | Price-only increase |
| FL | Too sparse to disclose |
| AJ | Shrinking |
| DM | No reference activity |
| CH | Peak in one training year only |
| EW | One dominant seller |
| BP | Crowded supply |
| DN | External sourcing but weak demand |

Two stable baselines (AH, FP) are also labelled. Cases are split into `dev` and `holdout`. Thresholds in `config/metrics.yaml` were fixed before the holdout cases were scored.

The generator also injects data-quality problems that the validator must exclude and count:

- cancelled invoices;
- missing buyer regions;
- out-of-period rows.

`data/samples/sample_with_quality_issues.csv` adds:

- duplicates;
- invalid dates;
- unknown codes, including a category value containing a prompt-injection string;
- non-numeric amounts;
- inconsistent signs.

## Reproducibility

`python data/generator.py --seed 42` regenerates the file with the same checksum. `data/make_samples.py` regenerates the sample files.

## Intended use and limits

The data exists to demonstrate and test the screening method and the agent's safeguards. Its patterns are cleaner than real invoice data. Price levels, seller counts and seasonality are invented. Detector scores on this data do not predict performance on real tax data.
