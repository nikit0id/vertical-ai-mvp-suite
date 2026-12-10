from __future__ import annotations

from datetime import datetime, timedelta
import html
import json
import math
from pathlib import Path
import re
import secrets
from typing import Any

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse

from shared.db_base import BaseDB
from shared.security import RateLimiter, install_security, render_privacy_html

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

WORK_PRICES: dict[str, tuple[str, str, int]] = {
    "demolition": ("Демонтаж старых покрытий", "м²", 450),
    "plaster": ("Штукатурка стен по маякам", "м²", 850),
    "screed": ("Стяжка / наливной пол", "м²", 700),
    "waterproof": ("Гидроизоляция пола и мокрых зон", "м²", 550),
    "tiling_floor": ("Укладка керамогранита на пол", "м²", 2200),
    "tiling_walls": ("Укладка плитки / керамогранита на стены", "м²", 2400),
    "grout_epoxy": ("Эпоксидная затирка швов", "м²", 480),
    "ceiling": ("Монтаж натяжного потолка", "м²", 950),
}


def calculate_remont(
    *,
    floor_m2: float,
    ceiling_h: float,
    tile_corners_m: float,
    plumbing_pts: int,
    electric_pts: int,
    works: list[str],
    with_materials: bool,
) -> dict[str, Any]:
    fl = max(1.0, min(300.0, float(floor_m2 or 6.0)))
    ch = max(2.0, min(5.0, float(ceiling_h or 2.7)))
    # Approximate wall area for room perimeter based on square/rectangular geometry minus door
    perim = 4.0 * math.sqrt(fl)
    walls_m2 = round(max(4.0, perim * ch - 1.8), 1)

    lines: list[dict[str, Any]] = []
    works_sub = 0

    for wk in works:
        if wk not in WORK_PRICES:
            continue
        name, unit, price = WORK_PRICES[wk]
        qty = walls_m2 if wk in {"plaster", "tiling_walls"} else (round(fl + walls_m2 * 0.4, 1) if wk == "grout_epoxy" else round(fl, 1))
        line_total = int(round((qty * price) / 100.0) * 100)
        lines.append({"name": name, "unit": unit, "qty": qty, "unit_price": price, "line_total": line_total})
        works_sub += line_total

    if tile_corners_m > 0:
        qty = round(min(60.0, float(tile_corners_m)), 1)
        lt = int(round(qty * 1100))
        lines.append({"name": "Запил плитки под 45° (внешние углы)", "unit": "п.м", "qty": qty, "unit_price": 1100, "line_total": lt})
        works_sub += lt
    if plumbing_pts > 0:
        pts = min(40, int(plumbing_pts))
        lt = pts * 3200
        lines.append({"name": "Разводка сантехточек (ХВС/ГВС/канализация)", "unit": "точка", "qty": pts, "unit_price": 3200, "line_total": lt})
        works_sub += lt
    if electric_pts > 0:
        pts = min(100, int(electric_pts))
        lt = pts * 1200
        lines.append({"name": "Электромонтаж (розетки, свет, штробление)", "unit": "точка", "qty": pts, "unit_price": 1200, "line_total": lt})
        works_sub += lt

    materials_total = int(round((works_sub * 0.38) / 100.0) * 100) if with_materials else 0
    total = works_sub + materials_total
    days = max(3, min(90, int(round(works_sub / 18000.0)) + 2))
    return {
        "floor_m2": round(fl, 1),
        "walls_m2": walls_m2,
        "lines": lines,
        "works_subtotal": works_sub,
        "materials_total": materials_total,
        "total": total,
        "est_days": days,
    }


