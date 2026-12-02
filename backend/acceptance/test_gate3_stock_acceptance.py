"""Acceptance tests for Gate 3 (stock) - proven through the real HTTP API.

Every test creates its own data through the API and does not depend on another
test. g3_02 and g3_06 use StockService directly (allowed by the brief, with the
"replace with the purchases API in Phase 4" comment) because purchases have no
API yet. Reads AuditLog / StockMovement rows (allowed direct access) only for
audit and ledger assertions. g3_10 is a TransactionTestCase with 6 real threads
(each closes its database connection), distinct Idempotency-Keys.
"""

import threading
from datetime import date
from decimal import Decimal

import pytest
from django.db import connection, transaction
from django.db.utils import DatabaseError
from django.test import TransactionTestCase
from rest_framework.test import APIClient
from testsupport.acceptance_helpers import (
    adjust_via_api,
    audit_entries,
    create_company_via_api,
    create_product_via_api,
    movement_rows,
    new_idempotency_key,
    new_owner_client,
    opening_via_api,
)
from testsupport.factories import give_opening_stock, make_product

from apps.catalog.models import Product
from apps.core.models import AuditLog
from apps.stock.models import MovementType, StockMovement
from apps.stock.selectors import verify_product_ledger
from apps.stock.services import MovementRequest, StockService

pytestmark = pytest.mark.acceptance


def _auth():
    return new_owner_client()


# ---------------------------------------------------------------------------
# g3_01 Opening stock
# ---------------------------------------------------------------------------


