import pytest

from cart import Cart
from pricing import add_tax, apply_discount


def test_discount_is_a_percentage():
    assert apply_discount(200, 10) == 180


def test_add_tax_returns_total_with_tax():
    assert add_tax(100) == pytest.approx(108)


def test_subtotal_uses_quantity():
    c = Cart()
    c.add("apple", 0.5, qty=4)
    c.add("pear", 1.25)
    c.add("apple", 0.5)
    assert c.subtotal() == pytest.approx(3.75)


def test_set_qty_zero_removes_item():
    c = Cart()
    c.add("apple", 1.0, qty=2)
    c.set_qty("apple", 0)
    assert "apple" not in c.items


def test_total_discount_before_tax_rounded():
    c = Cart()
    c.add("book", 19.99, qty=3)
    # 59.97 -> 15% off = 50.9745 -> +8% tax = 55.05246 -> 55.05
    assert c.total(discount_percent=15) == 55.05
