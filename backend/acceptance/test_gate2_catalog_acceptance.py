"""Acceptance tests for Gate 2 (catalog) - proven through the real HTTP API.

Every test creates its own data through the API and does not depend on another
test. Reads AuditLog rows (allowed direct access) only for audit assertions.
"""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from testsupport.acceptance_helpers import (
    approve_gst_rate_via_api,
    audit_entries,
    create_company_via_api,
    create_product_via_api,
    deactivate_gst_rate_via_api,
    new_idempotency_key,
    new_owner_client,
    opening_via_api,
)

pytestmark = pytest.mark.acceptance


def _auth():
    return new_owner_client()


# ---------------------------------------------------------------------------
# g2_01 Protection and health
# ---------------------------------------------------------------------------


def test_g2_01_protection_and_health(db):
    anon = APIClient()
    r = anon.get("/api/v1/health/")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}

    protected = [
        "/api/v1/companies/",
        "/api/v1/products/",
        "/api/v1/catalog/companies/",
        "/api/v1/catalog/readiness/",
        "/api/v1/catalog/readiness/summary/",
        "/api/v1/stock/movements/",
    ]
    for url in protected:
        resp = anon.get(url)
        assert resp.status_code == 401, url
        body = resp.json()
        assert body["code"] == "AUTHENTICATION_FAILED"
        assert body["fields"] == {}
        assert set(body.keys()) == {"code", "message", "fields"}

    client = _auth()
    for url in protected:
        resp = client.get(url)
        assert resp.status_code == 200, (url, resp.content)

    User = get_user_model()
    User.objects.create_user(username="g2_login_owner", password="Pass12345")
    resp = APIClient().post(
        "/api/v1/auth/login/",
        {"username": "g2_login_owner", "password": "Pass12345"},
        format="json",
    )
    assert resp.status_code == 200
    assert "access" in resp.json()
    assert resp.json()["username"] == "g2_login_owner"

    resp = APIClient().post(
        "/api/v1/auth/login/",
        {"username": "g2_login_owner", "password": "wrong"},
        format="json",
    )
    assert resp.status_code == 401
    assert resp.json()["code"] == "AUTHENTICATION_FAILED"
    assert resp.json()["fields"] == {}


# ---------------------------------------------------------------------------
# g2_02 Companies
# ---------------------------------------------------------------------------


def test_g2_02_companies(db):
    client = _auth()
    r1 = create_company_via_api(client, "Berger")
    assert r1.status_code == 201, r1.content
    assert r1.json()["name"] == "Berger"
    berger_id = r1.json()["id"]

    r2 = create_company_via_api(client, "Local", is_local=True)
    assert r2.status_code == 201, r2.content
    assert r2.json()["is_local"] is True

    # duplicate "berger " refused (case-insensitive, trimmed)
    r3 = create_company_via_api(client, "berger ")
    assert r3.status_code == 400
    assert r3.json()["code"] == "DUPLICATE_COMPANY_NAME"
    assert "name" in r3.json()["fields"]

    # list shows both
    r4 = client.get("/api/v1/companies/")
    assert r4.status_code == 200
    names = {c["name"] for c in r4.json()["results"]}
    assert names == {"Berger", "Local"}

    # deactivate then activate
    r5 = client.post(f"/api/v1/companies/{berger_id}/deactivate/", {}, format="json")
    assert r5.status_code == 200
    assert r5.json()["is_active"] is False
    r6 = client.post(f"/api/v1/companies/{berger_id}/activate/", {}, format="json")
    assert r6.status_code == 200
    assert r6.json()["is_active"] is True

    # repeat deactivate returns current state
    r7 = client.post(f"/api/v1/companies/{berger_id}/deactivate/", {}, format="json")
    assert r7.status_code == 200
    assert r7.json()["is_active"] is False

    # DELETE 405
    r8 = client.delete(f"/api/v1/companies/{berger_id}/")
    assert r8.status_code == 405
    assert r8.json()["code"] == "METHOD_NOT_ALLOWED"

    # invalid GSTIN refused, empty accepted
    r9 = create_company_via_api(client, "GstCo", gstin="NOT-A-GSTIN")
    assert r9.status_code == 400
    r10 = create_company_via_api(client, "EmptyGst", gstin="")
    assert r10.status_code == 201, r10.content


# ---------------------------------------------------------------------------
# g2_03 Five-field products
# ---------------------------------------------------------------------------


