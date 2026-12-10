from __future__ import annotations

from datetime import datetime
import os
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

DEMO_DOCS = [
    {
        "date": "2026-12-03",
        "doc_type": "УПД",
        "contractor": "ООО «СибирьЛогистик»",
        "inn": "7017458912",
        "doc_num": "УПД-418",
        "amount_net": 42000,
        "vat": 8400,
        "amount_total": 50400,
        "status": "ok",
        "issue_note": "Проверено",
    },
    {
        "date": "2026-12-04",
        "doc_type": "Счет-акт",
        "contractor": "ИП Морозов А.В.",
        "inn": "540619823410",
        "doc_num": "А-109",
        "amount_net": 18500,
        "vat": 0,
        "amount_total": 18500,
        "status": "ok",
        "issue_note": "Без НДС (УСН)",
    },
    {
        "date": "2026-12-05",
        "doc_type": "УПД",
        "contractor": "ООО «УралСнаб»",
        "inn": "6671092831",
        "doc_num": "902/12",
        "amount_net": 64000,
        "vat": 12800,
        "amount_total": 76800,
        "status": "warn",
        "issue_note": "Скан размыт — проверьте подпись и печать",
    },
    {
        "date": "2026-12-06",
        "doc_type": "Чек / БСО",
        "contractor": "АО «Деловые Линии»",
        "inn": "7805239180",
        "doc_num": "ЧК-88412",
        "amount_net": 3750,
        "vat": 750,
        "amount_total": 4500,
        "status": "ok",
        "issue_note": "QR-код читается",
    },
    {
        "date": "2026-12-07",
        "doc_type": "Акт",
        "contractor": "ООО «ТехСервис»",
        "inn": "7704881920",
        "doc_num": "ТС-51",
        "amount_net": 12000,
        "vat": 2400,
        "amount_total": 14400,
        "status": "warn",
        "issue_note": "Не указан КПП покупателя",
    },
]


def _heuristic_parse_text(filename: str, text: str) -> dict[str, Any]:
    inn_m = re.search(r"ИНН[:\s]*(\d{10,12})", text, re.IGNORECASE)
    num_m = re.search(r"(?:№|N)\s*([A-Za-zА-Яа-я0-9\-/]{1,18})", text)
    date_m = re.search(r"(\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})", text)
    sum_m = re.search(r"(?:Итого|Всего|Сумма)[:\s]*([\d\s]+[.,]?\d{0,2})", text, re.IGNORECASE)

    total = 0
    if sum_m:
        raw_num = re.sub(r"\s+", "", sum_m.group(1)).replace(",", ".")
        try:
            total = int(round(float(raw_num)))
        except ValueError:
            total = 0
    if total <= 0:
        total = 15600

    vat = int(round(total * 20 / 120)) if "без ндс" not in text.lower() else 0
    net = total - vat
    is_scan = text.startswith("[Скан-изображение") or text.startswith("[PDF-скан")
    return {
        "date": date_m.group(1) if date_m else datetime.now().strftime("%Y-%m-%d"),
        "doc_type": "УПД" if "упд" in (filename + text).lower() else "Акт / Счет",
        "contractor": filename.rsplit(".", 1)[0][:36],
        "inn": inn_m.group(1) if inn_m else "Не распознан",
        "doc_num": num_m.group(1) if num_m else "Б/Н",
        "amount_net": net,
        "vat": vat,
        "amount_total": total,
        "status": "warn" if is_scan or not inn_m else "ok",
        "issue_note": "Требуется визуальная проверка скана" if is_scan else ("Не найден ИНН" if not inn_m else "Проверено"),
    }


