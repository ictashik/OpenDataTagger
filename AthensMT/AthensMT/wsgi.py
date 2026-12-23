"""
WSGI config for AthensMT project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.0/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'AthensMT.settings')

application = get_wsgi_application()

# Imported here because it needs the loaded app registry.
from tagger_app.startup import ensure_database  # noqa: E402

ensure_database()