def test_g2_03_five_field_products(db):
    client = _auth()
    company = create_company_via_api(client, "P Co").json()
    company_id = company["id"]

    r = create_product_via_api(
        client, company_id, " abc-1 ", product_type="Emulsion", pack_size="1", pack_unit="PCS"
    )
    assert r.status_code == 201, r.content
    data = r.json()
    assert data["product_code"] == "ABC-1"  # uppercase and trimmed
    assert data["billing_ready"] is False
    assert data["missing_for_billing"] == ["selling_price", "gst_rate", "hsn_code"]

    # duplicate code differing only by case
    r2 = create_product_via_api(
        client, company_id, "ABC-1", product_type="Emulsion", pack_size="1", pack_unit="PCS"
    )
    assert r2.status_code == 400
    assert r2.json()["code"] == "DUPLICATE_PRODUCT_CODE"
    assert "product_code" in r2.json()["fields"]

    # code with a space refused
    r3 = create_product_via_api(
        client, company_id, "A B", product_type="T", pack_size="1", pack_unit="PCS"
    )
    assert r3.status_code == 400
    assert "product_code" in r3.json()["fields"]

    # code with a dot refused
    r4 = create_product_via_api(
        client, company_id, "A.B", product_type="T", pack_size="1", pack_unit="PCS"
    )
    assert r4.status_code == 400
    assert "product_code" in r4.json()["fields"]

    # 41 characters refused
    r5 = create_product_via_api(
        client, company_id, "A" * 41, product_type="T", pack_size="1", pack_unit="PCS"
    )
    assert r5.status_code == 400
    assert "product_code" in r5.json()["fields"]


# ---------------------------------------------------------------------------
# g2_04 Search
# ---------------------------------------------------------------------------


def test_g2_04_search(db):
    client = _auth()
    c1 = create_company_via_api(client, "Wal-Mart Paints").json()["id"]
    c2 = create_company_via_api(client, "Alpha Co").json()["id"]
    specs = [
        ("ACR-1", "Acrylic Emulsion", c1),
        ("ACR-2", "Acrylic Primer", c1),
        ("PCT-1", "100% Acrylic", c1),
        ("AB-1", "A_B Texture", c1),
        ("WAL-1", "Wall Paint", c1),
        ("WAL-2", "Wall Primer", c1),
        ("ALP-1", "Alpha Wall Paint", c2),
        ("LOOK-1", "Lookup Product", c2),
    ]
    for code, label, cid in specs:
        create_product_via_api(
            client, cid, code, product_type=label, pack_size="1", pack_unit="PCS"
        )

    # partial code search
    r = client.get("/api/v1/products/", {"search": "PCT"})
    assert {p["product_code"] for p in r.json()["results"]} == {"PCT-1"}

    # two words need both
    r = client.get("/api/v1/products/", {"search": "acrylic emulsion"})
    assert {p["product_code"] for p in r.json()["results"]} == {"ACR-1"}

    # company-name word
    r = client.get("/api/v1/products/", {"search": "wal-mart"})
    assert {p["product_code"] for p in r.json()["results"]} == {
        "ACR-1",
        "ACR-2",
        "PCT-1",
        "AB-1",
        "WAL-1",
        "WAL-2",
    }

    # case-insensitive
    r = client.get("/api/v1/products/", {"search": "WAL-MART"})
    assert {p["product_code"] for p in r.json()["results"]} == {
        "ACR-1",
        "ACR-2",
        "PCT-1",
        "AB-1",
        "WAL-1",
        "WAL-2",
    }

    # "%" returns only products whose labels contain a percent sign
    r = client.get("/api/v1/products/", {"search": "%"})
    assert {p["product_code"] for p in r.json()["results"]} == {"PCT-1"}

    # "_" likewise
    r = client.get("/api/v1/products/", {"search": "_"})
    assert {p["product_code"] for p in r.json()["results"]} == {"AB-1"}

    # long text returns 200
    r = client.get("/api/v1/products/", {"search": "x" * 500})
    assert r.status_code == 200
    assert r.json()["count"] == 0

    # only spaces returns 200
    r = client.get("/api/v1/products/", {"search": "   "})
    assert r.status_code == 200

    # lookup?code= lowercase works
    r = client.get("/api/v1/products/lookup/", {"code": "acr-1"})
    assert r.status_code == 200
    assert r.json()["product_code"] == "ACR-1"

    # lookup?code= unknown gives 404
    r = client.get("/api/v1/products/lookup/", {"code": "NOPE-1"})
    assert r.status_code == 404
    assert r.json()["code"] == "NOT_FOUND"

    # lookup?q= returns at most 15 with the exact code first
    r = client.get("/api/v1/products/lookup/", {"q": "look-1"})
    assert r.status_code == 200
    data = r.json()
    assert len(data) <= 15
    assert data[0]["product_code"] == "LOOK-1"