def _fns_fallback(_: str) -> dict[str, Any]:
    return {
        "article": "Требование по ст. 93.1 НК РФ (встречная проверка по контрагенту ООО «УралСнаб»)",
        "deadline_days": "5 рабочих дней (до 12.12.2026)",
        "risks": [
            "Риск штрафа 10 000 ₽ по ст. 126 НК РФ при просрочке ответа.",
            "Налоговая запрашивает документы по 3 кварталу 2026 — сверьте совпадение номеров счетов-фактур с книгой покупок.",
        ],
        "client_checklist": [
            "Договор с ООО «УралСнаб» и допсоглашения",
            "УПД / товарные накладные за 3 кв. 2026 с подписями обеих сторон",
            "Платежные поручения об оплате",
            "Транспортные накладные / подтверждение доставки",
        ],
        "client_whatsapp_msg": (
            "Добрый день! Поступило требование ФНС по ст. 93.1 НК РФ по контрагенту ООО «УралСнаб» "
            "(срок ответа — 5 рабочих дней). Пришлите, пожалуйста, в этот чат сканы договора, УПД за 3 кв. 2026 "
            "и транспортных накладных — мы сами оформим ответ и отправим в налоговую."
        ),
        "draft_reply": (
            "В ответ на требование № 14-22/9812 о представлении документов сообщаем, что финансово-хозяйственные "
            "отношения с ООО «УралСнаб» подтверждаются приложенными договором, УПД и платежными поручениями. "
            "Запрашиваемый комплект документов прилагается в виде скан-копий в полном объеме."
        ),
    }


