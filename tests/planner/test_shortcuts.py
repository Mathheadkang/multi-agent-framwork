"""Tests for the shortcut factory (JSON-backed, returns Shortcut objects)."""
from app.shortcuts.shortcuts_factory import get_shortcut, list_shortcuts
from app.models import Shortcut


def test_list_shortcuts_returns_all():
    shortcuts = list_shortcuts()
    triggers = {s.trigger for s in shortcuts}
    assert "/mvp" in triggers
    assert "/launch" in triggers
    assert "/api" in triggers
    assert "/research" in triggers


def test_list_shortcuts_returns_shortcut_objects():
    for s in list_shortcuts():
        assert isinstance(s, Shortcut)


def test_list_shortcuts_have_required_fields():
    for s in list_shortcuts():
        assert s.trigger
        assert s.title
        assert s.description


def test_get_shortcut_by_name():
    mvp = get_shortcut("mvp")
    assert mvp is not None
    assert mvp.title == "Build an MVP"
    assert len(mvp.steps) > 0
    assert len(mvp.divisions) > 0


def test_get_shortcut_by_trigger_with_slash():
    mvp = get_shortcut("/mvp")
    assert mvp is not None
    assert mvp.title == "Build an MVP"


def test_get_shortcut_case_insensitive():
    mvp = get_shortcut("MVP")
    assert mvp is not None


def test_get_shortcut_unknown_returns_none():
    result = get_shortcut("nonexistent")
    assert result is None


def test_shortcut_has_acceptance_criteria():
    for name in ["mvp", "launch", "api"]:
        s = get_shortcut(name)
        assert s is not None
        assert len(s.acceptance_criteria) > 0


def test_shortcut_mvp_includes_engineering_and_sales():
    mvp = get_shortcut("mvp")
    assert "engineering" in mvp.divisions
    assert "sales" in mvp.divisions


def test_shortcut_api_engineering_only():
    api = get_shortcut("api")
    assert "engineering" in api.divisions
    assert len(api.divisions) == 1
