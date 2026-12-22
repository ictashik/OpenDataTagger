"""OpenDataTagger v2: fill columns of a CSV using language models on your own machines.

Layout follows DESIGN §4 (docs/v2/DESIGN.md on the v2 branch):

- ``contracts``   shared dataclasses, enums and Protocols (DESIGN §8). Frozen after T10.
- ``cli``         the ``odt`` command line entry point (T17 fills it in).
- ``config``      operator configuration (T17).
- ``db``          SQLite storage: migrations, connection factory, repositories (T11).
- ``domain``      pure code: templates, conditions, context, parsing (T12).
- ``providers``   model providers: ollama, router (T13).
- ``engine``      scheduler, dispatcher, run lifecycle, health (T14, T15).
- ``ingest``      CSV in, export out, v1 import (T16).
- ``api``         HTTP API and live events (T20).
- ``testing``     fake provider servers for tests (T13).
"""
