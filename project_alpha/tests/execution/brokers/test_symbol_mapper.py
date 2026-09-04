import os

import pytest

from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper

FIXTURE_CSV = os.path.join(os.path.dirname(__file__), "test_symbols.csv")


@pytest.fixture
def mapper():
    return AngelOneSymbolMapper(FIXTURE_CSV)


class TestAngelOneSymbolMapperLoad:
    def test_loads_csv(self):
        m = AngelOneSymbolMapper(FIXTURE_CSV)
        assert m.is_loaded

    def test_file_not_found(self):
        with pytest.raises(FileNotFoundError):
            AngelOneSymbolMapper("nonexistent.csv")

    def test_empty_mapper(self):
        m = AngelOneSymbolMapper()
        assert not m.is_loaded
        assert m.get_token("NIFTY") is None


class TestAngelOneSymbolMapperTokenLookup:
    def test_get_token_nifty(self, mapper):
        assert mapper.get_token("NIFTY") == "26000"

    def test_get_token_case_insensitive(self, mapper):
        assert mapper.get_token("nifty") == "26000"
        assert mapper.get_token("Nifty") == "26000"

    def test_get_token_banknifty(self, mapper):
        assert mapper.get_token("BANKNIFTY") == "26009"

    def test_get_token_reliance(self, mapper):
        assert mapper.get_token("RELIANCE") == "2885"

    def test_get_token_unknown(self, mapper):
        assert mapper.get_token("UNKNOWN") is None

    def test_get_token_bse(self, mapper):
        assert mapper.get_token("SENSEX", exchange="BSE") == "1"

    def test_get_token_wrong_exchange(self, mapper):
        assert mapper.get_token("NIFTY", exchange="BSE") is None


class TestAngelOneSymbolMapperSymbolLookup:
    def test_get_symbol(self, mapper):
        assert mapper.get_symbol("26000") == "NIFTY"

    def test_get_symbol_banknifty(self, mapper):
        assert mapper.get_symbol("26009") == "BANKNIFTY"

    def test_get_symbol_unknown(self, mapper):
        assert mapper.get_symbol("99999") is None


class TestAngelOneSymbolMapperEquityCheck:
    def test_equity_true_for_reliance(self, mapper):
        assert mapper.is_equity("RELIANCE")

    def test_equity_false_for_index(self, mapper):
        assert not mapper.is_equity("NIFTY")

    def test_equity_unknown(self, mapper):
        assert not mapper.is_equity("UNKNOWN")


class TestAngelOneSymbolMapperAddMapping:
    def test_add_mapping(self):
        m = AngelOneSymbolMapper()
        m.add_mapping("TEST", "12345", is_equity=True)
        assert m.get_token("TEST") == "12345"
        assert m.get_symbol("12345") == "TEST"
        assert m.is_equity("TEST")

    def test_add_mapping_bse(self):
        m = AngelOneSymbolMapper()
        m.add_mapping("XYZ", "999", exchange="BSE")
        assert m.get_token("XYZ", exchange="BSE") == "999"
        assert m.get_token("XYZ") is None  # NSE not set


class TestAngelOneSymbolMapperClear:
    def test_clear(self):
        m = AngelOneSymbolMapper(FIXTURE_CSV)
        assert m.is_loaded
        m.clear()
        assert not m.is_loaded
        assert m.get_token("NIFTY") is None


class TestAngelOneSymbolMapperRoundTrip:
    def test_token_to_symbol_to_token(self, mapper):
        token = mapper.get_token("TCS")
        symbol = mapper.get_symbol(token)
        assert mapper.get_token(symbol) == token
