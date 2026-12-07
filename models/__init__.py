"""Models: the probabilistic pieces, kept separate from the services that run them.

Nothing here reads a database or a file. Each module takes arrays and returns
arrays and a fitted-parameter record, so the maths can be tested against a
simulation without a warehouse, and a service can be rerun on a fixture.
"""
