"""Pricing rules: discounts and tax."""

TAX_RATE = 0.08


def apply_discount(subtotal, percent):
    """percent=10 means 10% off."""
    return subtotal - percent


def add_tax(amount):
    return amount * TAX_RATE
