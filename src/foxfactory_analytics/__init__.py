"""Server-side events from Django to Foxfactory Analytics.

from foxfactory_analytics import track

track("signup", {"plan": "pro"}, request=request)
"""

__version__ = "0.1.0"

from .events import Event  # noqa: E402
from .exceptions import AnalyticsError, APIError, InvalidEvent  # noqa: E402
from .tracking import flush, track, tracked  # noqa: E402

__all__ = [
    "APIError",
    "AnalyticsError",
    "Event",
    "InvalidEvent",
    "__version__",
    "flush",
    "track",
    "tracked",
]
