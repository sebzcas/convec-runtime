class CloudProviderError(Exception):
    """Cloud platform operation exception."""


class CloudConnectionError(CloudProviderError):
    """Cloud platform connection or authentication exception."""


class CloudResourceNotFoundError(CloudProviderError):
    """Cloud resource does not exist."""


class CloudOperationError(CloudProviderError):
    """Cloud platform operation failed."""


class CloudOperationNotSupportedError(CloudProviderError):
    """The current Provider does not support this operation."""
