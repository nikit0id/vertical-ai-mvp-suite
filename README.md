# Vertical AI & SaaS MVP Suite (`mvp-arsenal`)

A unified **FastAPI** gateway (`gateway.py`) hosting 6 vertical B2B web prototypes with document parsing, interactive SVG/canvas configurators, Excel/CSV exports, printable A4 PDF estimates, and SQLite lead capture.

## Included Verticals

1. **`/bfl/` — Bankruptcy Dossier & 127-FZ Qualifier:** Parses creditor statements, builds `.xlsx` creditor registries, and runs an interactive eligibility checklist.
2. **`/buh/` — Accounting Primary Docs & Tax Scanner:** Extracts structured line items from receipts/invoices into `.xlsx` and summarizes tax authority requests.
3. **`/auto/` — AutoKontur 360:** Interactive clickable car-body SVG configurator for detailing, PPF wrapping, and PDR dent estimation.
4. **`/remont/` — SmetaPro:** Renovation cost estimator with instant printable A4 PDF quotes (`/remont/smeta/{token}`).
5. **`/cake/` — CakeAtelier:** Live dynamic SVG multi-tier custom cake configurator.
6. **`/water/` — AquaClick:** Fast 19L water delivery ordering + dispatcher console with CSV route export.

<p align="center">
  <img src="out_screens/01_bfl_bankrot.png" width="48%" alt="Bankruptcy Dossier MVP" />
  <img src="out_screens/03_auto_detailing.png" width="48%" alt="AutoKontur 360 MVP" />
</p>

## Quick Start

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt
cp .env.example .env
uvicorn gateway:app --host 127.0.0.1 --port 8010
```
