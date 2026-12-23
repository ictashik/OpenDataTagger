from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.cache import cache
import json
import logging
import os
import subprocess
import sys
from unittest import mock
from django.conf import settings
import pandas as pd

from . import utils
from .test_retrieval import _IsolatedRegistryMixin


class APITests(_IsolatedRegistryMixin, TestCase):
    """View/API tests for the main flows.

    _IsolatedRegistryMixin (from test_retrieval) points utils' CSV/JSON
    registry paths and Django's MEDIA_ROOT at a throwaway temp directory
    for each test, so these tests never write into the real app's
    projects.csv / connections.csv / stats.csv / media (issues #4, #5).
    """

    def setUp(self):
        super().setUp()
        self.client = Client()
        # Create test CSV file
        self.csv_content = b"col1,col2\nvalue1,value2\n"
        self.csv_file = SimpleUploadedFile("test.csv", self.csv_content, content_type="text/csv")

        # Create test config file
        self.config_content = b"OutputColumn,PromptTemplate\noutput1,template1\n"
        self.config_file = SimpleUploadedFile("test_config.csv", self.config_content, content_type="text/csv")

    def test_llm_status_view(self):
        response = self.client.get(reverse('llm_status'))
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        # The endpoint reports stats for the *active connection* — there is
        # no 'models' list here (model selection lives on the Connections &
        # Models page; see test_set_selected_model below).
        self.assertEqual(set(data), {'status', 'model', 'requests', 'total_time', 'avg_speed'})
        self.assertEqual(data['model'], utils.get_active_connection()['model'])

    def test_set_selected_model(self):
        # Selecting a model is a POST to the connection editor, which saves
        # the connection and makes it the active one. (The old version of
        # this test posted to a 'set_selected_model' URL that never
        # existed — issue #4.)
        response = self.client.post(reverse('connection_editor'), {
            'host': 'localhost', 'port': '11434', 'model': 'test-model',
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)['success'])
        self.assertEqual(utils.get_active_connection()['model'], 'test-model')

        # The sidebar's llm_status endpoint reflects the new active model.
        data = json.loads(self.client.get(reverse('llm_status')).content)
        self.assertEqual(data['model'], 'test-model')

        # Incomplete connections are rejected.
        response = self.client.post(reverse('connection_editor'), {'host': 'localhost'})
        self.assertEqual(response.status_code, 400)

    def test_upload_file_view(self):
        # Test successful upload
        response = self.client.post(reverse('upload_file'), {
            'csv_file': self.csv_file,
            'config_file': self.config_file
        })
        self.assertEqual(response.status_code, 302)  # Redirect status
        # Uploads land in a per-project folder (media/<project_id>/…),
        # never at the MEDIA_ROOT root.
        project_id = self.client.session['project_id']
        project_dir = os.path.join(settings.MEDIA_ROOT, project_id)
        self.assertTrue(os.path.exists(os.path.join(project_dir, 'test.csv')))
        self.assertTrue(os.path.exists(os.path.join(project_dir, 'test_config.csv')))

        # Test upload without config file: a second, separate project.
        csv_only = SimpleUploadedFile("test2.csv", self.csv_content, content_type="text/csv")
        response = self.client.post(reverse('upload_file'), {'csv_file': csv_only})
        self.assertEqual(response.status_code, 302)
        second_project_id = self.client.session['project_id']
        self.assertNotEqual(second_project_id, project_id)
        self.assertTrue(os.path.exists(os.path.join(settings.MEDIA_ROOT, second_project_id, 'test2.csv')))

    def test_define_columns_view(self):
        # Setup: Upload file first
        self.client.post(reverse('upload_file'), {
            'csv_file': self.csv_file,
            'config_file': self.config_file
        })

        # Test GET request
        response = self.client.get(reverse('define_columns'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'define_columns.html')

        # Test POST request
        post_data = {
            'input_columns': ['col1'],
            'output_column': ['new_col'],
            'prompt_template': ['test template']
        }
        # Saving starts the run; the thread is held back so the test never
        # calls a model server.
        with mock.patch('tagger_app.views.threading.Thread') as thread:
            response = self.client.post(reverse('define_columns'), post_data)
        self.assertEqual(response.status_code, 302)  # Redirect to tagging
        thread.return_value.start.assert_called_once_with()
        utils.PROGRESS_STATUS.clear()

    def test_tagging_progress_view(self):
        # Setup: Create a mock session key
        session = self.client.session
        session['tagging_session_key'] = 'test-session'
        session.save()

        # Test without progress data
        response = self.client.get(reverse('tagging_progress'))
        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertIn('error', data)

    def test_results_view(self):
        # Setup: Create mock tagged file
        tagged_df = pd.DataFrame({'col1': ['value1'], 'col2': ['value2']})
        tagged_file = os.path.join(settings.MEDIA_ROOT, 'test_tagged.csv')
        tagged_df.to_csv(tagged_file, index=False)

        # Set up session and cache
        session_key = 'test-session'
        session = self.client.session
        session['tagging_session_key'] = session_key
        session.save()

        # Set up cache with tagged file path
        cache.set(f"tagged_file_{session_key}", tagged_file)
        cache.set(f"logs_file_{session_key}", os.path.join(settings.MEDIA_ROOT, 'test_logs.csv'))

        # Test results view
        response = self.client.get(reverse('results'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'results.html')


class SettingsHardeningTests(_IsolatedRegistryMixin, TestCase):
    """Issue #3: settings.py used to hardcode DEBUG=True and a committed
    SECRET_KEY, plus a host list (issue #1) with a production domain and
    internal addresses. Configuration now comes from the environment with
    safe defaults, and media downloads work with DEBUG off."""

    def test_defaults_are_safe(self):
        # DEBUG defaults to off unless the operator sets ODT_DEBUG=1 —
        # covered by test_debug_default_is_off_unless_odt_debug_set,
        # which probes a real interpreter: this process always runs with
        # DEBUG=False under the test runner, so an in-process check here
        # could never fail (review finding 5).
        # The old committed key was a 'django-insecure-…' literal (issue
        # #3); the key must come from ODT_SECRET_KEY or the generated
        # AthensMT/.secret_key file, never be that insecure placeholder.
        self.assertGreaterEqual(len(settings.SECRET_KEY), 32)
        self.assertFalse(settings.SECRET_KEY.startswith('django-insecure-'))
        # Default host list: local only, no real host names in the repo.
        # (Django's test environment appends 'testserver' to ALLOWED_HOSTS.)
        if 'ODT_ALLOWED_HOSTS' not in os.environ:
            self.assertEqual(
                [h for h in settings.ALLOWED_HOSTS if h != 'testserver'],
                ['localhost', '127.0.0.1'],
            )
        if 'ODT_TRUSTED_ORIGINS' not in os.environ:
            self.assertEqual(settings.CSRF_TRUSTED_ORIGINS, [])

    def test_media_download_with_debug_off(self):
        # With DEBUG off the dev static handler is gone; the explicit
        # MEDIA_URL route must still serve files from MEDIA_ROOT.
        with override_settings(DEBUG=False):
            payload = b'odt t05 evidence\n'
            target = os.path.join(settings.MEDIA_ROOT, 't05_download.txt')
            with open(target, 'wb') as fh:
                fh.write(payload)
            response = self.client.get(settings.MEDIA_URL + 't05_download.txt')
            self.assertEqual(response.status_code, 200)
            # serve() returns a FileResponse: read its streaming content.
            self.assertEqual(b''.join(response.streaming_content), payload)
            response.close()

    def test_media_path_traversal_is_refused(self):
        # A media URL that escapes MEDIA_ROOT with '..' must not leak a
        # file outside it.
        outside = os.path.join(self.tmp_dir, 't05_secret.txt')
        with open(outside, 'wb') as fh:
            fh.write(b'secret outside media root\n')
        with override_settings(DEBUG=False):
            response = self.client.get(settings.MEDIA_URL + '../t05_secret.txt')
            self.assertEqual(response.status_code, 404)
            self.assertNotIn(b'secret outside media root', response.content)

    def test_static_file_served_with_debug_off(self):
        # Review finding 1: with DEBUG off, runserver served no static
        # files, so /static/tagger_app/js/graph_view.js (the Define
        # Columns graph view) and the admin CSS 404'd in the real
        # runserver-based deployments. The explicit STATIC_URL route must
        # serve them with DEBUG off.
        static_url = '/' + settings.STATIC_URL.lstrip('/')
        with override_settings(DEBUG=False):
            response = self.client.get(static_url + 'tagger_app/js/graph_view.js')
            self.assertEqual(response.status_code, 200)
            payload = b''.join(response.streaming_content)
            response.close()
        js_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            'static', 'tagger_app', 'js', 'graph_view.js')
        with open(js_path, 'rb') as fh:
            self.assertEqual(payload, fh.read())

    def test_static_path_traversal_is_refused(self):
        # A static URL that escapes a static root with '..' must be
        # refused with 404, never serve a file outside it.
        static_url = '/' + settings.STATIC_URL.lstrip('/')
        outside = os.path.join(self.tmp_dir, 't05_static_secret.txt')
        with open(outside, 'wb') as fh:
            fh.write(b'secret outside static root\n')
        with override_settings(DEBUG=False):
            response = self.client.get(static_url + '../t05_static_secret.txt')
            self.assertEqual(response.status_code, 404)
            content = getattr(response, 'content', b'')
            self.assertNotIn(b'secret outside static root', content)

    def test_request_errors_reach_the_console(self):
        # Review finding 2: with DEBUG off, Django configures no logging
        # handlers, so a 500 left no traceback anywhere — including the
        # .run/app.log the runserver-based deployments capture stderr
        # into. settings.py's LOGGING must route django.request errors to
        # a console (stderr) handler.
        logger = logging.getLogger('django.request')
        console = [h for h in logger.handlers
                   if isinstance(h, logging.StreamHandler)]
        self.assertTrue(console,
                        'django.request has no console handler — 500 '
                        'tracebacks would be dropped with DEBUG off')
        self.assertTrue(logger.isEnabledFor(logging.ERROR))

    def _debug_in_subprocess(self, extra_env):
        """Import AthensMT.settings in a fresh interpreter and return its
        DEBUG value. The subprocess environment drops every ODT_* variable
        the parent process might carry, so the probe sees exactly the
        environment this test builds — no leakage from the test runner."""
        env = {k: v for k, v in os.environ.items() if not k.startswith('ODT_')}
        env.update(extra_env)
        code = (
            "import os\n"
            "os.environ['DJANGO_SETTINGS_MODULE'] = 'AthensMT.settings'\n"
            "from django.conf import settings\n"
            "print(settings.DEBUG)\n"
        )
        project_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        proc = subprocess.run([sys.executable, '-c', code], env=env,
                              cwd=project_dir, capture_output=True,
                              text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def test_debug_default_is_off_unless_odt_debug_set(self):
        # Review finding 5 (nit): the old in-process assertion ("if
        # ODT_DEBUG not in os.environ: assertFalse(settings.DEBUG)") could
        # never fail under the test runner, which forces DEBUG=False.
        # Probe a real interpreter instead: ODT_DEBUG unset -> DEBUG off,
        # ODT_DEBUG=1 -> DEBUG on.
        self.assertEqual(self._debug_in_subprocess({}), 'False')
        self.assertEqual(self._debug_in_subprocess({'ODT_DEBUG': '1'}), 'True')