# ---------------------------------------------------------------------------
# g2_05 GST rules
# ---------------------------------------------------------------------------


def test_g2_05_gst_rules(db):
    client = _auth()
    company = create_company_via_api(client, "GST Co").json()["id"]

    # gst_rate "7.50" refused GST_RATE_NOT_APPROVED on field gst_rate
    r = create_product_via_api(
        client, company, "GST-1", product_type="T", pack_size="1", pack_unit="PCS", gst_rate="7.50"
    )
    assert r.status_code == 400
    assert r.json()["code"] == "GST_RATE_NOT_APPROVED"
    assert "gst_rate" in r.json()["fields"]

    # seeded 0.00 accepted
    r2 = create_product_via_api(
        client, company, "GST-2", product_type="T", pack_size="1", pack_unit="PCS", gst_rate="0.00"
    )
    assert r2.status_code == 201, r2.content

    # approve a test-only rate through the API, product with it accepted
    rate = approve_gst_rate_via_api(client, "12.00", label="Test 12")
    assert rate.status_code == 201, rate.content
    rate_id = rate.json()["id"]
    r3 = create_product_via_api(
        client, company, "GST-3", product_type="T", pack_size="1", pack_unit="PCS", gst_rate="12.00"
    )
    assert r3.status_code == 201, r3.content
    gst3_id = r3.json()["id"]

    # deactivate it through the API
    r4 = deactivate_gst_rate_via_api(client, rate_id)
    assert r4.status_code == 200
    assert r4.json()["is_active"] is False

    # NEW product with it refused
    r5 = create_product_via_api(
        client, company, "GST-4", product_type="T", pack_size="1", pack_unit="PCS", gst_rate="12.00"
    )
    assert r5.status_code == 400
    assert r5.json()["code"] == "GST_RATE_NOT_APPROVED"

    # renaming EXISTING product carrying it succeeds
    r6 = client.put(
        f"/api/v1/products/{gst3_id}/",
        {
            "product_code": "GST-3-RENAMED",
            "company": company,
            "product_type": "T",
            "pack_size": "1",
            "pack_unit": "PCS",
        },
        format="json",
    )
    assert r6.status_code == 200, r6.content

    # product no longer billing ready; readiness shows gst_rate_inactive
    r7 = client.get("/api/v1/catalog/readiness/", {"missing": "gst_rate_inactive"})
    assert r7.status_code == 200
    codes = {p["product_code"] for p in r7.json()["results"]}
    assert "GST-3-RENAMED" in codes


# ---------------------------------------------------------------------------
# g2_06 Pack-change rule with REAL stock
# ---------------------------------------------------------------------------


def test_g2_06_pack_change_with_real_stock(db):
    client = _auth()
    company = create_company_via_api(client, "Pack Co").json()["id"]
    r = create_product_via_api(
        client, company, "PACK-1", product_type="T", pack_size="1", pack_unit="LTR"
    )
    assert r.status_code == 201, r.content
    product_id = r.json()["id"]

    # change pack_size and pack_unit succeeds before any stock
    r2 = client.patch(
        f"/api/v1/products/{product_id}/", {"pack_size": "5", "pack_unit": "KG"}, format="json"
    )
    assert r2.status_code == 200, r2.content
    assert r2.json()["pack_size"] == "5.000"
    assert r2.json()["pack_unit"] == "KG"

    # record opening stock through the stock API
    ores = opening_via_api(client, product_id, "10", "100", new_idempotency_key())
    assert ores.status_code == 201, ores.content

    # same change refused PACK_CHANGE_NOT_ALLOWED via PATCH
    r3 = client.patch(f"/api/v1/products/{product_id}/", {"pack_size": "7"}, format="json")
    assert r3.status_code == 400
    assert r3.json()["code"] == "PACK_CHANGE_NOT_ALLOWED"
    assert "pack_size" in r3.json()["fields"]

    # same change refused via PUT
    r4 = client.put(
        f"/api/v1/products/{product_id}/",
        {
            "product_code": "PACK-1",
            "company": company,
            "product_type": "T",
            "pack_size": "7",
            "pack_unit": "KG",
        },
        format="json",
    )
    assert r4.status_code == 400
    assert r4.json()["code"] == "PACK_CHANGE_NOT_ALLOWED"
    assert "pack_size" in r4.json()["fields"]

    # stock fields rejected on create
    r5 = create_product_via_api(
        client, company, "PACK-2", product_type="T", pack_size="1", pack_unit="PCS", qty_on_hand="5"
    )
    assert r5.status_code == 400
    assert "qty_on_hand" in r5.json()["fields"]

    # stock fields rejected on PUT
    r6 = client.put(
        f"/api/v1/products/{product_id}/",
        {
            "product_code": "PACK-1",
            "company": company,
            "product_type": "T",
            "pack_size": "5",
            "pack_unit": "KG",
            "qty_on_hand": "999",
        },
        format="json",
    )
    assert r6.status_code == 400
    assert "qty_on_hand" in r6.json()["fields"]

    # stock fields rejected on PATCH
    r7 = client.patch(f"/api/v1/products/{product_id}/", {"avg_buying_price": "999"}, format="json")
    assert r7.status_code == 400
    assert "avg_buying_price" in r7.json()["fields"]

    # stored values unchanged
    r8 = client.get(f"/api/v1/products/{product_id}/")
    assert r8.json()["qty_on_hand"] == "10.000"
    assert r8.json()["pack_size"] == "5.000"
    assert r8.json()["pack_unit"] == "KG"