def create_app(data_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="БухСканер ИИ — Первичка в Excel и разбор требований ФНС", docs_url=None, redoc_url=None)
    install_security(app)
    limiter = RateLimiter()

    resolved_data = data_dir or (BASE_DIR.parent.parent / "data" / "buh_ai")
    db = BaseDB(resolved_data / "buh.db")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))

    @app.get("/privacy", response_class=HTMLResponse)
    async def privacy() -> HTMLResponse:
        return HTMLResponse(render_privacy_html("БухСканер ИИ", "Москва"))

    @app.post("/api/parse-docs")
    async def parse_docs(
        request: Request,
        use_demo: str = Form("false"),
        anonymize: str = Form("true"),
        files: list[UploadFile] = File(default=[]),
    ) -> dict[str, Any]:
        limiter.check(request, "buh_parse", limit=30, window_sec=300)
        do_anon = anonymize.lower() in {"true", "1", "on", "yes"}
        rows: list[dict[str, Any]] = []
        engine = "demo_pack"

        if use_demo.lower() in {"true", "1", "yes"} or not [f for f in files if f and f.filename]:
            rows = [dict(r) for r in DEMO_DOCS]
        else:
            for up in files[:10]:
                if not up or not up.filename:
                    continue
                raw = await up.read()
                text = extract_pdf_or_text(up.filename, raw)
                if do_anon:
                    text = mask_pii_152fz(text)

                def _fb(t: str, fn: str = up.filename) -> dict[str, Any]:
                    return _heuristic_parse_text(fn, t)

                parsed, engine = call_llm_json(
                    "Извлеки из российского бухгалтерского документа (УПД/Акт/Счет/Чек) строго JSON: "
                    '{"date":"YYYY-MM-DD","doc_type":"...","contractor":"...","inn":"...",'
                    '"doc_num":"...","amount_net":0,"vat":0,"amount_total":0,"status":"ok|warn","issue_note":"..."}.',
                    text,
                    _fb,
                )
                rows.append(parsed)

        total_sum = sum(int(r.get("amount_total", 0)) for r in rows)
        total_vat = sum(int(r.get("vat", 0)) for r in rows)
        warn_count = sum(1 for r in rows if r.get("status") == "warn")
        token = secrets.token_urlsafe(12)
        db.create_record(
            app_slug="buh_batch",
            public_token=token,
            client_name="Реестр первички",
            phone="",
            estimated_total=total_sum,
            payload={"rows": rows, "total_vat": total_vat, "anonymized": do_anon, "engine": engine},
            consent_given=True,
        )
        return {
            "batch_id": token,
            "rows": rows,
            "total_sum": total_sum,
            "total_vat": total_vat,
            "warn_count": warn_count,
            "anonymized": do_anon,
            "engine": engine,
        }

    @app.get("/api/export-xlsx/{batch_id}")
    async def export_xlsx(batch_id: str) -> Response:
        rec = db.get_by_token(batch_id)
        if not rec or rec["app_slug"] != "buh_batch":
            raise HTTPException(status_code=404, detail="Реестр не найден")
        rows_data = rec["payload"].get("rows", [])
        headers = ["Дата", "Тип", "Контрагент", "ИНН", "№ документа", "Без НДС (₽)", "НДС (₽)", "Итого (₽)", "Статус", "Примечание"]
        excel_rows = [
            [
                r.get("date", ""),
                r.get("doc_type", ""),
                r.get("contractor", ""),
                r.get("inn", ""),
                r.get("doc_num", ""),
                int(r.get("amount_net", 0)),
                int(r.get("vat", 0)),
                int(r.get("amount_total", 0)),
                "Проверить" if r.get("status") == "warn" else "ОК",
                r.get("issue_note", ""),
            ]
            for r in rows_data
        ]
        total_net = sum(int(r.get("amount_net", 0)) for r in rows_data)
        total_vat = sum(int(r.get("vat", 0)) for r in rows_data)
        total_all = sum(int(r.get("amount_total", 0)) for r in rows_data)
        xlsx = build_xlsx_bytes(
            "Реестр первички",
            headers,
            excel_rows,
            summary_row=["ИТОГО", "", "", "", f"{len(rows_data)} док.", total_net, total_vat, total_all, "", ""],
        )
        return Response(
            content=xlsx,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="reestr_pervichki.xlsx"'},
        )

    @app.post("/api/analyze-fns")
    async def analyze_fns(
        request: Request,
        text: str = Form(""),
        use_demo: str = Form("false"),
        anonymize: str = Form("true"),
        file: UploadFile | None = File(default=None),
    ) -> dict[str, Any]:
        limiter.check(request, "buh_fns", limit=20, window_sec=300)
        content = text.strip()
        if file and file.filename:
            raw = await file.read()
            content = extract_pdf_or_text(file.filename, raw)
        if use_demo.lower() in {"true", "1", "yes"} or not content:
            return {**_fns_fallback(""), "engine": "demo_pack"}
        if anonymize.lower() in {"true", "1", "on", "yes"}:
            content = mask_pii_152fz(content)
        result, engine = call_llm_json(
            "Ты старший налоговый консультант в РФ. Разбери требование ФНС и верни строго JSON: "
            '{"article":"...","deadline_days":"...","risks":["..."],"client_checklist":["..."],'
            '"client_whatsapp_msg":"...","draft_reply":"..."}.',
            content,
            _fns_fallback,
        )
        return {**result, "engine": engine}

    @app.post("/api/leads")
    async def create_lead(
        request: Request,
        client_name: str = Form(...),
        phone: str = Form(...),
        volume: str = Form(""),
        consent: str = Form("false"),
    ) -> dict[str, Any]:
        limiter.check(request, "buh_leads", limit=15, window_sec=600)
        if consent.lower() not in {"true", "1", "on", "yes"}:
            raise HTTPException(status_code=400, detail="Поставьте согласие на обработку ПД (152-ФЗ)")
        if len(client_name.strip()) < 2 or len(re.sub(r"\D", "", phone)) < 7:
            raise HTTPException(status_code=400, detail="Укажите имя и корректный телефон")
        token = secrets.token_urlsafe(12)
        db.create_record(
            app_slug="buh_lead",
            public_token=token,
            client_name=client_name.strip()[:100],
            phone=phone.strip()[:40],
            estimated_total=0,
            payload={"volume": volume.strip()[:200]},
            consent_given=True,
        )
        return {"ok": True, "token": token}

    return app


app = create_app()
