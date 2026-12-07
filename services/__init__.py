"""The four analyses, as services.

Each subpackage is one analysis: a pure ``compute`` over an input frame, and a
``service`` that reads the input through the foundation's ``as_of`` interface,
writes a versioned artifact, and records what it assumed.

Nothing in here imports a notebook or the Dash app. The foundation (``cip``) is
the only dependency, and it is read-only from this side.
"""
