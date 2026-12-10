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

TIERS: dict[str, tuple[str, float, int]] = {
    "bento": ("Бенто-торт (0.5 кг)", 0.5, 1800),
    "tier1": ("1 ярус (от 1.5 кг)", 2.0, 2100),
    "tier2": ("2 яруса (от 3.5 кг)", 4.0, 2300),
    "tier3": ("3 яруса свадебный (от 6 кг)", 6.5, 2500),
}

FILLINGS = {
    "pistachio": "Фисташка — малина",
    "snickers": "Шоколад — карамель (Сникерс)",
    "mango": "Манго — маракуйя",
    "red_velvet": "Красный бархат — вишня",
    "berry": "Ваниль — клубничный конфи",
}

DECORS: dict[str, tuple[str, int]] = {
    "berries": ("Свежие ягоды", 550),
    "drip": ("Шоколадные подтеки", 350),
    "gold": ("Сусальное золото", 450),
    "topper": ("Акриловый топпер", 400),
}


def calculate_cake(tier: str, weight_kg: float, decors: list[str]) -> dict[str, Any]:
    t_label, def_w, per_kg = TIERS.get(tier, TIERS["tier1"])
    w = max(0.5, min(12.0, float(weight_kg or def_w)))
    base = per_kg if tier == "bento" else int(round((w * per_kg) / 50.0) * 50)
    decor_items = []
    decor_sum = 0
    for dk in decors:
        if dk in DECORS:
            dl, dp = DECORS[dk]
            decor_items.append({"key": dk, "label": dl, "price": dp})
            decor_sum += dp
    return {
        "tier": tier,
        "tier_label": t_label,
        "weight_kg": round(w, 1),
        "base_price": base,
        "decors": decor_items,
        "decor_sum": decor_sum,
        "total": base + decor_sum,
    }


def create_app(data_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="ТортАтелье — Визуальный конструктор тортов", docs_url=None, redoc_url=None)
    install_security(app)
    limiter = RateLimiter()

    resolved_data = data_dir or (BASE_DIR.parent.parent / "data" / "cake_builder")
    uploads_dir = resolved_data / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    db = BaseDB(resolved_data / "cake.db")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))

    @app.get("/privacy", response_class=HTMLResponse)
    async def privacy() -> HTMLResponse:
        return HTMLResponse(render_privacy_html("ТортАтелье", "Москва"))

    @app.post("/api/calculate")
    async def api_calc(request: Request) -> dict[str, Any]:
        body = await request.json()
        return calculate_cake(
            str(body.get("tier", "tier1")),
            float(body.get("weight_kg", 2.0)),
            list(body.get("decors", [])),
        )

    @app.post("/api/orders")
    async def create_order(
        request: Request,
        tier: str = Form("tier1"),
        weight_kg: float = Form(2.0),
        color: str = Form("#FFFDF9"),
        filling: str = Form("pistachio"),
        decors_json: str = Form("[]"),
        inscription: str = Form(""),
        event_date: str = Form(""),
        client_name: str = Form(...),
        phone: str = Form(...),
        consent: str = Form("false"),
        ref_photo: UploadFile | None = File(default=None),
    ) -> dict[str, Any]:
        limiter.check(request, "cake_orders", limit=20, window_sec=600)
        if consent.lower() not in {"true", "1", "on", "yes"}:
            raise HTTPException(status_code=400, detail="Поставьте согласие на обработку ПД (152-ФЗ)")
        if len(client_name.strip()) < 2 or len(re.sub(r"\D", "", phone)) < 7:
            raise HTTPException(status_code=400, detail="Укажите имя и корректный телефон")
        try:
            decors = json.loads(decors_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Некорректный формат декора") from exc

        calc = calculate_cake(tier, weight_kg, decors if isinstance(decors, list) else [])
        photo_file = ""
        if ref_photo and ref_photo.filename:
            raw = await ref_photo.read()
            try:
                jpg = validate_photo_bytes(raw)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            photo_file = f"{secrets.token_hex(12)}.jpg"
            (uploads_dir / photo_file).write_bytes(jpg)

        token = secrets.token_urlsafe(12)
        db.create_record(
            app_slug="cake_order",
            public_token=token,
            client_name=client_name.strip()[:100],
            phone=phone.strip()[:40],
            estimated_total=calc["total"],
            payload={
                "calc": calc,
                "color": color[:20],
                "filling": FILLINGS.get(filling, filling[:40]),
                "inscription": inscription.strip()[:60],
                "event_date": event_date.strip()[:20],
                "ref_photo": photo_file,
            },
            consent_given=True,
        )
        return {"ok": True, "token": token, "total": calc["total"]}

    return app


app = create_app()
