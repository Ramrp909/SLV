"""API tests for GET /api/v1/stock/movements/ and GET /api/v1/stock/movements/{id}/."""

from datetime import date
from decimal import Decimal

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework import status
from rest_framework.test import APIClient
from testsupport.factories import ensure_seed_data, give_opening_stock, make_company, make_product

from apps.stock.models import MovementType, StockMovement

pytestmark = pytest.mark.api

LIST_URL = "/api/v1/stock/movements/"


def _detail_url(pk):
    return f"/api/v1/stock/movements/{pk}/"


def _post_opening(client, product, key):
    return client.post(
        "/api/v1/stock/opening/",
        {"product": product.id, "quantity": "10", "unit_cost": "100"},
        format="json",
        **{"HTTP_IDEMPOTENCY-KEY": key},
    )


def _post_adjustment(
    client, product, key, quantity="3", reason_code="DAMAGE", direction="OUT", note=None
):
    body = {
        "product": product.id,
        "direction": direction,
        "quantity": quantity,
        "reason_code": reason_code,
    }
    if note is not None:
        body["note"] = note
    return client.post(
        "/api/v1/stock/adjustments/",
        body,
        format="json",
        **{"HTTP_IDEMPOTENCY-KEY": key},
    )


def test_401_without_authentication():
    client = APIClient()
    assert client.get(LIST_URL).status_code == status.HTTP_401_UNAUTHORIZED
    assert client.get(_detail_url(1)).status_code == status.HTTP_401_UNAUTHORIZED


def test_405_for_other_methods(api_client):
    for method in ("post", "put", "patch", "delete"):
        assert (
            getattr(api_client, method)(LIST_URL).status_code == status.HTTP_405_METHOD_NOT_ALLOWED
        )
        assert (
            getattr(api_client, method)(_detail_url(1)).status_code
            == status.HTTP_405_METHOD_NOT_ALLOWED
        )


