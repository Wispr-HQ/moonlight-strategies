"""moonlight-strategies: the open starter kit for Moonlight strategy files (contract v0.2).

The interface (Order, Flatten, Cancel, Bar, Working, Context), the canonical prompt, and a
local checker. No credentials, no broker or firm connections, no order routing, no live
data, and nothing here talks to Moonlight's cloud.
"""

from ._examples import examples_dir
from .interface import Bar, Cancel, Context, Flatten, Order, Working
from .prompt import CONTRACT_VERSION, load_prompt

__version__ = "0.2.1"

__all__ = ["Bar", "Cancel", "Context", "Flatten", "Order", "Working", "CONTRACT_VERSION", "load_prompt",
           "examples_dir", "__version__"]
