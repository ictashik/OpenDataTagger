"""T06: db.sqlite3, projects.csv and stats.csv are not in git.

A fresh checkout has none of them, so the app must create each one itself.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

from django.conf import settings
from django.test import SimpleTestCase

DATA_FILES = ['db.sqlite3', 'projects.csv', 'stats.csv']

# Run inside a copy of the app that has none of the data files. Importing
# AthensMT.wsgi is what `runserver` and any other WSGI server do, and nothing
# here runs `migrate`.
FIRST_USE = """
import json, os
from AthensMT.wsgi import application
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from tagger_app import utils

client = Client(HTTP_HOST='localhost', raise_request_exception=False)
home = client.get(reverse('home')).status_code
upload = client.post(reverse('upload_file'), {
    'csv_file': SimpleUploadedFile('people.csv', b'name\\nAda\\nGrace\\n'),
    'mode': 'text',
}).status_code
next_page = client.get(reverse('define_columns')).status_code
utils.record_stat('127.0.0.1', 9, 'fake', 'session', 'project', 1, 2, 0.5)
print(json.dumps({
    'home': home,
    'upload': upload,
    'define_columns': next_page,
    'projects': [p['name'] for p in utils.load_projects()],
    'stat_rows': [s['requests'] for s in utils.get_host_stats()],
    'files': [f for f in %r if os.path.isfile(f)],
}))
""" % (DATA_FILES,)


# A fresh checkout has no connections.csv either, so nothing in the
# subprocess may reach the network.
NO_NETWORK = '''
import socket
def _refuse(*args, **kwargs):
    raise OSError('no network in this test')
socket.socket.connect = socket.socket.connect_ex = _refuse
'''


def _git(*args):
    return subprocess.run(['git', *args], cwd=settings.BASE_DIR,
                          capture_output=True, text=True, timeout=60)


class RuntimeDataIsNotTrackedTests(SimpleTestCase):

    def setUp(self):
        if not shutil.which('git') or _git('rev-parse', '--is-inside-work-tree').returncode:
            self.skipTest('not a git checkout')

    def test_the_data_files_are_not_tracked(self):
        self.assertEqual(_git('ls-files', '--', *DATA_FILES).stdout.split(), [])

    def test_the_data_files_are_ignored(self):
        ignored = _git('check-ignore', '--no-index', '--', *DATA_FILES)
        self.assertEqual(ignored.stdout.split(), DATA_FILES)


class FreshCheckoutTests(SimpleTestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = os.path.join(tmp.name, 'AthensMT')
        for package in ('AthensMT', 'tagger_app'):  # code only, no data
            shutil.copytree(os.path.join(settings.BASE_DIR, package),
                            os.path.join(self.app, package),
                            ignore=shutil.ignore_patterns('__pycache__'))

    def _run(self, code):
        env = {k: v for k, v in os.environ.items() if not k.startswith('ODT_')}
        env['DJANGO_SETTINGS_MODULE'] = 'AthensMT.settings'
        proc = subprocess.run([sys.executable, '-c', NO_NETWORK + code],
                              cwd=self.app, env=env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip().splitlines()

    def test_an_app_without_the_data_files_works_and_creates_them(self):
        for name in DATA_FILES:
            self.assertFalse(os.path.exists(os.path.join(self.app, name)), name)

        result = json.loads(self._run(FIRST_USE)[-1])

        self.assertEqual(result, {
            'home': 200,
            'upload': 302,
            'define_columns': 200,
            'projects': ['people'],
            'stat_rows': [1],
            'files': DATA_FILES,
        })

    def test_a_second_start_keeps_the_database(self):
        add = ("from AthensMT.wsgi import application\n"
               "from django.contrib.sessions.backends.db import SessionStore\n"
               "s = SessionStore(); s['kept'] = 1; s.save(); print(s.session_key)")
        key = self._run(add)[-1]
        read = ("from AthensMT.wsgi import application\n"
                "from django.contrib.sessions.backends.db import SessionStore\n"
                "print(SessionStore(%r).get('kept'))" % key)
        self.assertEqual(self._run(read)[-1], '1')
