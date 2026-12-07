"""The worker: claims jobs from the ledger, runs them, records what happened.

The worker is a separate process from the API on purpose. Batch work over the
fact table (a full rescore, a cohort rebuild, an audience export) therefore
cannot contend with the request path for anything except the state database's
connection pool, and the ledger's lease mechanism is what keeps the two honest
when one of them dies.

``worker.runner``   claim, execute, heartbeat, complete or fail
``worker.handlers`` one function per job kind
``worker.scoring``  the default scoring source, behind the contract in
                    ``api.contract.scoring``
"""
