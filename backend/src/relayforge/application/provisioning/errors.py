"""Refusals of the provisioning service. `code` is stable and safe to print."""


class ProvisioningRefused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
