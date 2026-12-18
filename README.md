# VATOpportunity Agent

**Regional market-opportunity screening from aggregated VAT e-invoice data, with a bounded agent that plans, runs deterministic tools, verifies every number and hands a brief to a human reviewer.**

> SYNTHETIC DATA — DEMONSTRATION ONLY. Every region, category, firm and invoice in this repository is fictional. No real taxpayer data is used or needed.

Prototype for the Hong Kong AI Agent Challenge (December 2026).

**Live demo (read-only):** https://vatopportunity.vercel.app

**Run it on your computer, with unlimited Excel import:** download the [ZIP](https://github.com/GiaKhanh2474/VATOpportunity-Agent/archive/refs/heads/main.zip), unzip it and double-click `Run-VATOpportunity.bat` ([details below](#run-it-on-your-computer); step-by-step guide in Vietnamese: [HUONG_DAN_CHAY_TREN_MAY.md](HUONG_DAN_CHAY_TREN_MAY.md)).

**Technical documentation (Vietnamese), comparing this Python edition with the [Rust edition](https://github.com/GiaKhanh2474/VATOpportunity-Agent-rs):** [docs/TAI_LIEU_KY_THUAT.md](docs/TAI_LIEU_KY_THUAT.md)

## What it does

An economic-development analyst asks a question in plain English, for example *"Which categories in Region C show persistent growth and high external sourcing?"*. The agent:

1. **Policy guard** declines firm-level, enforcement, subsidy, SQL/shell/web or prompt-injection requests.
2. **Plans** with a small local LLM (Ollama, `qwen2.5:1.5b`) or a deterministic keyword planner. The plan must pass a JSON schema, a tool allow-list and a budget (≤ 6 tool calls, 1 retry per tool, 1 plan correction). Regions and categories must come from the question itself.
3. **Runs deterministic tools** over buyer-region × product-category segments: `detect_emerging`, `detect_untapped`, `detect_seasonal`, `rank_blue_ocean`, `get_coverage`, `inspect_evidence`.
4. **Verifies** each metric from its formula and recomputes value growth and external share independently from the raw rows.
5. **Explains**: model-written text may cite only verified evidence ids and may not contain unverified numbers. Otherwise deterministic text is used.
6. **Human review**: a brief stays a Draft until the reviewer approves or rejects it with an opinion. Briefs export to DOCX and HTML.

Privacy gates suppress cells with fewer than 10 distinct buyers or sellers, cells where the top 2 sellers hold more than 85% of value, and cells with fewer than 30 invoices per window. Missing and suppressed values are shown as "—", never as zero.

## Importing data (Excel or CSV)

There are no user roles: everyone who can open the app can use every page, import data and record review decisions. Run it on your own machine or a trusted network.

**Import Excel** sits next to **Ask the agent** in the header (and next to the Run buttons on the overview and agent pages). It opens a dialog that takes:

- one or more `.xlsx` / `.xlsm` workbooks or `.csv` files in one go, with no size or row limit. Uploads are streamed to disk in 1 MB chunks. A workbook is read with a fast reader (python-calamine) when free memory allows (about twice the largest sheet's uncompressed size, at most a quarter of the free RAM), and row by row with openpyxl otherwise, which uses only a few MB;
- every sheet whose header row (within its first 20 rows) has the 13 required columns. Header names may differ in case, spaces or hyphens (`Invoice ID`, `vat-rate`), columns may be in any order and extra columns are ignored. Other sheets, such as a cover sheet, are skipped;
- Excel dates or `YYYY-MM-DD` text for `invoice_date`;
- a mode: **add to the data in use** (default) or **use as a new dataset**;
- **Analyse right away** (on by default): the imported dataset becomes active, so every page and the agent use it at once. Untick it to stage the dataset and activate it later on the Data page.

After the import, the agent page shows how many rows came from each file and sheet and how many passed the quality rules. Old `.xls` files are refused with a message to save them as `.xlsx`.

Sample files are in `data/samples/`. The Data page offers each one as CSV and as an Excel workbook built from the same rows (`/data/samples/<name>.xlsx`):

- `template_invoices.csv`
- `sample_append_2026H1.csv`: six more months, to append
- `sample_dataset_seed7.csv`: an alternative dataset
- `sample_with_quality_issues.csv`: exercises the QA report
- `sample_bad_schema.csv`: rejected with a clear message

## Run it on your computer

The public site is read-only. On your own computer the app imports Excel files of any size.

**Windows, double-click:**

1. Install Python 3.12, 3.13, 3.14 or 3.15 (Windows 64-bit) from https://www.python.org/downloads/ and tick **Add python.exe to PATH** (skip if Python is already there). Nothing else has to be installed.
2. Download the [ZIP](https://github.com/GiaKhanh2474/VATOpportunity-Agent/archive/refs/heads/main.zip) and extract it (or `git clone` the repository).
3. Double-click **`Run-VATOpportunity.bat`**.

All libraries ship in `packages/`, so the app starts without an internet connection. The first run unpacks them into `.runtime` (about 20 seconds, 150 MB); later runs skip that step. The browser opens at http://localhost:8000, or at the next free port if 8000 is taken. Keep the console window open while you use the app; close it or press Ctrl+C to stop.

Double-click **`Tao-Shortcut-Desktop.bat`** once to put a **VATOpportunity Agent** icon on the Desktop that starts the app. If Windows shows "Windows protected your PC", choose **More info → Run anyway**.

Options (also for `python run_local.py`): `--port 8100`, `--no-browser`, `--desktop-shortcut`, and `--host 0.0.0.0` to share the app on your network. There is no sign-in, so share it only on a network you trust.

**macOS / Linux, or by hand:**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run_local.py
```

For development, install `requirements-dev.txt` (adds pytest) and run `uvicorn web.main:app --reload`. Copy `.env.example` to `.env` to change settings.

After changing `requirements.txt`, refresh the bundled libraries: empty `packages/`, then run this once for each of 3.12, 3.13, 3.14 and 3.15 (`tests/test_run_local.py` checks that the bundle matches the pins):

```powershell
python -m pip download -r requirements.txt -d packages --only-binary=:all: --platform win_amd64 --python-version 3.15
```

### Local LLM (optional)

Nothing is sent to a cloud API. Install [Ollama](https://ollama.com) and pull the model:

```powershell
ollama pull qwen2.5:1.5b
```

The app detects the hardware (`agent/hardware.py`):

- It uses the GPU when free VRAM fits the model (about 1.6 GB), a GPU/CPU split otherwise, and CPU only when there is no GPU.
- `num_thread` is set to the number of physical cores.
- Decoding is grammar-constrained to the plan's JSON schema, with temperature 0 and a fixed seed.

Force a device with `VATOPP_LLM_DEVICE=gpu|cpu`, or disable the model with `VATOPP_DISABLE_LLM=1`.

Optional server-side speed-ups for Ollama, set before starting it:

```powershell
setx OLLAMA_FLASH_ATTENTION 1
setx OLLAMA_KV_CACHE_TYPE q8_0
```

Measured on a GTX 1650 Ti (4 GB) and an i5-10300H:

| Device | Speed | Typical planner call |
|---|---|---|
| GPU, all 29 layers offloaded | about 55–80 tokens/s | 2–4 s |
| CPU only | about 15–18 tokens/s | 12–16 s |

Without Ollama the agent runs in Quick mode with the deterministic planner.

## Tests and benchmark

```powershell
.venv\Scripts\python -m pytest -q
.venv\Scripts\python eval\run_benchmark.py          # deterministic planner
.venv\Scripts\python eval\run_benchmark.py --llm    # also the local LLM
```

Results are written to `eval/results/latest.md`. The benchmark scores:

- detector precision and recall against `data/truth_manifest.json`;
- task completion and plan correctness on 12 labelled questions;
- 14 adverse cases (firm-level, injection, SQL, shell, web fetch, enforcement, subsidy, vague, sparse, dominated, spike and unknown evidence id);
- evidence fidelity.

Regenerate the dataset (same checksum for the same seed):

```powershell
.venv\Scripts\python data\generator.py --seed 42
```

## Deployment

The public demo runs on Vercel (`api/index.py`, `vercel.json`) in **read-only mode** (`VATOPP_READONLY` is implied on Vercel). It serves the bundled synthetic dataset with the deterministic planner. The import dialog is shown but disabled there: Vercel functions accept request bodies of at most 4.5 MB and have no persistent disk, so an imported dataset would vanish on the next cold start. Importing and the local LLM need the local deployment.

## Repository map

| Path | Content |
|---|---|
| `analytics/` | Data contract and QA, privacy gates, the four detectors, coverage, evidence model |
| `agent/` | Policy guard, plan schema, planner with scope grounding, tool registry, verifier, narrator, Ollama client, hardware probe |
| `web/` | FastAPI app, Excel/CSV importer, dataset registry, templates (government-style layout), static assets |
| `run_local.py`, `Run-VATOpportunity.bat`, `Tao-Shortcut-Desktop.bat` | Start the app on this computer; make a Desktop icon |
| `packages/` | Bundled libraries (wheels) for 64-bit Windows, Python 3.12 to 3.15 |
| `reports/export.py` | A4 DOCX brief |
| `data/` | Generator, scenarios, bundled dataset, manifests, samples ([DATA_CARD](data/DATA_CARD.md)) |
| `eval/` | Labelled questions and benchmark runner |

See [SYSTEM_CARD.md](SYSTEM_CARD.md) for intended use, safeguards, evaluation and limitations.

## Tóm tắt (Tiếng Việt)

VATOpportunity Agent phát hiện cơ hội thị trường theo vùng × ngành từ dữ liệu hóa đơn VAT tổng hợp (dữ liệu giả lập). Không có phân quyền: ai mở app cũng xem kết quả, hỏi agent, xuất và duyệt báo cáo, import dữ liệu.

Nút **Import Excel** nằm cạnh **Ask the agent**: chọn một hoặc nhiều file `.xlsx`/`.xlsm`/`.csv`, không giới hạn dung lượng hay số dòng. App đọc mọi sheet có đủ 13 cột bắt buộc, cộng vào dữ liệu đang dùng (hoặc tạo dataset mới) và cho agent phân tích ngay.

LLM chạy local qua Ollama, tự chọn GPU hoặc CPU. Mọi con số đều do code tính và được kiểm chứng trước khi hiển thị. Bản deploy công khai trên Vercel chỉ cho xem; import và LLM chạy khi bật app trên máy.

**Bật trên máy:** tải [file ZIP](https://github.com/GiaKhanh2474/VATOpportunity-Agent/archive/refs/heads/main.zip), giải nén, nhấp đúp `Run-VATOpportunity.bat`. Máy chỉ cần có Python 3.12–3.15; thư viện đã có sẵn trong `packages/`, không phải tải thêm gì. Nhấp đúp `Tao-Shortcut-Desktop.bat` một lần để có biểu tượng trên Desktop. Hướng dẫn chi tiết: [HUONG_DAN_CHAY_TREN_MAY.md](HUONG_DAN_CHAY_TREN_MAY.md).
