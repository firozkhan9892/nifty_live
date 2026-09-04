import pytest

from alpha.portfolio.exceptions import PositionSizingError
from alpha.portfolio.sizing import (
    atr_based_sizing,
    fixed_capital,
    fixed_quantity,
    lot_aware_quantity,
    percent_risk_sizing,
)


class TestFixedQuantity:
    def test_exact_lot(self):
        assert fixed_quantity(50, lot_size=50) == 50

    def test_rounds_to_lot(self):
        assert fixed_quantity(75, lot_size=50) == 100

    def test_minimum_one_lot(self):
        assert fixed_quantity(1, lot_size=50) == 50

    def test_zero_raises(self):
        with pytest.raises(PositionSizingError, match="positive"):
            fixed_quantity(0)

    def test_negative_raises(self):
        with pytest.raises(PositionSizingError, match="positive"):
            fixed_quantity(-5)


class TestFixedCapital:
    def test_basic(self):
        result = fixed_capital(capital=500000.0, price=5000.0, lot_size=50)
        assert result == 100  # int(500000/5000)=100, 100//50=2 lots, 2*50=100

    def test_with_max_quantity(self):
        result = fixed_capital(capital=100000.0, price=100.0, lot_size=10, max_quantity=50)
        assert result <= 50

    def test_zero_capital_raises(self):
        with pytest.raises(PositionSizingError, match="Capital"):
            fixed_capital(capital=0, price=100.0)

    def test_zero_price_raises(self):
        with pytest.raises(PositionSizingError, match="Price"):
            fixed_capital(capital=10000.0, price=0)


class TestPercentRiskSizing:
    def test_basic(self):
        result = percent_risk_sizing(
            capital=100000.0,
            price=100.0,
            stop_loss=95.0,
            risk_pct=1.0,
            lot_size=10,
        )
        risk_amount = 100000.0 * 0.01  # 1000
        risk_per_unit = 5.0
        raw_qty = int(1000.0 / 5.0)  # 200
        expected = (200 // 10) * 10  # 200
        assert result == expected

    def test_max_quantity(self):
        result = percent_risk_sizing(
            capital=100000.0,
            price=100.0,
            stop_loss=99.0,
            risk_pct=10.0,
            lot_size=1,
            max_quantity=50,
        )
        assert result == 50

    def test_zero_risk_per_unit_raises(self):
        with pytest.raises(PositionSizingError, match="zero"):
            percent_risk_sizing(
                capital=100000.0,
                price=100.0,
                stop_loss=100.0,  # same as price, risk per unit = 0
                risk_pct=1.0,
            )

    def test_invalid_risk_pct_raises(self):
        with pytest.raises(PositionSizingError, match="Risk percentage"):
            percent_risk_sizing(
                capital=100000.0,
                price=100.0,
                stop_loss=95.0,
                risk_pct=0.0,
            )

    def test_minimum_one_lot(self):
        result = percent_risk_sizing(
            capital=1000.0,
            price=100.0,
            stop_loss=99.0,
            risk_pct=1.0,
            lot_size=50,
        )
        assert result == 50  # one minimum lot


class TestAtrBasedSizing:
    def test_basic(self):
        result = atr_based_sizing(
            capital=100000.0,
            atr_value=5.0,
            risk_pct=1.0,
            atr_multiplier=2.0,
            lot_size=10,
        )
        risk_amount = 100000.0 * 0.01  # 1000
        risk_per_unit = 5.0 * 2.0  # 10
        raw_qty = int(1000.0 / 10.0)  # 100
        expected = (100 // 10) * 10  # 100
        assert result == expected

    def test_different_multiplier(self):
        result = atr_based_sizing(
            capital=100000.0,
            atr_value=10.0,
            risk_pct=2.0,
            atr_multiplier=3.0,
            lot_size=1,
        )
        risk_amount = 100000.0 * 0.02  # 2000
        risk_per_unit = 10.0 * 3.0  # 30
        expected = int(2000.0 / 30.0)  # 66
        assert result == expected

    def test_zero_atr_raises(self):
        with pytest.raises(PositionSizingError, match="ATR"):
            atr_based_sizing(capital=100000.0, atr_value=0, risk_pct=1.0)

    def test_minimum_one_lot(self):
        result = atr_based_sizing(
            capital=100.0,
            atr_value=100.0,
            risk_pct=1.0,
            lot_size=50,
        )
        assert result == 50


class TestLotAwareQuantity:
    def test_exact_lot(self):
        assert lot_aware_quantity(100, lot_size=50) == 100

    def test_rounds_up(self):
        assert lot_aware_quantity(51, lot_size=50) == 100

    def test_minimum_one_lot(self):
        assert lot_aware_quantity(1, lot_size=50) == 50

    def test_with_max_quantity(self):
        result = lot_aware_quantity(200, lot_size=50, max_quantity=100)
        assert result == 100

    def test_zero_raw_raises(self):
        with pytest.raises(PositionSizingError, match="positive"):
            lot_aware_quantity(0, lot_size=50)

    def test_zero_lot_raises(self):
        with pytest.raises(PositionSizingError, match="positive"):
            lot_aware_quantity(10, lot_size=0)
