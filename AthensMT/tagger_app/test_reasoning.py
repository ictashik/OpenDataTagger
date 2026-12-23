"""
T04 — tagging calls ask for no reasoning.

Thinking models write hundreds of hidden tokens before a one-word answer.
Text-mode tagging calls send reasoning_effort (ODT_LLM_REASONING_EFFORT,
default 'none'). A server that rejects the field is asked once more without
it, and the rest of that run does not send it.
"""
import os
from unittest import mock

import openai
import pandas as pd

from . import utils
from .test_failures import FailureTestBase, _FakeClient, _resp

ANSWER = "Best Answer: YES\nExplanation: because"


def _error(cls, message):
    """An openai error as the client would raise it. Built without its
    constructor, which differs between the library's major versions."""
    error = cls.__new__(cls)
    Exception.__init__(error, message)
    return error


def _bad_request(message="'reasoning_effort' is not supported by this model"):
    return _error(openai.BadRequestError, message)


def _rejects_the_field(message="this model does not support thinking"):
    def script(n, kwargs):
        if "extra_body" in kwargs:
            raise _bad_request(message)
        return _resp(ANSWER)
    return script


def _always(error):
    def script(n, kwargs):
        raise error
    return script


class ReasoningEffortTests(FailureTestBase):

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("ODT_LLM_REASONING_EFFORT", None)

    def call(self, script):
        fake = _FakeClient(script)
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "m")):
            result = utils.call_llm_tagging("system", "user")
        return result, fake.completions.calls

    def sent(self, calls):
        return [call.get("extra_body") for call in calls]

    def run_rows(self, script, session_key):
        csv_path = self.write_source_csv(n_rows=3)
        if os.path.exists(self.tagged_path_for(csv_path)):
            os.remove(self.tagged_path_for(csv_path))
        config_path, outputs = self.write_config_csv([{"OutputColumn": "a", "PromptTemplate": "A?"}])
        fake = _FakeClient(script)
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "m")):
            status = self.run_tagger(csv_path, config_path, outputs, session_key=session_key,
                                     input_columns=["name"])
        tagged = pd.read_csv(self.tagged_path_for(csv_path))
        return status, fake.completions.calls, list(tagged["a"])

    def test_a_call_asks_for_no_reasoning(self):
        (answer, _, _), calls = self.call(lambda n, kwargs: _resp(ANSWER))
        self.assertEqual(answer, "YES")
        self.assertEqual(self.sent(calls), [{"reasoning_effort": "none"}])

    def test_the_environment_sets_the_value(self):
        os.environ["ODT_LLM_REASONING_EFFORT"] = "low"
        _, calls = self.call(lambda n, kwargs: _resp(ANSWER))
        self.assertEqual(self.sent(calls), [{"reasoning_effort": "low"}])

    def test_an_empty_value_sends_nothing(self):
        os.environ["ODT_LLM_REASONING_EFFORT"] = ""
        _, calls = self.call(lambda n, kwargs: _resp(ANSWER))
        self.assertEqual(self.sent(calls), [None])

    def test_a_server_that_rejects_it_is_asked_once_without_it_per_run(self):
        status, calls, answers = self.run_rows(_rejects_the_field(), "first")
        self.assertEqual(self.sent(calls), [{"reasoning_effort": "none"}, None, None, None])
        self.assertEqual(answers, ["YES"] * 3)
        self.assertEqual(status["failed_cells"], 0)

        _, calls, _ = self.run_rows(_rejects_the_field(), "second")
        self.assertEqual(self.sent(calls), [{"reasoning_effort": "none"}, None, None, None],
                         "a new run asks again")

    def test_another_bad_request_is_a_failure(self):
        (answer, reason, _), calls = self.call(_always(_bad_request("context length exceeded")))
        self.assertIsNone(answer)
        self.assertIn("context length", reason)
        self.assertEqual(len(calls), 1)

    def test_a_server_error_that_mentions_reasoning_is_a_failure(self):
        error = _error(openai.InternalServerError, "reasoning engine crashed")
        (answer, _, _), calls = self.call(_always(error))
        self.assertIsNone(answer)
        self.assertEqual(len(calls), 1)

    def test_a_failure_of_the_second_try_is_a_failure(self):
        def script(n, kwargs):
            raise _bad_request() if n == 1 else RuntimeError("Connection refused")
        (answer, reason, _), calls = self.call(script)
        self.assertIsNone(answer)
        self.assertEqual(reason, "Connection refused")
        self.assertEqual(len(calls), 2)
