"""SQL for the state store, grouped by what it reads.

Two rules hold everywhere in this package:

* **Scoping is applied here, not in the routes.** A function that returns
  customer-level rows takes the caller's :class:`auth.roles.Scope` and refuses
  to build the query when the scope does not allow it. A handler that forgets a
  check therefore returns an error rather than someone else's data.
* **Customer-level reads write an audit row before they return.** The read
  function takes an :class:`~api.repositories.audit.AuditSink`; there is no path
  that hands customer data to a caller without recording who asked.
"""


class NotFound(Exception):
    """The row is not there, or is not in scope.

    The two cases are deliberately one exception: an out-of-scope customer must
    not be distinguishable from a missing one, or the 404 becomes an oracle for
    which customers exist.
    """

    def __init__(self, resource: str, resource_id: str):
        super().__init__(f"{resource} {resource_id} not found")
        self.resource = resource
        self.resource_id = resource_id


class Conflict(Exception):
    """The request is well formed but the current state refuses it."""
