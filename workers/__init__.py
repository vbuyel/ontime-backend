"""Background worker process: outbox relay, e-mail queue and scheduled jobs.

Run with ``python -m workers`` (the ``worker`` service in docker-compose). It uses the
same code base and database as the API but is a separate process, so scaling the API
never multiplies background work.
"""
