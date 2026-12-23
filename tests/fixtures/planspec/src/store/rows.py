"""A made-up file for the audit example."""


def all_rows(database) -> list:
    return database.execute("SELECT * FROM things").fetchall()