# ---------------------------------------------------------------------------
# g2_07 Readiness
# ---------------------------------------------------------------------------


def test_g2_07_readiness(db):
    client = _auth()
    company = create_company_via_api(client, "Ready Co").json()["id"]

    create_product_via_api(
        client,
        company,
        "RDY-1",
        product_type="T",
        pack_size="1",
        pack_unit="PCS",
        selling_price="100",
        gst_rate="0.00",
        hsn_code="3208",
    )
    create_product_via_api(
        client,
        company,
        "NOP-1",
        product_type="T",
        pack_size="1",
        pack_unit="PCS",
        gst_rate="0.00",
        hsn_code="3208",
    )
    create_product_via_api(
        client,
        company,
        "NOR-1",
        product_type="T",
        pack_size="1",
        pack_unit="PCS",
        selling_price="100",
        hsn_code="3208",
    )
    rate = approve_gst_rate_via_api(client, "12.00", label="Test 12").json()
    create_product_via_api(
        client,
        company,
        "NDR-1",
        product_type="T",
        pack_size="1",
        pack_unit="PCS",
        selling_price="100",
        gst_rate="12.00",
        hsn_code="3208",
    )
    deactivate_gst_rate_via_api(client, rate["id"])
    create_product_via_api(
        client,
        company,
        "NHS-1",
        product_type="T",
        pack_size="1",
        pack_unit="PCS",
        selling_price="100",
        gst_rate="0.00",
    )
    create_product_via_api(
        client,
        company,
        "ALL-1",
        product_type="T",
        pack_size="1",
        pack_unit="PCS",
    )
    create_product_via_api(
        client,
        company,
        "INA-1",
        product_type="T",
        pack_size="1",
        pack_unit="PCS",
        is_active=False,
    )

    # readiness list shows exactly the five not-ready active products
    r = client.get("/api/v1/catalog/readiness/")
    assert r.status_code == 200
    codes = {p["product_code"] for p in r.json()["results"]}
    assert codes == {"NOP-1", "NOR-1", "NDR-1", "NHS-1", "ALL-1"}

    missing = {p["product_code"]: p["missing_for_billing"] for p in r.json()["results"]}
    assert missing["NOP-1"] == ["selling_price"]
    assert missing["NOR-1"] == ["gst_rate"]
    assert missing["NDR-1"] == ["gst_rate_inactive"]
    assert missing["NHS-1"] == ["hsn_code"]
    assert set(missing["ALL-1"]) == {"selling_price", "gst_rate", "hsn_code"}

    # inactive only with include_inactive=true
    r = client.get("/api/v1/catalog/readiness/", {"include_inactive": "true"})
    assert "INA-1" in {p["product_code"] for p in r.json()["results"]}

    # summary counts match
    s = client.get("/api/v1/catalog/readiness/summary/").json()
    assert s["active_products"] == 6
    assert s["billing_ready"] == 1
    assert s["not_billing_ready"] == 5
    assert s["billing_ready"] + s["not_billing_ready"] == s["active_products"]
    assert sum(s["missing"].values()) > s["not_billing_ready"]  # overlap

    # catalog companies counts per company
    c = client.get("/api/v1/catalog/companies/").json()
    comp = {x["name"]: x for x in c["results"]}
    assert comp["Ready Co"]["product_count"] == 6
    assert comp["Ready Co"]["inactive_product_count"] == 1
    assert comp["Ready Co"]["billing_ready_count"] == 1
    assert comp["Ready Co"]["not_billing_ready_count"] == 5

    # products list filter billing_ready=true/false agrees
    r = client.get("/api/v1/products/", {"billing_ready": "true"})
    assert {p["product_code"] for p in r.json()["results"]} == {"RDY-1"}
    r = client.get("/api/v1/products/", {"billing_ready": "false"})
    assert {p["product_code"] for p in r.json()["results"]} == {
        "NOP-1",
        "NOR-1",
        "NDR-1",
        "NHS-1",
        "ALL-1",
        "INA-1",
    }


