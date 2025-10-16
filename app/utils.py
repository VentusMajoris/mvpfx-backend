from decimal import Decimal

def cents_to_decimal(cents: int, scale: int = 100) -> Decimal:
    return Decimal(cents) / Decimal(scale)

def decimal_to_cents(d: Decimal, scale: int = 100) -> int:
    return int((d * Decimal(scale)).to_integral_value())