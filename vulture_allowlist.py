"""Names vulture can't see being used (called by frameworks, not by our code)."""

# FastAPI calls route functions and middleware through decorators.
health  # noqa: B018, F821
freshness  # noqa: B018, F821
meta  # noqa: B018, F821
log_requests  # noqa: B018, F821
