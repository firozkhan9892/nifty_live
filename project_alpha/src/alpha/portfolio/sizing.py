from __future__ import annotations

import math

from alpha.portfolio.exceptions import PositionSizingError


def fixed_quantity(quantity: int, lot_size: int = 1) -> int:
    if quantity <= 0:
        raise PositionSizingError(f"Quantity must be positive, got {quantity}")
    lots = max(1, round(quantity / lot_size))
    return lots * lot_size


def fixed_capital(
    capital: float,
    price: float,
    lot_size: int = 1,
    max_quantity: int | None = None,
) -> int:
    if capital <= 0:
        raise PositionSizingError(f"Capital must be positive, got {capital}")
    if price <= 0:
        raise PositionSizingError(f"Price must be positive, got {price}")
    raw_quantity = int(capital / price)
    lots = raw_quantity // lot_size
    if lots == 0:
        if capital >= price * lot_size:
            lots = 1
        else:
            return 0
    quantity = lots * lot_size
    if max_quantity is not None:
        quantity = min(quantity, max_quantity)
    return quantity


def percent_risk_sizing(
    capital: float,
    price: float,
    stop_loss: float,
    risk_pct: float,
    lot_size: int = 1,
    max_quantity: int | None = None,
) -> int:
    if capital <= 0:
        raise PositionSizingError(f"Capital must be positive, got {capital}")
    if price <= 0:
        raise PositionSizingError(f"Price must be positive, got {price}")
    if stop_loss <= 0:
        raise PositionSizingError(f"Stop loss must be positive, got {stop_loss}")
    if risk_pct <= 0 or risk_pct > 100:
        raise PositionSizingError(f"Risk percentage must be in (0, 100], got {risk_pct}")
    risk_amount = capital * (risk_pct / 100.0)
    risk_per_unit = abs(price - stop_loss)
    if risk_per_unit == 0:
        raise PositionSizingError("Risk per unit is zero; cannot size position")
    raw_quantity = int(risk_amount / risk_per_unit)
    lots = max(1, raw_quantity // lot_size)
    quantity = lots * lot_size
    if max_quantity is not None:
        quantity = min(quantity, max_quantity)
    return quantity


def atr_based_sizing(
    capital: float,
    atr_value: float,
    risk_pct: float,
    atr_multiplier: float = 2.0,
    lot_size: int = 1,
    max_quantity: int | None = None,
) -> int:
    if capital <= 0:
        raise PositionSizingError(f"Capital must be positive, got {capital}")
    if atr_value <= 0:
        raise PositionSizingError(f"ATR must be positive, got {atr_value}")
    if risk_pct <= 0 or risk_pct > 100:
        raise PositionSizingError(f"Risk percentage must be in (0, 100], got {risk_pct}")
    if atr_multiplier <= 0:
        raise PositionSizingError(f"ATR multiplier must be positive, got {atr_multiplier}")
    risk_amount = capital * (risk_pct / 100.0)
    risk_per_unit = atr_value * atr_multiplier
    raw_quantity = int(risk_amount / risk_per_unit)
    lots = max(1, raw_quantity // lot_size)
    quantity = lots * lot_size
    if max_quantity is not None:
        quantity = min(quantity, max_quantity)
    return quantity


def lot_aware_quantity(
    raw_quantity: int,
    lot_size: int,
    max_quantity: int | None = None,
) -> int:
    if raw_quantity <= 0:
        raise PositionSizingError(f"Raw quantity must be positive, got {raw_quantity}")
    if lot_size <= 0:
        raise PositionSizingError(f"Lot size must be positive, got {lot_size}")
    lots = max(1, math.ceil(raw_quantity / lot_size))
    quantity = lots * lot_size
    if max_quantity is not None:
        quantity = min(quantity, max_quantity)
    return quantity