def test_detail_200_and_404(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-1")
    give_opening_stock(product, Decimal("4"), Decimal("100"), date(2026, 1, 1))
    movement = StockMovement.objects.filter(product=product).latest("id")
    response = api_client.get(_detail_url(movement.id))
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["id"] == movement.id
    assert data["product_code"] == product.product_code
    assert data["quantity"] == "4.000"
    assert data["qty_after"] == "4.000"
    assert data["avg_cost_after"] == "100.0000"
    assert isinstance(data["quantity"], str)
    assert isinstance(data["qty_after"], str)
    assert isinstance(data["unit_cost"], str)

    response = api_client.get(_detail_url(999999))
    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert response.json()["code"] == "NOT_FOUND"


def test_default_ordering_newest_first(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-2")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 1, 1))
    _post_adjustment(
        api_client,
        product,
        "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        quantity="1",
        reason_code="DAMAGE",
    )
    response = api_client.get(LIST_URL)
    assert response.status_code == status.HTTP_200_OK
    ids = [item["id"] for item in response.json()["results"]]
    assert ids == sorted(ids, reverse=True)


@pytest.mark.parametrize(
    "ordering",
    [
        "id",
        "-id",
        "movement_date",
        "-movement_date",
        "created_at",
        "-created_at",
        "quantity",
        "-quantity",
    ],
)
def test_allowed_ordering(api_client, ordering):
    ensure_seed_data()
    product = make_product(product_code="MOV-3")
    give_opening_stock(product, Decimal("5"), Decimal("100"), date(2026, 1, 1))
    response = api_client.get(LIST_URL, {"ordering": ordering})
    assert response.status_code == status.HTTP_200_OK, response.content


def test_invalid_ordering_400(api_client):
    ensure_seed_data()
    response = api_client.get(LIST_URL, {"ordering": "product_code"})
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert "ordering" in response.json()["fields"]


def test_pagination_and_page_size_cap(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-4")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    for i in range(5):
        _post_adjustment(
            api_client,
            product,
            f"11111111-1111-1111-1111-11111111111{i}",
            quantity="1",
            reason_code="DAMAGE",
        )
    response = api_client.get(LIST_URL, {"page_size": 2, "page": 1})
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert len(data["results"]) == 2
    assert "next" in data

    response = api_client.get(LIST_URL, {"page_size": 200})
    assert response.status_code == status.HTTP_200_OK
    assert len(response.json()["results"]) <= 100


def test_filter_product(api_client):
    ensure_seed_data()
    p1 = make_product(product_code="MOV-5")
    p2 = make_product(product_code="MOV-6")
    give_opening_stock(p1, Decimal("2"), Decimal("100"), date(2026, 1, 1))
    give_opening_stock(p2, Decimal("3"), Decimal("100"), date(2026, 1, 1))
    response = api_client.get(LIST_URL, {"product": p1.id})
    assert response.status_code == status.HTTP_200_OK
    assert all(item["product"] == p1.id for item in response.json()["results"])


def test_filter_product_code_case_insensitive(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-7")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 1, 1))
    response = api_client.get(LIST_URL, {"product_code": "mov-7"})
    assert response.status_code == status.HTTP_200_OK
    assert len(response.json()["results"]) == 1


def test_filter_company(api_client):
    ensure_seed_data()
    c1 = make_company(name="Co A")
    c2 = make_company(name="Co B")
    p1 = make_product(product_code="MOV-8", company=c1)
    p2 = make_product(product_code="MOV-9", company=c2)
    give_opening_stock(p1, Decimal("2"), Decimal("100"), date(2026, 1, 1))
    give_opening_stock(p2, Decimal("3"), Decimal("100"), date(2026, 1, 1))
    response = api_client.get(LIST_URL, {"company": c1.id})
    assert response.status_code == status.HTTP_200_OK
    assert all(item["product_code"] == "MOV-8" for item in response.json()["results"])


def test_filter_movement_type(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-10")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 1, 1))
    response = api_client.get(LIST_URL, {"movement_type": "OPENING"})
    assert response.status_code == status.HTTP_200_OK
    assert all(item["movement_type"] == "OPENING" for item in response.json()["results"])


def test_filter_direction_in_and_out(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-11")
    give_opening_stock(product, Decimal("10"), Decimal("100"), date(2026, 1, 1))
    _post_adjustment(
        api_client,
        product,
        "22222222-2222-2222-2222-222222222222",
        quantity="3",
        reason_code="DAMAGE",
    )
    response = api_client.get(LIST_URL, {"direction": "out"})
    assert response.status_code == status.HTTP_200_OK
    assert all(item["quantity"].startswith("-") for item in response.json()["results"])
    response = api_client.get(LIST_URL, {"direction": "in"})
    assert response.status_code == status.HTTP_200_OK
    assert all(not item["quantity"].startswith("-") for item in response.json()["results"])


def test_filter_reference_type_and_id(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-12")
    _post_opening(api_client, product, "11111111-1111-1111-1111-111111111111")
    movement = StockMovement.objects.filter(product=product).latest("id")
    assert movement.reference_type == "opening"
    assert movement.reference_id == str(product.id)
    response = api_client.get(
        LIST_URL, {"reference_type": "opening", "reference_id": str(product.id)}
    )
    assert response.status_code == status.HTTP_200_OK
    assert len(response.json()["results"]) == 1


def test_filter_date_range_inclusive_and_reversed(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-13")
    give_opening_stock(product, Decimal("2"), Decimal("100"), date(2026, 1, 5))
    response = api_client.get(LIST_URL, {"date_from": "2026-01-05", "date_to": "2026-01-05"})
    assert response.status_code == status.HTTP_200_OK
    assert len(response.json()["results"]) == 1
    response = api_client.get(LIST_URL, {"date_from": "2026-01-10", "date_to": "2026-01-05"})
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_invalid_filter_values_400(api_client):
    ensure_seed_data()
    cases = [
        ("product", "not-an-int"),
        ("company", "not-an-int"),
        ("movement_type", "NOT_A_TYPE"),
        ("direction", "sideways"),
        ("date_from", "not-a-date"),
    ]
    for field, value in cases:
        response = api_client.get(LIST_URL, {field: value})
        assert response.status_code == status.HTTP_400_BAD_REQUEST, (field, value, response.content)
        assert response.json()["code"] == "VALIDATION_ERROR"
        assert field in response.json()["fields"], (field, value)


def test_movements_from_opening_and_adjustment(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-14")
    _post_opening(api_client, product, "33333333-3333-3333-3333-333333333333")
    _post_adjustment(
        api_client,
        product,
        "44444444-4444-4444-4444-444444444444",
        quantity="4",
        reason_code="DAMAGE",
    )

    response = api_client.get(LIST_URL)
    assert response.status_code == status.HTTP_200_OK
    items = response.json()["results"]
    opening = [i for i in items if i["movement_type"] == "OPENING"][0]
    adjustment = [i for i in items if i["movement_type"] == "ADJ_OUT"][0]
    assert opening["quantity"] == "10.000"
    assert opening["qty_after"] == "10.000"
    assert opening["avg_cost_after"] == "100.0000"
    assert adjustment["quantity"] == "-4.000"
    assert adjustment["qty_after"] == "6.000"
    assert adjustment["avg_cost_after"] == "100.0000"
    assert adjustment["unit_cost"] == "100.0000"


def test_decimals_as_strings_and_null_unit_cost(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-15")
    give_opening_stock(product, Decimal("3"), Decimal("100"), date(2026, 1, 1))
    movement = StockMovement.objects.filter(product=product).latest("id")
    response = api_client.get(_detail_url(movement.id))
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["quantity"] == "3.000"
    assert data["unit_cost"] == "100.0000"
    assert data["avg_cost_after"] == "100.0000"
    assert isinstance(data["quantity"], str)
    assert isinstance(data["unit_cost"], str)

    # A movement with no unit cost renders null (not a string).
    movement_null = StockMovement.objects.create(
        product=product,
        movement_type=MovementType.ADJ_OUT,
        quantity=Decimal("-1"),
        unit_cost=None,
        qty_after=Decimal("2.000"),
        avg_cost_after=Decimal("100.0000"),
        movement_date=date(2026, 1, 2),
    )
    response = api_client.get(_detail_url(movement_null.id))
    assert response.status_code == status.HTTP_200_OK
    assert response.json()["unit_cost"] is None


def test_constant_queries_for_one_and_fifty_rows(api_client):
    ensure_seed_data()
    product = make_product(product_code="MOV-16")
    give_opening_stock(product, Decimal("100"), Decimal("100"), date(2026, 1, 1))
    for i in range(49):
        _post_adjustment(
            api_client,
            product,
            f"55555555-5555-5555-5555-55555555{i:02d}",
            quantity="1",
            reason_code="DAMAGE",
        )

    with CaptureQueriesContext(connection) as ctx:
        api_client.get(LIST_URL, {"page_size": 1})
    q_one = len(ctx.captured_queries)

    with CaptureQueriesContext(connection) as ctx:
        api_client.get(LIST_URL, {"page_size": 50})
    q_fifty = len(ctx.captured_queries)

    assert (
        q_one == q_fifty
    ), f"query counts differ: page_size=1 -> {q_one}, page_size=50 -> {q_fifty}"
