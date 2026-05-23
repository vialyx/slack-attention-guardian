"""Tests for database engine setup."""

from types import SimpleNamespace

from src.models import database as database_module


class TestBuildEngine:
    def test_sqlite_parent_directory_is_created(self, monkeypatch, tmp_path):
        db_file = tmp_path / "nested" / "guardian.db"
        settings = SimpleNamespace(database_url=f"sqlite:///{db_file}", app_env="test")
        monkeypatch.setattr(database_module, "get_settings", lambda: settings)

        engine = database_module._build_engine()

        try:
            assert db_file.parent.exists() is True
        finally:
            engine.dispose()