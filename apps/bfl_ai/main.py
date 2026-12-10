from __future__ import annotations

from pathlib import Path
import re
import secrets
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response

from shared.db_base import BaseDB
from shared.excel_export import build_xlsx_bytes
from shared.llm_client import call_llm_json, extract_pdf_or_text, mask_pii_152fz
from shared.security import RateLimiter, install_security, render_privacy_html

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

DEMO_CREDITORS = [
    {
        "creditor_name": "ПАО «Сбербанк»",
        "bik_inn": "ИНН 7707083893 · БИК 044525225",
        "contract_no": "КД № 9012441 от 14.03.2023",
        "principal_rub": 485000,
        "penalties_rub": 42100,
        "total_rub": 527100,
        "is_pledged": False,
    },
    {
        "creditor_name": "АО «ТБанк»",
        "bik_inn": "ИНН 7710140679 · БИК 044525974",
        "contract_no": "Кредитная карта № 04918273",
        "principal_rub": 215000,
        "penalties_rub": 28400,
        "total_rub": 243400,
        "is_pledged": False,
    },
    {
        "creditor_name": "АО «Альфа-Банк»",
        "bik_inn": "ИНН 7728168971 · БИК 044525593",
        "contract_no": "Потребкредит № PIL-88412",
        "principal_rub": 310000,
        "penalties_rub": 19500,
        "total_rub": 329500,
        "is_pledged": False,
    },
    {
        "creditor_name": "ООО МФК «Займер»",
        "bik_inn": "ИНН 5406836941",
        "contract_no": "Договор микрозайма № 773190",
        "principal_rub": 45000,
        "penalties_rub": 31500,
        "total_rub": 76500,
        "is_pledged": False,
    },
    {
        "creditor_name": "ФССП (ИП № 44192/25/54001)",
        "bik_inn": "Исполнительский сбор",
        "contract_no": "Постановление от 11.09.2025",
        "principal_rub": 24800,
        "penalties_rub": 0,
        "total_rub": 24800,
        "is_pledged": False,
    },
]

DEMO_CHECKLIST = [
    {"name": "Паспорт РФ (все страницы) и СНИЛС / ИНН", "present": True, "note": "Найдено в пакете"},
    {"name": "Справки банков о размере задолженности", "present": True, "note": "4 кредитора распознаны"},
    {"name": "Постановления ФССП о возбуждении ИП", "present": True, "note": "1 постановление найдено"},
    {"name": "Выписка ЕГРН о правах на недвижимость (3 года)", "present": False, "note": "НЕ ХВАТАЕТ — запросить через Госуслуги"},
    {"name": "Справка ГИБДД о наличии/сделках с ТС за 3 года", "present": False, "note": "НЕ ХВАТАЕТ — обязательна для Арбитражного суда"},
    {"name": "Справка 2-НДФЛ / выписка СФР о доходах", "present": False, "note": "НЕ ХВАТАЕТ — нужна для заявления по ст. 213.4"},
]


def _dossier_fallback(raw_text: str) -> dict[str, Any]:
    low = raw_text.lower()
    creditors = [dict(c) for c in DEMO_CREDITORS]
    if raw_text and not raw_text.startswith("[Скан"):
        m_sum = re.search(r"(\d[\d\s]{4,10})\s*(?:руб|₽)", raw_text, re.IGNORECASE)
        if m_sum:
            val = int(re.sub(r"\s+", "", m_sum.group(1)))
            creditors = [
                {
                    "creditor_name": "Распознанный кредитор из загруженного файла",
                    "bik_inn": "Уточнить БИК",
                    "contract_no": "Из загруженного документа",
                    "principal_rub": val,
                    "penalties_rub": 0,
                    "total_rub": val,
                    "is_pledged": "залог" in low or "ипотек" in low,
                }
            ]
    checklist = [dict(item) for item in DEMO_CHECKLIST]
    if "егрн" in low:
        checklist[3]["present"] = True
        checklist[3]["note"] = "Обнаружено в пакете"
    if "гибдд" in low:
        checklist[4]["present"] = True
        checklist[4]["note"] = "Обнаружено в пакете"
    return {"creditors": creditors, "court_checklist": checklist}


