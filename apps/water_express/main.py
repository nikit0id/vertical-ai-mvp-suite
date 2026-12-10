from __future__ import annotations

import csv
import io
from pathlib import Path
import re
import secrets
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from shared.db_base import BaseDB
from shared.security import RateLimiter, install_security, render_privacy_html

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

VALID_DISPATCH_STATUSES = {"new", "courier", "delivered", "cancelled"}


def calculate_water(
    *,
    bottles_19l: int,
    need_new_tare: bool,
    pump_mech: int,
    pump_usb: int,
    pack_05l: int,
) -> dict[str, Any]:
    b19 = max(0, min(50, int(bottles_19l)))
    unit_19l = 290 if b19 >= 5 else (320 if b19 >= 2 else 360)
    water_sum = b19 * unit_19l
    tare_sum = (b19 * 450) if (need_new_tare and b19 > 0) else 0
    pm = max(0, min(10, int(pump_mech)))
    pu = max(0, min(10, int(pump_usb)))
    pk = max(0, min(20, int(pack_05l)))
    extras = pm * 550 + pu * 1190 + pk * 420
    total = water_sum + tare_sum + extras
    return {
        "bottles_19l": b19,
        "unit_19l": unit_19l,
        "water_sum": water_sum,
        "tare_sum": tare_sum,
        "pump_mech": pm,
        "pump_usb": pu,
        "pack_05l": pk,
        "extras_sum": extras,
        "total": total,
    }


def create_app(data_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="АкваКлик — Экспресс-заказ доставки воды", docs_url=None, redoc_url=None)
    install_security(app)
    limiter = RateLimiter()

    resolved_data = data_dir or (BASE_DIR.parent.parent / "data" / "water_express")
    db = BaseDB(resolved_data / "water.db")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))

    @app.get("/dispatch", response_class=HTMLResponse)
    async def dispatch_page() -> HTMLResponse:
        return HTMLResponse((STATIC_DIR / "dispatch.html").read_text(encoding="utf-8"))

    @app.get("/privacy", response_class=HTMLResponse)
    async def privacy() -> HTMLResponse:
        return HTMLResponse(render_privacy_html("АкваКлик", "Новосибирск"))

    @app.post("/api/calculate")
    async def api_calc(request: Request) -> dict[str, Any]:
        b = await request.json()
        return calculate_water(
            bottles_19l=int(b.get("bottles_19l", 2)),
            need_new_tare=bool(b.get("need_new_tare", False)),
            pump_mech=int(b.get("pump_mech", 0)),
            pump_usb=int(b.get("pump_usb", 0)),
            pack_05l=int(b.get("pack_05l", 0)),
        )

    @app.post("/api/orders")
    async def create_order(
        request: Request,
        bottles_19l: int = Form(2),
        need_new_tare: str = Form("false"),
        pump_mech: int = Form(0),
        pump_usb: int = Form(0),
        pack_05l: int = Form(0),
        delivery_slot: str = Form("Сегодня 14:00–17:00"),
        payment_type: str = Form("СБП / Картой курьеру"),
        address: str = Form(...),
        client_name: str = Form(...),
        phone: str = Form(...),
        consent: str = Form("false"),
    ) -> dict[str, Any]:
        limiter.check(request, "water_orders", limit=25, window_sec=600)
        if consent.lower() not in {"true", "1", "on", "yes"}:
            raise HTTPException(status_code=400, detail="Поставьте согласие на обработку ПД (152-ФЗ)")
        if len(client_name.strip()) < 2 or len(re.sub(r"\D", "", phone)) < 7 or len(address.strip()) < 4:
            raise HTTPException(status_code=400, detail="Укажите имя, телефон и адрес доставки")

        calc = calculate_water(
            bottles_19l=bottles_19l,
            need_new_tare=need_new_tare.lower() in {"true", "1", "on", "yes"},
            pump_mech=pump_mech,
            pump_usb=pump_usb,
            pack_05l=pack_05l,
        )
        if calc["total"] <= 0:
            raise HTTPException(status_code=400, detail="Выберите хотя бы 1 позицию")

        token = secrets.token_urlsafe(12)
        rec = db.create_record(
            app_slug="water_order",
            public_token=token,
            client_name=client_name.strip()[:100],
            phone=phone.strip()[:40],
            estimated_total=calc["total"],
            payload={
                "calc": calc,
                "address": address.strip()[:200],
                "delivery_slot": delivery_slot.strip()[:60],
                "payment_type": payment_type.strip()[:60],
            },
            consent_given=True,
        )
        return {"ok": True, "order_id": rec["id"], "token": token, "total": calc["total"], "calc": calc}

    @app.get("/api/dispatch/orders")
    async def list_orders() -> dict[str, Any]:
        return {"orders": db.list_records("water_order", limit=100)}

    @app.patch("/api/dispatch/orders/{order_id}")
    async def update_order_status(order_id: int, request: Request) -> dict[str, Any]:
        body = await request.json()
        status = str(body.get("status", "new")).strip()
        if status not in VALID_DISPATCH_STATUSES:
            raise HTTPException(status_code=400, detail="Некорректный статус")
        updated = db.update_status(order_id, status)
        if not updated:
            raise HTTPException(status_code=404, detail="Заказ не найден")
        return {"order": updated}

    @app.get("/api/dispatch/export.csv")
    async def export_csv() -> Response:
        orders = db.list_records("water_order", limit=500)
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";")
        writer.writerow(["ID", "Дата", "Статус", "Клиент", "Телефон", "Адрес", "Интервал", "Бутыли 19л", "Оплата", "Сумма (₽)"])
        for o in orders:
            p = o["payload"]
            c = p.get("calc", {})
            writer.writerow([
                o["id"], o["created_at"], o["status"], o["client_name"], o["phone"],
                p.get("address", ""), p.get("delivery_slot", ""), c.get("bottles_19l", 0),
                p.get("payment_type", ""), o["estimated_total"],
            ])
        csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="water_orders.csv"'},
        )

    return app


app = create_app()
