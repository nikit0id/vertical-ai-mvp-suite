from __future__ import annotations

from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from apps.auto_detail.main import create_app as create_auto
from apps.bfl_ai.main import create_app as create_bfl
from apps.buh_ai.main import create_app as create_buh
from apps.cake_builder.main import create_app as create_cake
from apps.remont_smeta.main import create_app as create_remont
from apps.water_express.main import create_app as create_water
from shared.security import install_security


def create_gateway(base_data_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="B2B MVP Arsenal — Витрина 6 готовых продуктов", docs_url=None, redoc_url=None)
    install_security(app)

    root_data = base_data_dir or (Path(__file__).resolve().parent / "data")
    app.mount("/buh", create_buh(root_data / "buh_ai"))
    app.mount("/bfl", create_bfl(root_data / "bfl_ai"))
    app.mount("/auto", create_auto(root_data / "auto_detail"))
    app.mount("/cake", create_cake(root_data / "cake_builder"))
    app.mount("/remont", create_remont(root_data / "remont_smeta"))
    app.mount("/water", create_water(root_data / "water_express"))

    @app.get("/", response_class=HTMLResponse)
    async def hub() -> HTMLResponse:
        return HTMLResponse(HUB_HTML)

    return app


HUB_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>B2B MVP Arsenal — 6 живых ИИ и веб-продуктов</title>
<style>
  :root { --bg:#f5f5f7; --surface:#ffffff; --ink:#1d1d1f; --muted:#6e6e73; --line:rgba(0,0,0,0.08); --accent:#0071e3; }
  * { box-sizing:border-box; margin:0; padding:0; }
  body { font-family:-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background:var(--bg); color:var(--ink); padding:28px 18px 60px; }
  .wrap { max-width:1100px; margin:0 auto; }
  h1 { font-size:clamp(28px, 4.5vw, 44px); font-weight:800; letter-spacing:-0.03em; margin-bottom:8px; }
  .sub { color:var(--muted); font-size:16px; max-width:680px; margin-bottom:22px; }
  .pers { background:var(--surface); border:1px solid var(--line); border-radius:18px; padding:16px 18px; display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin-bottom:24px; }
  .pers input { flex:1; min-width:180px; border:1px solid #d1d5db; border-radius:10px; padding:10px 12px; font-size:14px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(310px, 1fr)); gap:16px; }
  .card { background:var(--surface); border:1px solid var(--line); border-radius:20px; padding:22px; display:flex; flex-direction:column; justify-content:space-between; gap:14px; box-shadow:0 4px 18px rgba(0,0,0,0.03); }
  .tag { display:inline-block; font-size:11px; font-weight:800; text-transform:uppercase; letter-spacing:0.06em; padding:4px 9px; border-radius:999px; margin-bottom:10px; }
  .card h2 { font-size:20px; font-weight:800; margin-bottom:6px; letter-spacing:-0.02em; }
  .card p { font-size:13.5px; color:var(--muted); line-height:1.45; }
  .foot { display:flex; justify-content:space-between; align-items:center; padding-top:12px; border-top:1px solid var(--line); }
  .price { font-weight:800; font-size:14.5px; }
  .btn { background:var(--ink); color:#fff; text-decoration:none; font-weight:700; font-size:13px; padding:9px 15px; border-radius:10px; }
  .btn:hover { background:var(--accent); }
</style>
</head>
<body>
<div class="wrap">
  <h1>Витрина 6 готовых B2B-продуктов</h1>
  <p class="sub">Каждый продукт работает на Python + FastAPI + SQLite, учитывает 152-ФЗ (снятая галочка, политика РКН, РФ-сервер) и адаптируется под любого клиента за 1 день.</p>

  <div class="pers">
    <span style="font-size:13px; font-weight:700;">Быстрая персонализация всех ссылок:</span>
    <input id="pBrand" placeholder="Название клиента (напр. БухГрад)">
    <input id="pCity" placeholder="Город (напр. Санкт-Петербург)">
  </div>

  <div class="grid">
    <article class="card">
      <div>
        <span class="tag" style="background:#eef2ff;color:#4f46e5;">Бухгалтерия · ИИ</span>
        <h2>БухСканер ИИ</h2>
        <p>Приемщик первички (УПД, чеки, акты, PDF) в чистый реестр .XLSX + разбор требований ФНС с чеклистом для клиента и обезличиванием по 152-ФЗ.</p>
      </div>
      <div class="foot"><span class="price">35 000 – 75 000 ₽</span><a class="btn mvp-link" data-base="buh/" href="buh/">Открыть демо →</a></div>
    </article>

    <article class="card">
      <div>
        <span class="tag" style="background:#dcfce7;color:#0f2922;">Юристы БФЛ · ИИ</span>
        <h2>БанкротДосье 127-ФЗ</h2>
        <p>Разбор пачки справок должника в Excel-реестр кредиторов + авто-чеклист для Арбитражного суда (ст. 213.4) + клиентский квалификатор за 40 сек.</p>
      </div>
      <div class="foot"><span class="price">35 000 – 70 000 ₽</span><a class="btn mvp-link" data-base="bfl/" href="bfl/">Открыть демо →</a></div>
    </article>

    <article class="card">
      <div>
        <span class="tag" style="background:#ffedd5;color:#c2410c;">Авто · Детейлинг / PDR</span>
        <h2>АвтоКонтур 360</h2>
        <p>Интерактивная векторная схема кузова авто (клик по нужным элементам), класс авто, загрузка фото царапин и мгновенный расчет стоимости.</p>
      </div>
      <div class="foot"><span class="price">15 000 – 30 000 ₽</span><a class="btn mvp-link" data-base="auto/" href="auto/">Открыть демо →</a></div>
    </article>

    <article class="card">
      <div>
        <span class="tag" style="background:#ffe4e6;color:#e11d48;">Кондитеры · Декабрь</span>
        <h2>ТортАтелье</h2>
        <p>Живой визуальный конструктор тортов (бенто и 1–3 яруса, 6 цветов крема, декор, ягоды, подтеки, живая надпись на торте) -> готовое ТЗ кондитеру.</p>
      </div>
      <div class="foot"><span class="price">7 900 – 14 900 ₽</span><a class="btn mvp-link" data-base="cake/" href="cake/">Открыть демо →</a></div>
    </article>

    <article class="card">
      <div>
        <span class="tag" style="background:#fef3c7;color:#b45309;">Ремонт и плитка</span>
        <h2>СметаПро A4 PDF</h2>
        <p>Калькулятор ремонта санузлов и квартир с авторасчетом площади стен и мгновенной генерацией печатной КП-сметы формата А4 в PDF.</p>
      </div>
      <div class="foot"><span class="price">15 000 – 35 000 ₽</span><a class="btn mvp-link" data-base="remont/" href="remont/">Открыть демо →</a></div>
    </article>

    <article class="card">
      <div>
        <span class="tag" style="background:#e0f2fe;color:#0284c7;">Доставка воды</span>
        <h2>АкваКлик</h2>
        <p>Экспресс-заказ воды 19л в 2 клика с оптовой сеткой, повтором прошлого заказа в 1 нажатие, живым табло оператора и выгрузкой CSV в Excel.</p>
      </div>
      <div class="foot"><span class="price">15 000 – 25 000 ₽</span><a class="btn mvp-link" data-base="water/" href="water/">Открыть демо →</a></div>
    </article>
  </div>
</div>
<script>
function syncLinks() {
  const b = document.getElementById("pBrand").value.trim();
  const c = document.getElementById("pCity").value.trim();
  const q = new URLSearchParams();
  if (b) q.set("brand", b);
  if (c) q.set("city", c);
  const qs = q.toString() ? "?" + q.toString() : "";
  document.querySelectorAll(".mvp-link").forEach(a => a.href = a.dataset.base + qs);
}
document.getElementById("pBrand").oninput = syncLinks;
document.getElementById("pCity").oninput = syncLinks;
</script>
</body>
</html>"""


app = create_gateway()