def create_app(data_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="БанкротДосье 127-ФЗ — ИИ-разборщик и квалификатор", docs_url=None, redoc_url=None)
    install_security(app)
    limiter = RateLimiter()

    resolved_data = data_dir or (BASE_DIR.parent.parent / "data" / "bfl_ai")
    db = BaseDB(resolved_data / "bfl.db")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))

    @app.get("/privacy", response_class=HTMLResponse)
    async def privacy() -> HTMLResponse:
        return HTMLResponse(render_privacy_html("БанкротДосье 127-ФЗ", "Москва"))

    @app.post("/api/analyze-dossier")
    async def analyze_dossier(
        request: Request,
        use_demo: str = Form("false"),
        anonymize: str = Form("true"),
        files: list[UploadFile] = File(default=[]),
    ) -> dict[str, Any]:
        limiter.check(request, "bfl_dossier", limit=30, window_sec=300)
        do_anon = anonymize.lower() in {"true", "1", "on", "yes"}
        uploaded = [f for f in files if f and f.filename]

        if use_demo.lower() in {"true", "1", "yes"} or not uploaded:
            parsed = {"creditors": [dict(c) for c in DEMO_CREDITORS], "court_checklist": [dict(x) for x in DEMO_CHECKLIST]}
            engine = "demo_pack"
        else:
            texts: list[str] = []
            for up in uploaded[:10]:
                raw = await up.read()
                t = extract_pdf_or_text(up.filename or "doc.pdf", raw)
                if do_anon:
                    t = mask_pii_152fz(t)
                texts.append(f"--- {up.filename} ---\n{t}")
            combined = "\n\n".join(texts)
            parsed, engine = call_llm_json(
                "Ты помощник арбитражного управляющего по 127-ФЗ. Извлеки список кредиторов и проверь комплектность "
                'документов. Верни строго JSON: {"creditors":[{"creditor_name":"...","bik_inn":"...",'
                '"contract_no":"...","principal_rub":0,"penalties_rub":0,"total_rub":0,"is_pledged":false}],'
                '"court_checklist":[{"name":"...","present":true,"note":"..."}]}.',
                combined,
                _dossier_fallback,
            )

        creditors = parsed.get("creditors", DEMO_CREDITORS)
        checklist = parsed.get("court_checklist", DEMO_CHECKLIST)
        total_debt = sum(int(c.get("total_rub", 0)) for c in creditors)
        missing_count = sum(1 for item in checklist if not item.get("present"))

        token = secrets.token_urlsafe(12)
        db.create_record(
            app_slug="bfl_dossier",
            public_token=token,
            client_name="Досье должника",
            phone="",
            estimated_total=total_debt,
            payload={"creditors": creditors, "court_checklist": checklist, "anonymized": do_anon, "engine": engine},
            consent_given=True,
        )
        return {
            "dossier_id": token,
            "creditors": creditors,
            "court_checklist": checklist,
            "total_debt": total_debt,
            "missing_count": missing_count,
            "anonymized": do_anon,
            "engine": engine,
        }

    @app.get("/api/export-xlsx/{dossier_id}")
    async def export_xlsx(dossier_id: str) -> Response:
        rec = db.get_by_token(dossier_id)
        if not rec or rec["app_slug"] != "bfl_dossier":
            raise HTTPException(status_code=404, detail="Досье не найдено")
        creditors = rec["payload"].get("creditors", [])
        headers = ["Кредитор", "ИНН / БИК", "Договор", "Основной долг (₽)", "Пени и штрафы (₽)", "Всего (₽)", "Залог"]
        rows = [
            [
                c.get("creditor_name", ""),
                c.get("bik_inn", ""),
                c.get("contract_no", ""),
                int(c.get("principal_rub", 0)),
                int(c.get("penalties_rub", 0)),
                int(c.get("total_rub", 0)),
                "Да (риск)" if c.get("is_pledged") else "Нет",
            ]
            for c in creditors
        ]
        p_sum = sum(int(c.get("principal_rub", 0)) for c in creditors)
        pen_sum = sum(int(c.get("penalties_rub", 0)) for c in creditors)
        tot_sum = sum(int(c.get("total_rub", 0)) for c in creditors)
        xlsx = build_xlsx_bytes(
            "Реестр кредиторов 127-ФЗ",
            headers,
            rows,
            summary_row=["ИТОГО", "", f"{len(creditors)} кред.", p_sum, pen_sum, tot_sum, ""],
        )
        return Response(
            content=xlsx,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="reestr_kreditorov_127fz.xlsx"'},
        )

    @app.post("/api/qualify")
    async def qualify_client(
        request: Request,
        debt_amount: int = Form(...),
        overdue_months: int = Form(0),
        has_mortgage: str = Form("false"),
        deals_3y: str = Form("false"),
        official_income: int = Form(0),
        client_name: str = Form(...),
        phone: str = Form(...),
        consent: str = Form("false"),
    ) -> dict[str, Any]:
        limiter.check(request, "bfl_qualify", limit=20, window_sec=600)
        if consent.lower() not in {"true", "1", "on", "yes"}:
            raise HTTPException(status_code=400, detail="Нужно согласие на обработку персональных данных (152-ФЗ)")
        if len(client_name.strip()) < 2 or len(re.sub(r"\D", "", phone)) < 7:
            raise HTTPException(status_code=400, detail="Укажите имя и корректный телефон")

        mortgage = has_mortgage.lower() in {"true", "1", "on", "yes"}
        deals = deals_3y.lower() in {"true", "1", "on", "yes"}

        if debt_amount < 250000:
            verdict = "Долг до 250 000 ₽ — судебное банкротство экономически невыгодно, возможна процедура МФЦ при закрытых ИП."
            temp = "Низкий приоритет"
        elif mortgage or deals:
            verdict = "Подходите под судебное списание по 127-ФЗ, но требуется стратегия защиты ипотеки / анализа сделок за 3 года."
            temp = "ГОРЯЧИЙ ЛИД (нужен юрист)"
        elif debt_amount >= 350000:
            verdict = "Высокая вероятность полного списания долгов через Арбитражный суд по 127-ФЗ (единственное жилье сохраняется)."
            temp = "ГОРЯЧИЙ ЛИД"
        else:
            verdict = "Подходите под процедуру списания долгов (суд или МФЦ) — нужна проверка структуры кредиторов."
            temp = "Целевой лид"

        token = secrets.token_urlsafe(12)
        db.create_record(
            app_slug="bfl_lead",
            public_token=token,
            client_name=client_name.strip()[:100],
            phone=phone.strip()[:40],
            estimated_total=max(0, debt_amount),
            payload={
                "debt_amount": debt_amount,
                "overdue_months": overdue_months,
                "has_mortgage": mortgage,
                "deals_3y": deals,
                "official_income": official_income,
                "verdict": verdict,
                "lead_temp": temp,
            },
            consent_given=True,
        )
        return {"ok": True, "token": token, "verdict": verdict, "lead_temp": temp}

    return app


app = create_app()
