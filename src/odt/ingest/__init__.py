"""Getting data in and out (DESIGN §12): the one interface the CLI, the API and
the MCP server share.

- :func:`read_table` reads a file (CSV, TSV, JSONL or XLSX) into strings;
- :func:`store_table` and :func:`load_dataset` make it a project's dataset;
- :func:`export_run` renders a run as CSV, XLSX or JSONL;
- :func:`import_v1` brings the projects of a v1 folder over,
  :func:`read_config` reads one v1 config file and :func:`parse_config` an
  uploaded one.

Everything is synchronous and takes a ``sqlite3.Connection`` from
``odt.db.open_db``; async callers use ``asyncio.to_thread``. A file or folder
that cannot be used raises :class:`IngestError`, whose message is for a person.
"""

from odt.ingest.errors import IngestError
from odt.ingest.export import FORMATS, Export, export_run
from odt.ingest.tables import MAX_BYTES, Table, load_dataset, read_table, store_table
from odt.ingest.v1_import import (
    CONFIG_MAX_BYTES,
    ImportReport,
    V1Project,
    import_v1,
    parse_config,
    read_config,
)

__all__ = [
    "CONFIG_MAX_BYTES",
    "FORMATS",
    "MAX_BYTES",
    "Export",
    "ImportReport",
    "IngestError",
    "Table",
    "V1Project",
    "export_run",
    "import_v1",
    "load_dataset",
    "parse_config",
    "read_config",
    "read_table",
    "store_table",
]
