"""A minimal shopping cart."""
from pricing import add_tax, apply_discount


class Cart:
    def __init__(self):
        self.items = {}  # sku -> (price, qty)

    def add(self, sku, price, qty=1):
        if sku in self.items:
            _, old_qty = self.items[sku]
            qty += old_qty
        self.items[sku] = (price, qty)

    def set_qty(self, sku, qty):
        price, _ = self.items[sku]
        self.items[sku] = (price, qty)

    def subtotal(self):
        return sum(price for price, qty in self.items.values())

    def total(self, discount_percent=0):
        taxed = add_tax(self.subtotal())
        return apply_discount(taxed, discount_percent)
