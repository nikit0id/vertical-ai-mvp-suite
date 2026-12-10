from __future__ import annotations

import json
from pathlib import Path
import re
import secrets
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse

from shared.db_base import BaseDB
from shared.security import RateLimiter, install_security, render_privacy_html, validate_photo_bytes

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

CAR_CLASSES: dict[str, tuple[str, float]] = {
    "sedan": ("Седан / Хэтчбек", 1.0),
    "suv": ("Кроссовер / SUV", 1.2),
    "xl": ("Внедорожник / Минивэн", 1.4),
}

SERVICES: dict[str, tuple[str, int]] = {
    "pdr": ("Удаление вмятины без покраски (PDR)", 4500),
    "paint": ("Локальная покраска + рихтовка", 11500),
    "ppf": ("Оклейка полиуретановой бронепленкой", 14000),
    "polish": ("Полировка + керамика 9H", 6500),
    "clean": ("Детейлинг-химчистка зоны", 5500),
}

ZONES: dict[str, tuple[str, float]] = {
    "front_bumper": ("Передний бампер", 1.15),
    "hood": ("Капот", 1.35),
    "fender_fl": ("Переднее левое крыло", 1.0),
    "fender_fr": ("Переднее правое крыло", 1.0),
    "doors_l": ("Левые двери", 1.25),
    "doors_r": ("Правые двери", 1.25),
    "roof": ("Крыша", 1.4),
    "quarter_rl": ("Заднее левое крыло", 1.05),
    "quarter_rr": ("Заднее правое крыло", 1.05),
    "rear_bumper": ("Задний бампер", 1.15),
    "interior": ("Салон полностью", 2.1),
}


def calculate_auto(car_class: str, service: str, zones: list[str]) -> dict[str, Any]:
    cls_label, cls_mult = CAR_CLASSES.get(car_class, CAR_CLASSES["sedan"])
    srv_label, srv_base = SERVICES.get(service, SERVICES["pdr"])
    items = []
    total = 0
    seen: set[str] = set()
    for z in zones:
        if z in ZONES and z not in seen:
            seen.add(z)
            z_label, z_mult = ZONES[z]
            price = int(round((srv_base * z_mult * cls_mult) / 100.0) * 100)
            items.append({"zone": z, "label": z_label, "price": price})
            total += price
    return {
        "car_class": car_class,
        "car_class_label": cls_label,
        "service": service,
        "service_label": srv_label,
        "items": items,
        "total": total,
    }


def create_app(data_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="АвтоКонтур 360 — Расчет кузовного и детейлинга", docs_url=None, redoc_url=None)
    install_security(app)
    limiter = RateLimiter()

    resolved_data = data_dir or (BASE_DIR.parent.parent / "data" / "auto_detail")
    uploads_dir = resolved_data / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    db = BaseDB(resolved_data / "auto.db")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))

    @app.get("/privacy", response_class=HTMLResponse)
    async def privacy() -> HTMLResponse:
        return HTMLResponse(render_privacy_html("АвтоКонтур 360", "Екатеринбург"))

    @app.post("/api/calculate")
    async def api_calc(request: Request) -> dict[str, Any]:
        body = await request.json()
        return calculate_auto(
            str(body.get("car_class", "sedan")),
            str(body.get("service", "pdr")),
            list(body.get("zones", [])),
        )

    @app.post("/api/orders")
    async def create_order(
        request: Request,
        car_class: str = Form("sedan"),
        service: str = Form("pdr"),
        zones_json: str = Form("[]"),
        car_model: str = Form(""),
        client_name: str = Form(...),
        phone: str = Form(...),
        consent: str = Form("false"),
        photos: list[UploadFile] = File(default=[]),
    ) -> dict[str, Any]:
        limiter.check(request, "auto_orders", limit=15, window_sec=600)
        if consent.lower() not in {"true", "1", "on", "yes"}:
            raise HTTPException(status_code=400, detail="Поставьте согласие на обработку ПД (152-ФЗ)")
        if len(client_name.strip()) < 2 or len(re.sub(r"\D", "", phone)) < 7:
            raise HTTPException(status_code=400, detail="Укажите имя и корректный телефон")
        try:
            zones = json.loads(zones_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Некорректный список зон") from exc
        if not isinstance(zones, list) or not zones:
            raise HTTPException(status_code=400, detail="Выберите хотя бы одну зону на схеме авто")

        calc = calculate_auto(car_class, service, zones)
        saved_files: list[str] = []
        for up in [p for p in photos if p and p.filename][:3]:
            raw = await up.read()
            try:
                jpg = validate_photo_bytes(raw)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            fname = f"{secrets.token_hex(12)}.jpg"
            (uploads_dir / fname).write_bytes(jpg)
            saved_files.append(fname)

        token = secrets.token_urlsafe(14)
        db.create_record(
            app_slug="auto_order",
            public_token=token,
            client_name=client_name.strip()[:100],
            phone=phone.strip()[:40],
            estimated_total=calc["total"],
            payload={"calc": calc, "car_model": car_model.strip()[:80], "photos": saved_files},
            consent_given=True,
        )
        return {"ok": True, "token": token, "total": calc["total"], "photos_count": len(saved_files), "calc": calc}

    return app


app = create_app()
