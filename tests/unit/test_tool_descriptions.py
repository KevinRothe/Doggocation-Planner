"""Verify every tool exposes descriptive naming and docstrings covering args and returns."""

from __future__ import annotations

import inspect

from doggocation_planner import tools


def test_all_exported_tools_have_complete_docstrings() -> None:
    exported = [getattr(tools, name) for name in tools.__all__]
    assert len(exported) == 15

    generic_names = {"search", "process", "run_query", "helper", "tool", "execute"}
    for fn in exported:
        assert fn.__name__ not in generic_names
        assert "_" in fn.__name__, f"Expected verb_object name for {fn.__name__}"
        doc = inspect.getdoc(fn) or ""
        assert len(doc) > 40, f"Docstring too short for {fn.__name__}"
        assert "Args:" in doc, f"Missing Args section in docstring for {fn.__name__}"
        assert "Returns:" in doc, f"Missing Returns section in docstring for {fn.__name__}"

        sig = inspect.signature(fn)
        for param_name in sig.parameters:
            if param_name == "tool_context":
                continue
            assert param_name in doc, (
                f"Parameter {param_name!r} missing from docstring of {fn.__name__}"
            )
