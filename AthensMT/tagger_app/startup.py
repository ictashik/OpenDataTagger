"""What a fresh checkout needs before the first request."""
from django.core.management import call_command
from django.db import connection


def ensure_database():
    """Create the tables in db.sqlite3 when they are missing.

    db.sqlite3 is not in git and holds the sessions, so a server started on a
    fresh checkout without `manage.py migrate` would fail at the first upload
    with "no such table: django_session".
    """
    if 'django_session' in connection.introspection.table_names():
        return
    call_command('migrate', interactive=False, verbosity=0)
    print('db.sqlite3 had no tables: migrations applied.', flush=True)
