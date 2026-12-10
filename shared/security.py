from __future__ import annotations

from collections import defaultdict, deque
import html
import io
import time
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from PIL import Image, ImageOps, UnidentifiedImageError


def install_security(app: FastAPI) -> None:
    """Attach standard HTTP security headers to every response."""

    @app.middleware("http")
    async def _security_headers(request: Request, call_next: Any) -> Response:
        resp = await call_next(request)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
            "frame-ancestors 'none'"
        )
        return resp


class RateLimiter:
    """In-memory per-IP sliding-window rate limiter."""

    def __init__(self) -> None:
        self._buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    @staticmethod
    def _client_ip(request: Request) -> str:
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def check(self, request: Request, bucket: str, limit: int = 20, window_sec: int = 300) -> None:
        now = time.monotonic()
        key = (bucket, self._client_ip(request))
        q = self._buckets[key]
        while q and now - q[0] > window_sec:
            q.popleft()
        if len(q) >= limit:
            raise HTTPException(status_code=429, detail="Слишком много запросов. Повторите чуть позже.")
        q.append(now)


def validate_photo_bytes(raw_bytes: bytes, max_mb: int = 8) -> bytes:
    """Validate uploaded image via Pillow, strip EXIF, resize to <= 1400px, and return JPEG bytes."""
    if not raw_bytes:
        raise ValueError("Пустой файл изображения")
    if len(raw_bytes) > max_mb * 1024 * 1024:
        raise ValueError(f"Файл больше {max_mb} МБ")
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            if (img.format or "").upper() not in {"JPEG", "PNG", "WEBP"}:
                raise ValueError("Допустимы только фото JPG, PNG или WebP")
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=85, optimize=True)
            return out.getvalue()
    except UnidentifiedImageError as exc:
        raise ValueError("Файл не является корректным изображением") from exc


def render_privacy_html(default_brand: str, default_city: str = "Россия") -> str:
    """Return a clean 6-section 152-FZ privacy policy page supporting ?brand=&city=&phone=."""
    b = html.escape(default_brand)
    c = html.escape(default_city)
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Политика обработки ПД (152-ФЗ) — {b}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background:#f5f5f7; color:#1d1d1f; margin:0; padding:24px 16px; line-height:1.6; }}
  .card {{ max-width:760px; margin:0 auto; background:#fff; border-radius:18px; padding:28px; border:1px solid rgba(0,0,0,0.08); }}
  h1 {{ font-size:24px; margin:0 0 10px; }}
  h2 {{ font-size:16px; margin:18px 0 6px; }}
  p, .meta {{ font-size:14px; color:#333; margin:0 0 8px; }}
  .meta {{ color:#6e6e73; margin-bottom:18px; }}
  a {{ color:#0071e3; text-decoration:none; font-weight:600; }}
</style>
</head>
<body>
  <div class="card">
    <p style="margin-bottom:14px;"><a href="./">← Вернуться в сервис</a></p>
    <h1>Политика обработки персональных данных</h1>
    <p class="meta">Оператор ПД: <b id="pBrand">{b}</b> (<span id="pCity">{c}</span>). Контакт для обращений: <b id="pPhone">указан на главной странице</b>.</p>
    <h2>1. Общие положения</h2>
    <p>Настоящая политика составлена в соответствии с Федеральным законом от 27.07.2006 № 152-ФЗ «О персональных данных» и определяет порядок обработки и защиты данных пользователей сервиса.</p>
    <h2>2. Цели сбора персональных данных</h2>
    <p>Данные обрабатываются исключительно для предварительного расчета стоимости услуг, разбора загруженных документов, обратной связи с пользователем и исполнения заявки.</p>
    <h2>3. Правовые основания обработки</h2>
    <p>Обработка осуществляется на основании отдельного добровольного, конкретного, информированного и однозначного согласия пользователя, выраженного самостоятельной установкой отметки в форме заявки (ст. 6 152-ФЗ).</p>
    <h2>4. Объем и категории данных</h2>
    <p>Имя, номер телефона, параметры заявки и приложенные материалы/фото. Специальные категории и биометрия не собираются.</p>
    <h2>5. Локализация и сроки хранения</h2>
    <p>Запись, систематизация, накопление и хранение персональных данных граждан РФ осуществляются в базах данных на территории Российской Федерации. Факт и время согласия фиксируются в базе.</p>
    <h2>6. Права субъекта и отзыв согласия</h2>
    <p>Пользователь вправе запросить сведения об обработке, уточнение или удаление своих данных, обратившись по контактам оператора. Удаление по отзыву выполняется не позднее 30 дней.</p>
  </div>
<script>
const qs = new URLSearchParams(window.location.search);
if (qs.get("brand")) document.getElementById("pBrand").textContent = qs.get("brand").slice(0, 60);
if (qs.get("city")) document.getElementById("pCity").textContent = qs.get("city").slice(0, 40);
if (qs.get("phone")) document.getElementById("pPhone").textContent = qs.get("phone").slice(0, 30);
</script>
</body>
</html>"""
