from datetime import UTC, datetime
from uuid import UUID

class ServiceError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def reference_time(value):
    try:
        timestamp, random_part = value.split("_", 1)
        UUID(random_part)
        return (
            datetime.strptime(timestamp, "%Y%m%dT%H%M%SZ")
            .replace(tzinfo=UTC)
            .timestamp()
        )
    except (ValueError, AttributeError):
        raise ValueError("invalid request reference") from None
