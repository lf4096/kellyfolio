"""Web API: a thin FastAPI wrapper around the kellyfolio library.

All real logic lives in ``kellyfolio.core`` / ``kellyfolio.engine`` /
``kellyfolio.data`` — the server only adds HTTP plumbing and a background
run manager, so the CLI and tests keep working unchanged.
"""