def create_app(data_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="СметаПро — Калькулятор ремонта и PDF-смета", docs_url=None, redoc_url=None)
    install_security(app)
    limiter = RateLimiter()

    resolved_data = data_dir or (BASE_DIR.parent.parent / "data" / "remont_smeta")
    db = BaseDB(resolved_data / "remont.db")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse((STATIC_DIR / "index.html").read_text(encoding="utf-8"))

    @app.get("/privacy", response_class=HTMLResponse)
    async def privacy() -> HTMLResponse:
        return HTMLResponse(render_privacy_html("СметаПро", "Красноярск"))

    @app.post("/api/calculate")
    async def api_calc(request: Request) -> dict[str, Any]:
        b = await request.json()
        return calculate_remont(
            floor_m2=float(b.get("floor_m2", 6)),
            ceiling_h=float(b.get("ceiling_h", 2.7)),
            tile_corners_m=float(b.get("tile_corners_m", 4)),
            plumbing_pts=int(b.get("plumbing_pts", 4)),
            electric_pts=int(b.get("electric_pts", 6)),
            works=list(b.get("works", [])),
            with_materials=bool(b.get("with_materials", False)),
        )

    @app.post("/api/estimates")
    async def create_estimate(
        request: Request,
        calc_json: str = Form(...),
        client_name: str = Form(...),
        phone: str = Form(...),
        brand: str = Form("СметаПро"),
        city: str = Form("Красноярск"),
        consent: str = Form("false"),
    ) -> dict[str, Any]:
        limiter.check(request, "remont_est", limit=20, window_sec=600)
        if consent.lower() not in {"true", "1", "on", "yes"}:
            raise HTTPException(status_code=400, detail="Поставьте согласие на обработку ПД (152-ФЗ)")
        if len(client_name.strip()) < 2 or len(re.sub(r"\D", "", phone)) < 7:
            raise HTTPException(status_code=400, detail="Укажите имя и корректный телефон")
        try:
            inp = json.loads(calc_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Некорректные данные расчета") from exc

        calc = calculate_remont(
            floor_m2=float(inp.get("floor_m2", 6)),
            ceiling_h=float(inp.get("ceiling_h", 2.7)),
            tile_corners_m=float(inp.get("tile_corners_m", 0)),
            plumbing_pts=int(inp.get("plumbing_pts", 0)),
            electric_pts=int(inp.get("electric_pts", 0)),
            works=list(inp.get("works", [])),
            with_materials=bool(inp.get("with_materials", False)),
        )
        token = secrets.token_urlsafe(12)
        db.create_record(
            app_slug="remont_estimate",
            public_token=token,
            client_name=client_name.strip()[:100],
            phone=phone.strip()[:40],
            estimated_total=calc["total"],
            payload={"calc": calc, "brand": brand.strip()[:50], "city": city.strip()[:40]},
            consent_given=True,
        )
        return {"ok": True, "token": token, "smeta_url": f"smeta/{token}", "total": calc["total"]}

    @app.get("/smeta/{token}", response_class=HTMLResponse)
    async def printable_smeta(token: str) -> HTMLResponse:
        rec = db.get_by_token(token)
        if not rec or rec["app_slug"] != "remont_estimate":
            raise HTTPException(status_code=404, detail="Смета не найдена")
        p = rec["payload"]
        calc = p["calc"]
        brand = html.escape(p.get("brand") or "СметаПро")
        city = html.escape(p.get("city") or "")
        cname = html.escape(rec["client_name"])
        cphone = html.escape(rec["phone"])
        valid_until = (datetime.now() + timedelta(days=14)).strftime("%d.%m.%Y")

        rows_html = "".join(
            f"<tr><td>{i}</td><td>{html.escape(r['name'])}</td><td>{html.escape(r['unit'])}</td>"
            f"<td>{r['qty']}</td><td>{r['unit_price']:,} ₽</td><td><b>{r['line_total']:,} ₽</b></td></tr>".replace(",", " ")
            for i, r in enumerate(calc["lines"], 1)
        )
        mat_row = (
            f"<tr><td colspan='5'>Черновые материалы (клей, грунт, смеси, расходники ~38%)</td>"
            f"<td><b>{calc['materials_total']:,} ₽</b></td></tr>".replace(",", " ")
            if calc["materials_total"] > 0
            else ""
        )
        tot_fmt = f"{calc['total']:,} ₽".replace(",", " ")
        return HTMLResponse(f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<title>КП-Смета #{rec['id']} — {brand}</title>
<style>
  body {{ font-family: "Segoe UI", Arial, sans-serif; background:#e5e5e0; margin:0; padding:24px; color:#121212; }}
  .sheet {{ max-width:820px; margin:0 auto; background:#fff; padding:36px 40px; border:1.5px solid #121212; }}
  .top {{ display:flex; justify-content:space-between; border-bottom:2px solid #121212; padding-bottom:14px; margin-bottom:20px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; margin:16px 0; }}
  th, td {{ border:1px solid #cbd5e1; padding:8px 10px; text-align:left; }}
  th {{ background:#121212; color:#fff; font-size:11.5px; text-transform:uppercase; }}
  .tot {{ display:flex; justify-content:space-between; font-size:22px; font-weight:800; border-top:2px solid #121212; padding-top:12px; margin-top:12px; }}
  .no-print {{ max-width:820px; margin:0 auto 14px; display:flex; justify-content:space-between; }}
  .btn {{ background:#121212; color:#fff; border:none; padding:10px 18px; font-weight:700; cursor:pointer; text-decoration:none; font-size:13.5px; }}
  @media print {{ body {{ background:#fff; padding:0; }} .no-print {{ display:none; }} .sheet {{ border:none; padding:0; }} }}
</style>
</head>
<body>
  <div class="no-print">
    <a class="btn" href="../">← Назад к калькулятору</a>
    <button class="btn" onclick="window.print()">Печать / Сохранить в PDF</button>
  </div>
  <div class="sheet">
    <div class="top">
      <div><h1 style="margin:0;font-size:22px;">{brand}</h1><div style="font-size:13px;color:#555;">{city} · Предварительная смета на работы</div></div>
      <div style="text-align:right;font-size:13px;"><b>Смета № {rec['id']}</b><br>Действует до {valid_until}</div>
    </div>
    <div style="font-size:13.5px;margin-bottom:12px;">
      <b>Заказчик:</b> {cname} ({cphone}) · <b>Пол:</b> {calc['floor_m2']} м² · <b>Стены:</b> ~{calc['walls_m2']} м² · <b>Срок:</b> ~{calc['est_days']} дн.
    </div>
    <table>
      <thead><tr><th>#</th><th>Наименование работ</th><th>Ед.</th><th>Кол-во</th><th>Цена</th><th>Сумма</th></tr></thead>
      <tbody>{rows_html}{mat_row}</tbody>
    </table>
    <div class="tot"><span>ИТОГО ПО СМЕТЕ</span><span>{tot_fmt}</span></div>
    <p style="font-size:12px;color:#555;margin-top:18px;">Условия: поэтапная оплата по факту выполненных работ, гарантия по договору 12 месяцев. Точный объем фиксируется на бесплатном замере.</p>
  </div>
</body>
</html>""")

    return app


app = create_app()
