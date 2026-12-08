"""Sphinx configuration for the cardano-tools documentation (Read the Docs)."""

from __future__ import annotations

from importlib.metadata import version as _version

project = "cardano-tools"
author = "Viper Science"
copyright = "Viper Science"
release = _version("cardano-tools")
version = ".".join(release.split(".")[:2])

extensions = [
    "myst_parser",
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",
    "sphinx.ext.viewcode",
    "sphinx.ext.intersphinx",
    "sphinx_copybutton",
]

source_suffix = {".md": "markdown", ".rst": "restructuredtext"}
exclude_patterns = ["_build"]

myst_enable_extensions = ["colon_fence", "deflist"]
myst_heading_anchors = 3

autodoc_member_order = "bysource"
autodoc_typehints = "description"
autodoc_default_options = {"members": True, "show-inheritance": True}
napoleon_numpy_docstring = True
napoleon_google_docstring = False

intersphinx_mapping = {"python": ("https://docs.python.org/3", None)}

html_theme = "furo"
html_title = f"cardano-tools {release}"

# Fail the build on broken cross-references (with -W / fail_on_warning).
nitpicky = True
nitpick_ignore = [
    ("py:class", "PathLike"),
    ("py:class", "optional"),
    ("py:class", "iterable"),
    ("py:class", '"current"'),
    ("py:class", '"next"'),
    ("py:class", "EllipsisType"),
    ("py:class", "LedgerSet"),
    ("py:class", "SnapshotName"),
]

_SUBMODULES = ("cli_tools", "cncli_tools", "wallet_tools", "node_tools", "utils")


def _resolve_reexports(app, env, node, contnode):
    """Resolve ``cardano_tools.X`` (the public import path) to the module that
    documents X, e.g. ``cardano_tools.cli_tools.NodeCLI``."""
    target = node.get("reftarget", "")
    if node.get("refdomain") != "py" or not target.startswith("cardano_tools."):
        return None
    rest = target.removeprefix("cardano_tools.")
    domain = env.get_domain("py")
    for module in _SUBMODULES:
        full = f"cardano_tools.{module}.{rest}"
        if full in domain.objects:
            return domain.resolve_xref(
                env, node["refdoc"], app.builder, node["reftype"], full, node, contnode
            )
    return None


def setup(app):
    app.connect("missing-reference", _resolve_reexports)
