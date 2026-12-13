class ObservationExpired(ValueError):
    """A valid observation aged out before use; the next sample may recover."""
