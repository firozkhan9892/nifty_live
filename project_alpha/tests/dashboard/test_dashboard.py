"""Basic import tests for the dashboard module.

Does not test Streamlit rendering — just verifies the module
loads and its public symbols are accessible.
"""

from __future__ import annotations

from alpha.dashboard import app as dashboard_app


class TestDashboardImports:
    def test_module_imports(self) -> None:
        """Verify the dashboard module imports without errors."""
        assert dashboard_app is not None

    def test_main_exists(self) -> None:
        """Verify the main() entry point is callable."""
        assert callable(dashboard_app.main)

    def test_helpers_exist(self) -> None:
        """Verify cached data helpers are present."""
        assert callable(dashboard_app.get_model_registry_list)
        assert callable(dashboard_app.get_latest_model_id)
        assert callable(dashboard_app.get_latest_predictions)
        assert callable(dashboard_app.get_news_headlines)
        assert callable(dashboard_app.get_safety_flags)
