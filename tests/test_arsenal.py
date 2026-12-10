from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image

from gateway import create_gateway


def make_jpeg_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (400, 300), color=(210, 120, 60)).save(buf, format="JPEG")
    return buf.getvalue()


class TestMvpArsenal(unittest.TestCase):
    def test_all_six_mvps_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = create_gateway(Path(tmp))
            client = TestClient(app)

            # 0. Master Hub
            hub = client.get("/")
            self.assertEqual(hub.status_code, 200)
            for slug in ("buh/", "bfl/", "auto/", "cake/", "remont/", "water/"):
                self.assertIn(slug, hub.text)

            # 1. BUH AI: parse demo docs -> valid .xlsx -> FNS -> 152-FZ
            buh_res = client.post("/buh/api/parse-docs", data={"use_demo": "true", "anonymize": "true"})
            self.assertEqual(buh_res.status_code, 200)
            buh_data = buh_res.json()
            self.assertEqual(len(buh_data["rows"]), 5)
            xlsx_r = client.get(f"/buh/api/export-xlsx/{buh_data['batch_id']}")
            self.assertEqual(xlsx_r.status_code, 200)
            wb = load_workbook(io.BytesIO(xlsx_r.content))
            self.assertGreaterEqual(wb.active.max_row, 6)

            fns_r = client.post("/buh/api/analyze-fns", data={"use_demo": "true"})
            self.assertEqual(fns_r.status_code, 200)
            self.assertIn("client_checklist", fns_r.json())
            self.assertEqual(client.get("/buh/privacy").status_code, 200)
            self.assertEqual(
                client.post("/buh/api/leads", data={"client_name": "Мария", "phone": "+79001234567", "consent": "false"}).status_code,
                400,
            )

            # 2. BFL AI: debtor dossier -> valid .xlsx + client qualifier
            bfl_r = client.post("/bfl/api/analyze-dossier", data={"use_demo": "true", "anonymize": "true"})
            self.assertEqual(bfl_r.status_code, 200)
            bfl_d = bfl_r.json()
            self.assertEqual(len(bfl_d["creditors"]), 5)
            bfl_xlsx = client.get(f"/bfl/api/export-xlsx/{bfl_d['dossier_id']}")
            self.assertEqual(bfl_xlsx.status_code, 200)
            wb2 = load_workbook(io.BytesIO(bfl_xlsx.content))
            self.assertGreaterEqual(wb2.active.max_row, 6)

            q_r = client.post(
                "/bfl/api/qualify",
                data={
                    "debt_amount": "750000",
                    "overdue_months": "5",
                    "has_mortgage": "false",
                    "deals_3y": "false",
                    "official_income": "40000",
                    "client_name": "Алексей",
                    "phone": "+79005554433",
                    "consent": "true",
                },
            )
            self.assertEqual(q_r.status_code, 200)
            self.assertIn("ГОРЯЧИЙ", q_r.json()["lead_temp"])

            # 3. AUTO DETAIL: zone calc + photo upload
            ac = client.post("/auto/api/calculate", json={"car_class": "suv", "service": "pdr", "zones": ["hood", "front_bumper"]})
            self.assertEqual(ac.status_code, 200)
            self.assertGreater(ac.json()["total"], 10000)

            ao = client.post(
                "/auto/api/orders",
                data={
                    "car_class": "suv",
                    "service": "paint",
                    "zones_json": json.dumps(["hood"]),
                    "car_model": "BMW X5",
                    "client_name": "Дмитрий",
                    "phone": "+79002223344",
                    "consent": "true",
                },
                files=[("photos", ("dent.jpg", make_jpeg_bytes(), "image/jpeg"))],
            )
            self.assertEqual(ao.status_code, 200)
            self.assertEqual(ao.json()["photos_count"], 1)

            # 4. CAKE BUILDER: tier + decor calc + order
            cc = client.post("/cake/api/calculate", json={"tier": "tier2", "weight_kg": 4.0, "decors": ["berries", "gold"]})
            self.assertEqual(cc.status_code, 200)
            self.assertEqual(cc.json()["total"], 10200)
            co = client.post(
                "/cake/api/orders",
                data={
                    "tier": "tier2",
                    "weight_kg": "4.0",
                    "decors_json": json.dumps(["berries"]),
                    "inscription": "С днем рождения!",
                    "client_name": "Елена",
                    "phone": "+79008887766",
                    "consent": "true",
                },
            )
            self.assertEqual(co.status_code, 200)

            # 5. REMONT SMETA: calc + printable A4 smeta HTML
            rc = client.post(
                "/remont/api/calculate",
                json={"floor_m2": 6, "ceiling_h": 2.7, "tile_corners_m": 4, "plumbing_pts": 4, "electric_pts": 6, "works": ["tiling_floor", "tiling_walls"], "with_materials": True},
            )
            self.assertEqual(rc.status_code, 200)
            self.assertGreater(rc.json()["total"], 50000)
            re_r = client.post(
                "/remont/api/estimates",
                data={
                    "calc_json": json.dumps({"floor_m2": 6, "ceiling_h": 2.7, "works": ["tiling_floor", "tiling_walls"], "with_materials": False}),
                    "client_name": "Иван",
                    "phone": "+79007776655",
                    "consent": "true",
                },
            )
            self.assertEqual(re_r.status_code, 200)
            smeta_page = client.get(f"/remont/{re_r.json()['smeta_url']}")
            self.assertEqual(smeta_page.status_code, 200)
            self.assertIn("ИТОГО ПО СМЕТЕ", smeta_page.text)

            # 6. WATER EXPRESS: volume tiers + order + dispatch status + CSV export
            w1 = client.post("/water/api/calculate", json={"bottles_19l": 1}).json()
            w5 = client.post("/water/api/calculate", json={"bottles_19l": 5}).json()
            self.assertEqual(w1["unit_19l"], 360)
            self.assertEqual(w5["unit_19l"], 290)

            wo = client.post(
                "/water/api/orders",
                data={
                    "bottles_19l": "4",
                    "address": "пр. Ленина, 45, офис 304",
                    "client_name": "Ольга",
                    "phone": "+79135552211",
                    "consent": "true",
                },
            )
            self.assertEqual(wo.status_code, 200)
            oid = wo.json()["order_id"]
            self.assertEqual(client.patch(f"/water/api/dispatch/orders/{oid}", json={"status": "courier"}).status_code, 200)
            csv_r = client.get("/water/api/dispatch/export.csv")
            self.assertEqual(csv_r.status_code, 200)
            self.assertTrue(csv_r.content.startswith(b"\xef\xbb\xbf"))
            self.assertIn("Ольга", csv_r.content.decode("utf-8-sig"))


if __name__ == "__main__":
    unittest.main()
