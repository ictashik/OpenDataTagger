"""Issue #1: out of the box the app talks to this machine, and names no other."""
import re
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from . import utils
from .test_retrieval import _IsolatedRegistryMixin

LOOPBACK = ('localhost', '127.0.0.1')
IPV4 = re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])')


class DefaultConnectionTests(_IsolatedRegistryMixin, TestCase):

    def test_with_nothing_saved_the_model_server_is_this_machine(self):
        client, _ = utils.get_llm_client()

        self.assertIn(utils.get_active_connection()['host'], LOOPBACK)
        self.assertIn(urlsplit(str(client.base_url)).hostname, LOOPBACK)

    def test_a_saved_connection_replaces_the_default(self):
        utils.save_connection('models.invalid', '11434', 'some-model')

        client, model = utils.get_llm_client()

        self.assertEqual(urlsplit(str(client.base_url)).hostname, 'models.invalid')
        self.assertEqual(model, 'some-model')


class NoOtherMachineTests(SimpleTestCase):

    def test_code_compose_files_and_readme_hold_no_other_address(self):
        app = Path(settings.BASE_DIR)
        files = [p for folder in ('AthensMT', 'tagger_app')
                 for p in (app / folder).rglob('*')
                 if p.suffix in ('.py', '.html', '.js') and not p.name.startswith('test')]
        files += [app / 'Dockerfile', app.parent / 'readme.md',
                  *app.parent.glob('docker-compose*.yml')]
        found = []
        for path in filter(Path.is_file, files):
            for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                if any(not (a.startswith('127.') or a == '0.0.0.0') for a in IPV4.findall(line)):
                    found.append(f'{path.name}:{number}')   # never the address itself

        self.assertEqual(found, [])
