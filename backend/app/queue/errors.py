class PermanentJobError(Exception):
    """Raised by a handler when retrying can't help. The job ends as `failed`."""