def test_g3_01_opening_stock(db):
    client = _auth()
    company = create_company_via_api(client, "Open Co").json()["id"]
    product = create_product_via_api(
        client, company, "OPN-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()

    key = new_idempotency_key()
    r = opening_via_api(client, product["id"], "10", "300", key)
    assert r.status_code == 201, r.content
    body = r.json()
    assert set(body.keys()) == {"movement", "product"}
    m = body["movement"]
    assert m["movement_type"] == "OPENING"
    assert m["quantity"] == "10.000"
    assert m["qty_after"] == "10.000"
    assert m["unit_cost"] == "300.0000"
    assert m["avg_cost_after"] == "300.0000"
    assert isinstance(m["quantity"], str)
    p = body["product"]
    assert p["qty_on_hand"] == "10.000"
    assert p["avg_buying_price"] == "300.0000"
    assert isinstance(p["qty_on_hand"], str)

    # products API shows the quantity and average
    r2 = client.get(f"/api/v1/products/{product['id']}/")
    assert r2.json()["qty_on_hand"] == "10.000"
    assert r2.json()["avg_buying_price"] == "300.0000"

    # second opening refused 409 OPENING_NOT_ALLOWED
    r3 = opening_via_api(client, product["id"], "5", "300", new_idempotency_key())
    assert r3.status_code == 409
    assert r3.json()["code"] == "OPENING_NOT_ALLOWED"

    # replay with the same key returns the same body with Idempotent-Replayed
    r4 = opening_via_api(client, product["id"], "10", "300", key)
    assert r4.status_code == 201
    assert r4.get("Idempotent-Replayed") == "true"
    assert r4.json() == r.json()
    assert movement_rows(product["id"]).count() == 1
    assert audit_entries("stock.opening_recorded").count() == 1

    # same key with a different body -> IDEMPOTENCY_KEY_REUSED
    r5 = opening_via_api(client, product["id"], "20", "300", key)
    assert r5.status_code == 409
    assert r5.json()["code"] == "IDEMPOTENCY_KEY_REUSED"


# ---------------------------------------------------------------------------
# g3_02 Weighted-average worked example through StockService
# ---------------------------------------------------------------------------


def test_g3_02_weighted_average_worked_example(db):
    # TODO: replace with the purchases API in Phase 4
    client = _auth()
    company = create_company_via_api(client, "Cost Co").json()["id"]
    pa = create_product_via_api(
        client, company, "CST-A", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()["id"]
    pb = create_product_via_api(
        client, company, "CST-B", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()["id"]

    today = date(2026, 1, 1)
    with transaction.atomic():
        # Product A (recoverable GST): costs exclude GST
        m1 = StockService.apply_movement(
            MovementRequest(
                product_id=pa,
                movement_type=MovementType.OPENING,
                quantity=Decimal("10"),
                movement_date=today,
                unit_cost=Decimal("300"),
                reference_type="opening",
                reference_id=str(pa),
                reason="",
            )
        )
        m2 = StockService.apply_movement(
            MovementRequest(
                product_id=pa,
                movement_type=MovementType.PURCHASE,
                quantity=Decimal("10"),
                movement_date=today,
                unit_cost=Decimal("400"),
                reference_type="purchase",
                reference_id="",
                reason="",
            )
        )
        m3 = StockService.apply_movement(
            MovementRequest(
                product_id=pa,
                movement_type=MovementType.SALE,
                quantity=Decimal("15"),
                movement_date=today,
                unit_cost=None,
                reference_type="sale",
                reference_id="",
                reason="",
            )
        )
        m4 = StockService.apply_movement(
            MovementRequest(
                product_id=pa,
                movement_type=MovementType.PURCHASE,
                quantity=Decimal("10"),
                movement_date=today,
                unit_cost=Decimal("420"),
                reference_type="purchase",
                reference_id="",
                reason="",
            )
        )
        m5 = StockService.apply_movement(
            MovementRequest(
                product_id=pa,
                movement_type=MovementType.PURCHASE_RETURN,
                quantity=Decimal("4"),
                movement_date=today,
                unit_cost=Decimal("420"),
                reference_type="purchase_return",
                reference_id="",
                reason="",
            )
        )
        # Product B (non-recoverable GST): costs include GST
        m6 = StockService.apply_movement(
            MovementRequest(
                product_id=pb,
                movement_type=MovementType.OPENING,
                quantity=Decimal("10"),
                movement_date=today,
                unit_cost=Decimal("354"),
                reference_type="opening",
                reference_id=str(pb),
                reason="",
            )
        )
        m7 = StockService.apply_movement(
            MovementRequest(
                product_id=pb,
                movement_type=MovementType.PURCHASE,
                quantity=Decimal("10"),
                movement_date=today,
                unit_cost=Decimal("472"),
                reference_type="purchase",
                reference_id="",
                reason="",
            )
        )

    # Product A: opening 10 @ 300, purchase 10 @ 400 -> avg 350.0000, qty 20
    assert m1.qty_after == Decimal("10") and m1.avg_cost_after == Decimal("300.0000")
    assert m2.qty_after == Decimal("20") and m2.avg_cost_after == Decimal("350.0000")
    assert m2.unit_cost == Decimal("400")
    # sell 15 leaves avg 350, qty 5, movement cost 350
    assert m3.qty_after == Decimal("5") and m3.avg_cost_after == Decimal("350.0000")
    assert m3.unit_cost == Decimal("350")
    assert m3.quantity == Decimal("-15")
    # purchase 10 @ 420 -> avg 396.6667, qty 15
    assert m4.qty_after == Decimal("15") and m4.avg_cost_after == Decimal("396.6667")
    # purchase return of 4 @ 420 -> avg 388.1819, qty 11
    assert m5.qty_after == Decimal("11") and m5.avg_cost_after == Decimal("388.1819")
    pa_obj = Product.objects.get(pk=pa)
    assert pa_obj.qty_on_hand == Decimal("11") and pa_obj.avg_buying_price == Decimal("388.1819")
    # Product B: opening 10 @ 354, purchase 10 @ 472 -> avg 413.0000, qty 20
    assert m6.qty_after == Decimal("10") and m6.avg_cost_after == Decimal("354.0000")
    assert m7.qty_after == Decimal("20") and m7.avg_cost_after == Decimal("413.0000")
    pb_obj = Product.objects.get(pk=pb)
    assert pb_obj.qty_on_hand == Decimal("20") and pb_obj.avg_buying_price == Decimal("413.0000")


# ---------------------------------------------------------------------------
# g3_03 No negative stock
# ---------------------------------------------------------------------------


def test_g3_03_no_negative_stock(db):
    client = _auth()
    company = create_company_via_api(client, "Neg Co").json()["id"]
    product = create_product_via_api(
        client, company, "NEG-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    opening_via_api(client, product["id"], "5", "100", new_idempotency_key())

    movements_before = StockMovement.objects.count()
    audits_before = audit_entries("stock.adjustment_recorded").count()

    # OUT larger than stock refused 409 INSUFFICIENT_STOCK, nothing written
    r = adjust_via_api(client, product["id"], "OUT", "10", "DAMAGE", new_idempotency_key())
    assert r.status_code == 409
    assert r.json()["code"] == "INSUFFICIENT_STOCK"
    msg = r.json()["message"]
    assert "NEG-1" in msg
    assert "5" in msg
    assert "10" in msg
    assert "product_id" in r.json()["fields"]
    assert StockMovement.objects.count() == movements_before
    assert audit_entries("stock.adjustment_recorded").count() == audits_before

    # selling exactly the remaining quantity succeeds, leaves 0
    r2 = adjust_via_api(client, product["id"], "OUT", "5", "DAMAGE", new_idempotency_key())
    assert r2.status_code == 201
    p = Product.objects.get(pk=product["id"])
    assert p.qty_on_hand == Decimal("0.000")


# ---------------------------------------------------------------------------
# g3_04 Adjustments
# ---------------------------------------------------------------------------


def test_g3_04_adjustments(db):
    client = _auth()
    company = create_company_via_api(client, "Adj Co").json()["id"]
    p_out = create_product_via_api(
        client, company, "ADJOUT-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    opening_via_api(client, p_out["id"], "10", "100", new_idempotency_key())
    p_in = create_product_via_api(
        client, company, "ADJIN-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    opening_via_api(client, p_in["id"], "10", "100", new_idempotency_key())

    for code in ("DAMAGE", "LEAKAGE", "OPENED_PACK", "CORRECTION"):
        r = adjust_via_api(client, p_out["id"], "OUT", "1", code, new_idempotency_key())
        assert r.status_code == 201, (code, r.content)
        assert r.json()["movement"]["reason"] == code

    # OUT OTHER without note refused on note
    r = adjust_via_api(client, p_out["id"], "OUT", "1", "OTHER", new_idempotency_key())
    assert r.status_code == 400
    assert "note" in r.json()["fields"]

    # OUT OTHER with note
    r = adjust_via_api(
        client, p_out["id"], "OUT", "1", "OTHER", new_idempotency_key(), note="leaked can"
    )
    assert r.status_code == 201
    assert r.json()["movement"]["reason"] == "OTHER: leaked can"

    for code in ("FOUND", "CORRECTION"):
        r = adjust_via_api(client, p_in["id"], "IN", "1", code, new_idempotency_key())
        assert r.status_code == 201, (code, r.content)
        assert r.json()["movement"]["reason"] == code

    # IN OTHER without note refused on note
    r = adjust_via_api(client, p_in["id"], "IN", "1", "OTHER", new_idempotency_key())
    assert r.status_code == 400
    assert "note" in r.json()["fields"]

    # IN OTHER with note seeds the average on a no-average product
    p_noval = create_product_via_api(
        client, company, "NOVAL-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    r = adjust_via_api(
        client,
        p_noval["id"],
        "IN",
        "2",
        "OTHER",
        new_idempotency_key(),
        note="found box",
        unit_cost="75",
    )
    assert r.status_code == 201
    p = Product.objects.get(pk=p_noval["id"])
    assert p.avg_buying_price == Decimal("75.0000")
    r = adjust_via_api(client, p_out["id"], "OUT", "1", "FOUND", new_idempotency_key())
    assert r.status_code == 400
    assert "reason_code" in r.json()["fields"]
    r = adjust_via_api(client, p_in["id"], "IN", "1", "DAMAGE", new_idempotency_key())
    assert r.status_code == 400
    assert "reason_code" in r.json()["fields"]

    # OTHER without note refused on note
    r = adjust_via_api(client, p_out["id"], "OUT", "1", "OTHER", new_idempotency_key())
    assert r.status_code == 400
    assert "note" in r.json()["fields"]

    # unit_cost on OUT refused
    r = adjust_via_api(
        client, p_out["id"], "OUT", "1", "DAMAGE", new_idempotency_key(), unit_cost="50"
    )
    assert r.status_code == 400
    assert "unit_cost" in r.json()["fields"]

    # ADJ_IN with an existing average refuses unit_cost
    r = adjust_via_api(
        client, p_in["id"], "IN", "1", "FOUND", new_idempotency_key(), unit_cost="50"
    )
    assert r.status_code == 400
    assert "unit_cost" in r.json()["fields"]

    # ADJ_IN on a product with no average requires unit_cost and starts the average
    p_noavg = create_product_via_api(
        client, company, "NOAVG-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    r = adjust_via_api(client, p_noavg["id"], "IN", "2", "FOUND", new_idempotency_key())
    assert r.status_code == 400
    assert "unit_cost" in r.json()["fields"]
    r = adjust_via_api(
        client, p_noavg["id"], "IN", "2", "FOUND", new_idempotency_key(), unit_cost="75"
    )
    assert r.status_code == 201
    p = Product.objects.get(pk=p_noavg["id"])
    assert p.avg_buying_price == Decimal("75.0000")


# ---------------------------------------------------------------------------
# g3_05 Movements list
# ---------------------------------------------------------------------------


def test_g3_05_movements_list(db):
    client = _auth()
    company = create_company_via_api(client, "Mov Co").json()["id"]
    product = create_product_via_api(
        client, company, "MOV-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    ores = opening_via_api(client, product["id"], "10", "100", new_idempotency_key())
    movement_date = ores.json()["movement"]["movement_date"]
    adjust_via_api(client, product["id"], "OUT", "3", "DAMAGE", new_idempotency_key())

    r = client.get("/api/v1/stock/movements/", {"product": product["id"], "ordering": "id"})
    assert r.status_code == 200
    results = r.json()["results"]
    assert len(results) == 2
    assert results[0]["movement_type"] == "OPENING"
    assert results[0]["quantity"] == "10.000"
    assert results[0]["qty_after"] == "10.000"
    assert results[0]["avg_cost_after"] == "100.0000"
    assert results[1]["movement_type"] == "ADJ_OUT"
    assert results[1]["quantity"] == "-3.000"
    assert results[1]["qty_after"] == "7.000"
    assert results[1]["avg_cost_after"] == "100.0000"

    # filters
    r = client.get("/api/v1/stock/movements/", {"movement_type": "ADJ_OUT"})
    assert all(m["movement_type"] == "ADJ_OUT" for m in r.json()["results"])
    r = client.get("/api/v1/stock/movements/", {"direction": "out"})
    assert all(m["quantity"].startswith("-") for m in r.json()["results"])
    r = client.get("/api/v1/stock/movements/", {"product_code": "MOV-1"})
    assert len(r.json()["results"]) == 2
    r = client.get("/api/v1/stock/movements/", {"company": company})
    assert len(r.json()["results"]) == 2

    # date_from / date_to
    r = client.get(
        "/api/v1/stock/movements/", {"date_from": movement_date, "date_to": movement_date}
    )
    assert r.status_code == 200
    assert len(r.json()["results"]) == 2

    # ordering ascending and descending
    r = client.get("/api/v1/stock/movements/", {"ordering": "-id"})
    ids = [m["id"] for m in r.json()["results"]]
    assert ids == sorted(ids, reverse=True)

    # invalid ordering 400
    r = client.get("/api/v1/stock/movements/", {"ordering": "badfield"})
    assert r.status_code == 400

    # detail 200 and 404
    r = client.get(f"/api/v1/stock/movements/{results[0]['id']}/")
    assert r.status_code == 200
    r = client.get("/api/v1/stock/movements/999999/")
    assert r.status_code == 404

    # POST, PUT, PATCH, DELETE 405
    for method in ("post", "put", "patch", "delete"):
        resp = getattr(client, method)("/api/v1/stock/movements/1/", {}, format="json")
        assert resp.status_code == 405
        assert resp.json()["code"] == "METHOD_NOT_ALLOWED"


# ---------------------------------------------------------------------------
# g3_06 Ledger integrity
# ---------------------------------------------------------------------------


def test_g3_06_ledger_integrity(db):
    client = _auth()
    company = create_company_via_api(client, "Ledger Co").json()["id"]
    product = create_product_via_api(
        client, company, "LED-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()["id"]

    opening_via_api(client, product, "10", "100", new_idempotency_key())
    adjust_via_api(client, product, "OUT", "3", "DAMAGE", new_idempotency_key())
    adjust_via_api(client, product, "IN", "2", "FOUND", new_idempotency_key())

    with transaction.atomic():
        StockService.apply_movement(
            MovementRequest(
                product_id=product,
                movement_type=MovementType.PURCHASE,
                quantity=Decimal("5"),
                movement_date=date(2026, 1, 2),
                unit_cost=Decimal("120"),
                reference_type="purchase",
                reference_id="",
                reason="",
            )
        )
        StockService.apply_movement(
            MovementRequest(
                product_id=product,
                movement_type=MovementType.SALE,
                quantity=Decimal("4"),
                movement_date=date(2026, 1, 3),
                unit_cost=None,
                reference_type="sale",
                reference_id="",
                reason="",
            )
        )

    p = Product.objects.get(pk=product)
    last = StockMovement.objects.filter(product=product).order_by("id").last()
    assert p.qty_on_hand == last.qty_after
    assert p.avg_buying_price == last.avg_cost_after
    assert verify_product_ledger(product).ok

    # corrupted row: raw SQL update inside nested transaction reported as mismatch,
    # nothing written by the check (savepoint rolled back)
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE catalog_product SET qty_on_hand = 999999 WHERE id = %s", [product]
            )
        assert not verify_product_ledger(product).ok
        transaction.set_rollback(True)

    p.refresh_from_db()
    assert verify_product_ledger(product).ok


# ---------------------------------------------------------------------------
# g3_07 Append-only
# ---------------------------------------------------------------------------


def test_g3_07_append_only(db):
    from apps.core.models import AuditLog

    client = _auth()
    company = create_company_via_api(client, "App Co").json()["id"]
    product = create_product_via_api(
        client, company, "APP-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()["id"]
    opening_via_api(client, product, "10", "100", new_idempotency_key())
    movement_id = StockMovement.objects.filter(product=product).order_by("id").first().id
    audit_id = AuditLog.objects.order_by("id").first().id

    def expect_blocked(sql, params=()):
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(sql, params)
            raise AssertionError(f"expected trigger to block: {sql}")
        except DatabaseError:
            pass

    expect_blocked("UPDATE stock_stockmovement SET quantity = 999 WHERE id = %s", [movement_id])
    expect_blocked("DELETE FROM stock_stockmovement WHERE id = %s", [movement_id])
    expect_blocked("UPDATE core_auditlog SET summary = 'x' WHERE id = %s", [audit_id])
    expect_blocked("DELETE FROM core_auditlog WHERE id = %s", [audit_id])

    # API exposes no update/delete route for movements (405)
    for method in ("post", "put", "patch", "delete"):
        resp = getattr(client, method)(f"/api/v1/stock/movements/{movement_id}/", {}, format="json")
        assert resp.status_code == 405
        assert resp.json()["code"] == "METHOD_NOT_ALLOWED"


# ---------------------------------------------------------------------------
# g3_08 Stock fields protected
# ---------------------------------------------------------------------------


def test_g3_08_stock_fields_protected(db):
    client = _auth()
    company = create_company_via_api(client, "Prot Co").json()["id"]
    product = create_product_via_api(
        client, company, "PROT-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    pid = product["id"]

    r = create_product_via_api(
        client, company, "PROT-2", product_type="T", pack_size="1", pack_unit="PCS", qty_on_hand="5"
    )
    assert r.status_code == 400
    assert "qty_on_hand" in r.json()["fields"]

    r = client.put(
        f"/api/v1/products/{pid}/",
        {
            "product_code": "PROT-1",
            "company": company,
            "product_type": "T",
            "pack_size": "1",
            "pack_unit": "PCS",
            "avg_buying_price": "999",
        },
        format="json",
    )
    assert r.status_code == 400
    assert "avg_buying_price" in r.json()["fields"]

    r = client.patch(f"/api/v1/products/{pid}/", {"last_buying_price": "999"}, format="json")
    assert r.status_code == 400
    assert "last_buying_price" in r.json()["fields"]

    # an old product update through the service cannot overwrite stock written by another copy
    opening_via_api(client, pid, "10", "100", new_idempotency_key())
    adjust_via_api(client, pid, "OUT", "3", "DAMAGE", new_idempotency_key())
    before_qty = Product.objects.get(pk=pid).qty_on_hand
    r = client.patch(f"/api/v1/products/{pid}/", {"product_type": "T2"}, format="json")
    assert r.status_code == 200
    p = Product.objects.get(pk=pid)
    assert p.qty_on_hand == before_qty
    assert p.product_type == "T2"


# ---------------------------------------------------------------------------
# g3_09 Untracked and inactive
# ---------------------------------------------------------------------------


def test_g3_09_untracked_and_inactive(db):
    client = _auth()
    company = create_company_via_api(client, "Track Co").json()["id"]

    p_untracked = create_product_via_api(
        client,
        company,
        "UNTR-1",
        product_type="T",
        pack_size="1",
        pack_unit="PCS",
        track_stock=False,
    ).json()
    r = opening_via_api(client, p_untracked["id"], "10", "100", new_idempotency_key())
    assert r.status_code == 409
    assert r.json()["code"] == "STOCK_NOT_TRACKED"
    r = adjust_via_api(client, p_untracked["id"], "OUT", "1", "DAMAGE", new_idempotency_key())
    assert r.status_code == 409
    assert r.json()["code"] == "STOCK_NOT_TRACKED"

    p_inactive = create_product_via_api(
        client,
        company,
        "INACT-1",
        product_type="T",
        pack_size="1",
        pack_unit="PCS",
        is_active=False,
    ).json()
    opening_via_api(client, p_inactive["id"], "5", "100", new_idempotency_key())
    r = adjust_via_api(client, p_inactive["id"], "OUT", "1", "DAMAGE", new_idempotency_key())
    assert r.status_code == 201


# ---------------------------------------------------------------------------
# g3_10 Last-unit concurrency through the API
# ---------------------------------------------------------------------------


class TestLastUnitConcurrency(TransactionTestCase):
    """g3_10: stock 3, 6 threads each OUT 1 -> 3x201, 3x409, final qty 0."""

    def setUp(self):
        self.login_password = "ConcPass12345"
        from django.contrib.auth import get_user_model

        User = get_user_model()
        User.objects.create_user(username="conc_owner", password=self.login_password)
        self.product = make_product(product_code="CONC-2")
        give_opening_stock(self.product, Decimal("3"), Decimal("100"), date(2026, 1, 1))

    def test_g3_10_last_unit_concurrency_through_api(self):
        results = []
        errors = []

        def worker(key):
            try:
                client = APIClient()
                resp = client.post(
                    "/api/v1/auth/login/",
                    {"username": "conc_owner", "password": self.login_password},
                    format="json",
                )
                assert resp.status_code == 200, resp.content
                client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.json()['access']}")
                r = client.post(
                    "/api/v1/stock/adjustments/",
                    {
                        "product": self.product.id,
                        "direction": "OUT",
                        "quantity": "1",
                        "reason_code": "DAMAGE",
                    },
                    format="json",
                    **{"HTTP_IDEMPOTENCY-KEY": key},
                )
                results.append(r)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                connection.close()

        keys = [new_idempotency_key() for _ in range(6)]
        threads = [threading.Thread(target=worker, args=(k,)) for k in keys]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(len(errors), 0, f"Errors occurred: {errors}")
        self.assertEqual(len(results), 6)
        statuses = sorted(response.status_code for response in results)
        self.assertEqual(statuses, [201, 201, 201, 409, 409, 409])
        self.product.refresh_from_db()
        self.assertEqual(self.product.qty_on_hand, Decimal("0.000"))
        self.assertTrue(verify_product_ledger(self.product.id).ok)
        movements = StockMovement.objects.filter(product=self.product).order_by("id")
        self.assertEqual(self.product.qty_on_hand, movements.last().qty_after)


# ---------------------------------------------------------------------------
# g3_11 Audit trail for stock
# ---------------------------------------------------------------------------


def test_g3_11_audit_trail_for_stock(db):
    client = _auth()
    company = create_company_via_api(client, "AuditS Co").json()["id"]
    product = create_product_via_api(
        client, company, "AUDS-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    pid = product["id"]

    # exactly one stock.opening_recorded per call with before/after qty and avg
    before_open = audit_entries("stock.opening_recorded").count()
    r = opening_via_api(client, pid, "10", "300", new_idempotency_key())
    assert r.status_code == 201
    assert audit_entries("stock.opening_recorded").count() == before_open + 1
    entry = audit_entries("stock.opening_recorded").latest("id")
    assert entry.before_json["qty_on_hand"] == "0.000"
    assert entry.after_json["qty_on_hand"] == "10.000"
    assert entry.after_json["avg_buying_price"] == "300.0000"

    # exactly one stock.adjustment_recorded per call
    before_adj = audit_entries("stock.adjustment_recorded").count()
    r = adjust_via_api(client, pid, "OUT", "3", "DAMAGE", new_idempotency_key())
    assert r.status_code == 201
    assert audit_entries("stock.adjustment_recorded").count() == before_adj + 1
    entry = audit_entries("stock.adjustment_recorded").latest("id")
    assert entry.before_json["qty_on_hand"] == "10.000"
    assert entry.after_json["qty_on_hand"] == "7.000"
    assert entry.after_json["avg_buying_price"] == "300.0000"

    # none for rejected requests
    audits_before = audit_entries("stock.adjustment_recorded").count()
    adjust_via_api(client, pid, "OUT", "100", "DAMAGE", new_idempotency_key())  # 409
    assert audit_entries("stock.adjustment_recorded").count() == audits_before

    # no secrets
    import json as _json

    for entry in AuditLog.objects.all():
        text = _json.dumps(
            {"summary": entry.summary, "before": entry.before_json, "after": entry.after_json}
        ).lower()
        assert "password" not in text
        assert "token" not in text
        assert "access" not in text


# ---------------------------------------------------------------------------
# g3_12 Money format
# ---------------------------------------------------------------------------


def test_g3_12_money_format(db):
    client = _auth()
    company = create_company_via_api(client, "Mon Co").json()["id"]

    # money format on opening
    product = create_product_via_api(
        client, company, "MON-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    pid = product["id"]
    r = opening_via_api(client, pid, "10", "300", new_idempotency_key())
    assert r.status_code == 201
    m = r.json()["movement"]
    # all quantity and cost fields are strings
    for field in ("quantity", "unit_cost", "qty_after", "avg_cost_after"):
        assert isinstance(m[field], str), (field, m[field])
    p = r.json()["product"]
    assert isinstance(p["qty_on_hand"], str)
    assert isinstance(p["avg_buying_price"], str)

    # JSON numbers in a request rejected 400 on the field (validation runs before
    # any stock check, so product stock is irrelevant here)
    r = client.post(
        "/api/v1/stock/adjustments/",
        {"product": pid, "direction": "OUT", "quantity": 1, "reason_code": "DAMAGE"},
        format="json",
        **{"HTTP_IDEMPOTENCY-KEY": new_idempotency_key()},
    )
    assert r.status_code == 400
    assert "quantity" in r.json()["fields"]

    # future movement_date refused FUTURE_DATE_NOT_ALLOWED - fresh product
    product3 = create_product_via_api(
        client, company, "MON-3", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    r = opening_via_api(
        client, product3["id"], "5", "100", new_idempotency_key(), movement_date=date(2030, 1, 1)
    )
    assert r.status_code == 400
    assert r.json()["code"] == "FUTURE_DATE_NOT_ALLOWED"
    assert "movement_date" in r.json()["fields"]

    # past date accepted and does not reorder the ledger - fresh product
    product4 = create_product_via_api(
        client, company, "MON-4", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()
    r = opening_via_api(
        client, product4["id"], "5", "100", new_idempotency_key(), movement_date=date(2026, 1, 1)
    )
    assert r.status_code == 201
    assert verify_product_ledger(product4["id"]).ok
