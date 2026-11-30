"""File plugins register themselves on import."""

from . import fidelity, generic, wealthfront, wealthscape, wellsfargo  # noqa: F401
from .registry import (  # noqa: F401
    AmbiguousFormat,
    all_sources,
    detect,
    detect_all,
    get_source,
    register_source,
)
