"""The one error of the ingest package."""


class IngestError(ValueError):
    """A file, folder or run that cannot be read or written; the message says
    why, for the person who asked."""
