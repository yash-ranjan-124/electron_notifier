class DeliveryRefusedError(Exception):
    """The receiving side said no. Retrying cannot help."""

    def __init__(self, message: str, *, bad_address: bool = False) -> None:
        super().__init__(message)
        self.bad_address = bad_address


class SubscriptionGoneError(Exception):
    """The browser withdrew its push subscription."""
