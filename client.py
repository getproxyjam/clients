"""Deprecated import path — use ``proxyjam`` instead.

The 0.1.x releases of the ``proxyjam`` package installed the SDK as a top-level
module named ``client``, so ``from client import ProxyJamClient`` is what early
integrations wrote. This shim keeps those imports working; every name is
re-exported from ``proxyjam``. It will be removed in a future major release.
"""

import warnings

from proxyjam import *  # noqa: F403
from proxyjam import __all__ as __all__

warnings.warn(
    "Importing `client` is deprecated and the module will be removed in a "
    "future major release; import `proxyjam` instead.",
    DeprecationWarning,
    stacklevel=2,
)
