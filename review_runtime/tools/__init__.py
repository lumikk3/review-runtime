"""Business tools injected into the runtime registry."""

from review_runtime.tools import analysis, diff, findings, publish


def register_tools() -> None:
    diff.register_tools()
    analysis.register_tools()
    findings.register_tools()
    publish.register_tools()


register_tools()

__all__ = ["register_tools"]
