class TransientTaskError(Exception):
    """Retryable Celery failure (network, Redis, DB pool, lock contention)."""


class NonRetryableTaskError(Exception):
    """Payload/validation errors — do not retry."""
