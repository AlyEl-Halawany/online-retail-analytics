"""Pipelines: the command-line entry points that run the services.

Orchestration (queues, retries, the DAG) belongs to the worker workstream. What
lives here is the callable unit it calls, the on-demand runner, and the measured
reproductions of the old repository's numbers that this rebuild corrects.
"""
