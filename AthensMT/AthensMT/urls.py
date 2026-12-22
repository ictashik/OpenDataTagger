"""
URL configuration for AthensMT project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
import re

from django.contrib import admin
from django.contrib.staticfiles import views as staticfiles_views
from django.urls import path, include, re_path
from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.http import Http404
from django.views.static import serve


def _static_view(request, path):
    """Serve static files with any server, not just runserver.

    With DEBUG off, runserver's built-in static handling is gone, so
    /static/… (e.g. tagger_app/js/graph_view.js and the admin CSS) 404s
    in real deployments — both setup scripts and the Dockerfile use
    runserver. staticfiles' serve view refuses everything when DEBUG is
    off unless insecure=True; with that it serves exactly what the
    staticfiles finders serve. A path escaping a finder root ('..')
    raises SuspiciousFileOperation; refuse with 404, like the media
    route does."""
    try:
        return staticfiles_views.serve(request, path, insecure=True)
    except SuspiciousFileOperation:
        raise Http404("No such static file")


def _media_view(request, path):
    """Serve uploaded media files with any server, not just runserver.

    With DEBUG off, django.conf.urls.static.static() returns nothing and
    every download link 404s. This delegates to Django's static serve
    view, limited to MEDIA_ROOT; a path escaping MEDIA_ROOT ('..') is
    refused with 404 instead of raising SuspiciousFileOperation."""
    try:
        return serve(request, path, document_root=settings.MEDIA_ROOT)
    except SuspiciousFileOperation:
        raise Http404("No such media file")


urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('tagger_app.urls')),
    # Explicit MEDIA_URL route, always on: downloads must work with
    # DEBUG off too (the old runserver-only helper served media only
    # when DEBUG was on).
    re_path(r'^{}(?P<path>.*)$'.format(re.escape(settings.MEDIA_URL.lstrip('/'))), _media_view),
    # Explicit STATIC_URL route, always on: with DEBUG off runserver serves
    # no static files, which broke the graph view JS and the admin CSS in
    # the runserver-based deployments (setup_mac.sh, the Dockerfile).
    re_path(r'^{}(?P<path>.*)$'.format(re.escape(settings.STATIC_URL.lstrip('/'))), _static_view),
]