# ---------------------------------------------------------------------------
# g2_08 Audit trail
# ---------------------------------------------------------------------------


def test_g2_08_audit_trail(db):
    import json as _json

    client = _auth()
    company = create_company_via_api(client, "Audit Co").json()
    company_id = company["id"]
    product = create_product_via_api(
        client, company_id, "AUD-1", product_type="T", pack_size="1", pack_unit="PCS"
    ).json()

    assert audit_entries("company.created").filter(entity_id=str(company_id)).count() == 1
    assert audit_entries("product.created").filter(entity_id=str(product["id"])).count() == 1

    # one product.updated for a real update with before and after
    before_count = audit_entries("product.updated").count()
    r = client.patch(f"/api/v1/products/{product['id']}/", {"product_type": "T2"}, format="json")
    assert r.status_code == 200
    assert audit_entries("product.updated").count() == before_count + 1
    upd = audit_entries("product.updated").latest("id")
    assert upd.before_json.get("product_type") == "T"
    assert upd.after_json.get("product_type") == "T2"

    # company.deactivated and company.activated
    client.post(f"/api/v1/companies/{company_id}/deactivate/", {}, format="json")
    assert audit_entries("company.deactivated").filter(entity_id=str(company_id)).count() == 1
    client.post(f"/api/v1/companies/{company_id}/activate/", {}, format="json")
    assert audit_entries("company.activated").filter(entity_id=str(company_id)).count() == 1

    # none for a no-change update
    before_count = audit_entries("product.updated").count()
    client.patch(f"/api/v1/products/{product['id']}/", {"product_type": "T2"}, format="json")
    assert audit_entries("product.updated").count() == before_count

    # none for a repeat deactivate (deactivate twice in a row, no activate between)
    client.post(f"/api/v1/companies/{company_id}/deactivate/", {}, format="json")
    dc = audit_entries("company.deactivated").filter(entity_id=str(company_id)).count()
    client.post(f"/api/v1/companies/{company_id}/deactivate/", {}, format="json")
    assert audit_entries("company.deactivated").filter(entity_id=str(company_id)).count() == dc

    # no password, token or access value in any audit entry (search JSON text)
    from apps.core.models import AuditLog

    for entry in AuditLog.objects.all():
        text = _json.dumps(
            {"summary": entry.summary, "before": entry.before_json, "after": entry.after_json}
        ).lower()
        assert "password" not in text
        assert "token" not in text
        assert "access" not in text

    # actor username recorded
    assert audit_entries("company.created").first().actor_username

    # audit-log API read-only (POST, PUT, PATCH, DELETE 405)
    for method in ("post", "put", "patch", "delete"):
        resp = getattr(client, method)("/api/v1/audit-log/", {}, format="json")
        assert resp.status_code == 405
        assert resp.json()["code"] == "METHOD_NOT_ALLOWED"


# ---------------------------------------------------------------------------
# g2_09 Decimals and extras
# ---------------------------------------------------------------------------


def test_g2_09_decimals_and_extras(db):
    client = _auth()
    company = create_company_via_api(client, "Dec Co").json()["id"]

    # no GST rate other than the seeded 0.00 at the start of each test
    rates = client.get("/api/v1/settings/gst-rates/").json()["results"]
    assert [rate["rate"] for rate in rates] == ["0.00"]

    r = create_product_via_api(
        client,
        company,
        "DEC-1",
        product_type="T",
        pack_size="1.250",
        pack_unit="LTR",
        selling_price="99.99",
        gst_rate="0.00",
        hsn_code="3208",
    )
    assert r.status_code == 201, r.content
    data = r.json()
    # Decimal values are strings
    assert isinstance(data["pack_size"], str)
    assert isinstance(data["selling_price"], str)
    assert isinstance(data["gst_rate"], str)
    assert data["pack_size"] == "1.250"
    assert data["selling_price"] == "99.99"

    # catalog responses: counts are ints
    c = client.get("/api/v1/catalog/companies/").json()
    for item in c["results"]:
        assert isinstance(item["product_count"], int)
