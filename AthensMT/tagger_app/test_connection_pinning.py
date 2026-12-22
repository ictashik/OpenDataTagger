"""
T02 — one run, one server and model.

The tagging loop looked up the active connection again for every model call,
so saving another connection during a run sent the remaining rows to the new
server and one column was produced by two models. The connection is now read
once when the run starts and used for every call of that run, including the
query embedding for reference grounding.

The OpenAI client and the embedding request are faked here, one level below
get_llm_client/embed_texts, so the tests see which server each call went to.
"""
import io
import json
import os
import types
from unittest import mock

import numpy as np
from django.urls import reverse

from . import utils
from .test_failures import FailureTestBase, _resp

OLD = {'host': 'old.invalid', 'port': '1111', 'model': 'old-model'}
NEW = {'host': 'new.invalid', 'port': '2222', 'model': 'new-model'}


def _save(conn):
    utils.save_connection(conn['host'], conn['port'], conn['model'], 'fake-embed')


class ConnectionPinningTests(FailureTestBase):

    def setUp(self):
        super().setUp()
        _save(OLD)
        self.calls = []      # (base_url, model) of every chat call
        self.embeds = []     # url of every embedding call

        def openai_client(base_url, api_key):
            def create(model, messages, **kwargs):
                self.calls.append((base_url, model))
                _save(NEW)   # someone edits the connection mid-run
                return _resp('Best Answer: YES\nExplanation: because')
            completions = types.SimpleNamespace(create=create)
            return types.SimpleNamespace(chat=types.SimpleNamespace(completions=completions))

        def urlopen(request, timeout=None):
            self.embeds.append(request.full_url)
            return io.BytesIO(json.dumps({'embeddings': [[1.0, 0.0]]}).encode())

        for patcher in (mock.patch.object(utils.openai, 'OpenAI', openai_client),
                        mock.patch.object(utils.urllib.request, 'urlopen', urlopen)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_rows(self, session_key, retrieval=False, project_id=None):
        csv_path = self.write_source_csv(n_rows=3)
        definition = {'OutputColumn': 'a', 'PromptTemplate': 'A?'}
        if retrieval:
            definition['RetrievalConfig'] = json.dumps({'enabled': True, 'top_k': 1})
        config_path, outputs = self.write_config_csv([definition])
        base = csv_path.rsplit('.', 1)[0]
        if os.path.exists(base + '_tagged.csv'):
            os.remove(base + '_tagged.csv')
        utils.row_by_row_tagger(session_key, csv_path, config_path, ['name'], outputs,
                                project_id=project_id)
        self.assertEqual(utils.PROGRESS_STATUS[session_key]['status'], 'finished')

    def test_every_call_of_a_run_uses_the_connection_it_started_with(self):
        self.run_rows('first')
        self.assertEqual(self.calls, [('http://old.invalid:1111/v1', 'old-model')] * 3)
        self.assertEqual(utils.get_active_connection()['model'], 'new-model')

        self.calls.clear()
        self.run_rows('second')
        self.assertEqual(self.calls, [('http://new.invalid:2222/v1', 'new-model')] * 3)

    def test_the_query_embedding_uses_the_same_connection(self):
        vectors = np.array([[1.0, 0.0]], dtype=np.float32)
        meta = [{'text': 'reference', 'source': 'ref.csv row 1'}]
        with mock.patch.object(utils, 'load_reference_index', return_value=(vectors, meta)), \
                mock.patch.object(utils, 'get_reference_manifest',
                                  return_value={'embedding_model': 'fake-embed'}):
            project_id = 'p-embed'
            utils.save_project(project_id, 'p', self.write_source_csv(n_rows=3))
            self.run_rows('first', retrieval=True, project_id=project_id)
        self.assertEqual(self.embeds, ['http://old.invalid:1111/api/embed'] * 3)

    def test_the_progress_endpoint_names_the_runs_server_and_model(self):
        self.run_rows('first')
        session = self.client.session
        session['tagging_session_key'] = 'first'
        session.save()
        data = self.client.get(reverse('tagging_progress')).json()
        self.assertEqual((data['host'], data['model']), ('old.invalid', 'old-model'))
