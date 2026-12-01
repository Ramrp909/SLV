"""Unit tests for stock adjustment validation rules (no database access)."""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import pytest

from apps.stock import operations
from apps.stock.adjustment_rules import build_adjustment_reason
from apps.stock.exceptions import StockError
from apps.stock.serializers import AdjustmentRequestSerializer

pytestmark = pytest.mark.unit

_BASE = {"product": 1, "direction": "IN", "quantity": "10", "reason_code": "FOUND"}


def _data(**overrides):
    data = dict(_BASE)
    data.update(overrides)
    return data


def _serializer(data):
    return AdjustmentRequestSerializer(data=data)


# --- reason codes per direction ---


def test_in_allows_found_correction_other():
    for code in ("FOUND", "CORRECTION"):
        s = _serializer(_data(direction="IN", reason_code=code))
        assert s.is_valid(), s.errors
    assert _serializer(_data(direction="IN", reason_code="OTHER", note="found a tin")).is_valid()


def test_out_allows_damage_leakage_opened_pack_correction_other():
    for code in ("DAMAGE", "LEAKAGE", "OPENED_PACK", "CORRECTION"):
        s = _serializer(_data(direction="OUT", reason_code=code))
        assert s.is_valid(), s.errors
    assert _serializer(
        _data(direction="OUT", reason_code="OTHER", note="damaged in transit")
    ).is_valid()


def test_in_rejects_out_only_codes():
    for code in ("DAMAGE", "LEAKAGE", "OPENED_PACK"):
        s = _serializer(_data(direction="IN", reason_code=code))
        assert not s.is_valid()
        assert "reason_code" in s.errors


def test_out_rejects_in_only_codes():
    s = _serializer(_data(direction="OUT", reason_code="FOUND"))
    assert not s.is_valid()
    assert "reason_code" in s.errors


def test_direction_must_be_in_or_out():
    s = _serializer(_data(direction="UP", reason_code="FOUND"))
    assert not s.is_valid()
    assert "direction" in s.errors


# --- note required for OTHER ---


def test_other_requires_note():
    s = _serializer(_data(direction="IN", reason_code="OTHER"))
    assert not s.is_valid()
    assert "note" in s.errors


def test_other_with_note_is_valid():
    assert _serializer(_data(direction="IN", reason_code="OTHER", note="found open tin")).is_valid()


def test_correction_without_note_is_valid():
    assert _serializer(_data(direction="IN", reason_code="CORRECTION")).is_valid()


# --- reason text builder ---


def test_reason_text_code_only():
    s = _serializer(_data(direction="IN", reason_code="FOUND"))
    assert s.is_valid()
    assert s.validated_data["reason"] == "FOUND"


def test_reason_text_code_colon_note():
    s = _serializer(_data(direction="IN", reason_code="FOUND", note="  leaky tin  "))
    assert s.is_valid()
    assert s.validated_data["reason"] == "FOUND: leaky tin"


def test_reason_text_over_300_rejected():
    s = _serializer(_data(direction="IN", reason_code="OTHER", note="x" * 300))
    assert not s.is_valid()
    assert "note" in s.errors


def test_reason_text_exactly_300_accepted():
    note = "x" * 288  # "CORRECTION: " is 12 characters
    s = _serializer(_data(direction="IN", reason_code="CORRECTION", note=note))
    assert s.is_valid(), s.errors
    assert s.validated_data["reason"] == "CORRECTION: " + note


# --- build_adjustment_reason (single pure source of the reason text) ---


def test_build_adjustment_reason_code_only():
    assert build_adjustment_reason("CODE") == "CODE"


def test_build_adjustment_reason_code_colon_note():
    assert build_adjustment_reason("CODE", "note") == "CODE: note"


def test_build_adjustment_reason_trims_note():
    assert build_adjustment_reason("FOUND", "  leaky tin  ") == "FOUND: leaky tin"


def test_build_adjustment_reason_blank_note_is_code_only():
    assert build_adjustment_reason("CORRECTION", "") == "CORRECTION"
    assert build_adjustment_reason("CORRECTION", "   ") == "CORRECTION"


def test_build_adjustment_reason_exactly_300_chars():
    note = "x" * 288  # "CORRECTION: " is 12 characters
    reason = build_adjustment_reason("CORRECTION", note)
    assert reason == "CORRECTION: " + note
    assert len(reason) == 300


def test_operations_call_site_delegates_to_build_adjustment_reason(monkeypatch):
    class _StubProduct:
        class DoesNotExist(Exception):  # noqa: N818 - mirrors Django's Product.DoesNotExist
            pass

        class objects:  # noqa: N801 - mirrors Django's Product.objects
            @classmethod
            def select_for_update(cls):
                return cls

            @classmethod
            def get(cls, pk):
                raise _StubProduct.DoesNotExist()

    calls = []

    def fake(code, note):
        calls.append((code, note))
        return f"{code}:{note}"

    monkeypatch.setattr(operations, "build_adjustment_reason", fake)
    monkeypatch.setattr(operations, "Product", _StubProduct)

    @contextmanager
    def noop_atomic():
        yield

    monkeypatch.setattr(operations.transaction, "atomic", noop_atomic)
    with pytest.raises(StockError):
        operations.record_adjustment(
            product_id=999999,
            direction="IN",
            quantity=Decimal("1"),
            reason_code="FOUND",
            note="found tin",
            unit_cost=None,
            movement_date=date(2026, 1, 1),
            request=None,
        )
    assert calls == [("FOUND", "found tin")]


def test_serializer_call_site_delegates_to_build_adjustment_reason(monkeypatch):
    import apps.stock.serializers as serializers_module

    calls = []

    def fake(code, note):
        calls.append((code, note))
        return f"{code}:{note}"

    monkeypatch.setattr(serializers_module, "build_adjustment_reason", fake)
    s = _serializer(_data(direction="IN", reason_code="FOUND", note="leaky tin"))
    assert s.is_valid(), s.errors
    assert calls == [("FOUND", "leaky tin")]
    assert s.validated_data["reason"] == "FOUND:leaky tin"
