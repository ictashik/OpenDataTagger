"""Model providers implementing the Provider protocol (DESIGN §8, §9).

- ``ollama.py``: one Ollama server is one host with one machine.
- ``router.py``: the batch door of a fleet router (I8: batch path only).
- ``sd.py``: one ``sd_server`` is one host with one machine that makes images.
- ``factory.py``: ``make_provider(kind, base_url, …)`` for host records.
- ``_http.py``: private shared wire format and §8 error mapping.
"""

from odt.providers.factory import make_provider
from odt.providers.ollama import OllamaProvider
from odt.providers.router import DisallowedBackendError, RouterProvider
from odt.providers.sd import SdProvider

__all__ = [
    "DisallowedBackendError",
    "OllamaProvider",
    "RouterProvider",
    "SdProvider",
    "make_provider",
]
