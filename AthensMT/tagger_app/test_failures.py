"""
T01 — a failed call is not an answer.

With the model server down (or replying empty), v1 used to store the string
"ERROR" in every cell, report the run as finished, and never retry: a non-empty
cell counts as finished on resume. These tests pin the fixed behaviour:

  * call_llm_tagging signals failure with best_answer=None (an empty reply is
    a failure too), and failed calls are never recorded in stats;
  * a failed cell stays empty, its <col>_exp column says FAILED: <reason>, and
    later columns that depend on it (as condition field or as explicitly
    selected input context) are left empty — never given the condition's
    default value. Failures are not counted in the live analytics;
  * five failed calls in a row stop the run with an 'error: ...' status;
  * a restart loads the tagged output and skips every (row, column) that
    already has a value, so finished rows survive and are not re-called;
  * the progress endpoint reports failed_cells, and the results page's
    Retry-failed endpoint fills only the empty cells.

The LLM client is always mocked (utils.get_llm_client is patched) — no test
here touches the network.
"""
import os
import threading
import time
import types
import unittest.mock as mock

import pandas as pd
from django.conf import settings
from django.test import Client, TestCase
from django.urls import reverse

from . import utils
from .test_retrieval import _IsolatedRegistryMixin


# ─── Mocked LLM client ────────────────────────────────────────────────────────

def _resp(content):
    """A minimal stand-in for the openai chat-completion response object."""
    message = types.SimpleNamespace(content=content)
    choice = types.SimpleNamespace(message=message)
    return types.SimpleNamespace(choices=[choice], usage=None)


def _ok_answer(content="Best Answer: YES\nExplanation: because"):
    return lambda n, kwargs: _resp(content)


def _fail(reason="Connection refused"):
    def script(n, kwargs):
        raise RuntimeError(reason)
    return script


def _fail_when(needle, reason="Connection refused"):
    """Fail only when the user prompt contains `needle`."""
    def script(n, kwargs):
        user_prompt = kwargs["messages"][1]["content"]
        if needle in user_prompt:
            raise RuntimeError(reason)
        return _resp("Best Answer: YES\nExplanation: because")
    return script


def _fail_when_n_fail_middle():
    """Fail the 2nd and 3rd calls only (rows 1 and 2 of a 3-row run)."""
    def script(n, kwargs):
        if n in (2, 3):
            raise RuntimeError("Connection refused")
        return _resp("Best Answer: YES\nExplanation: because")
    return script


class _FakeCompletions:
    def __init__(self, script):
        self._script = script
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._script(len(self.calls), kwargs)


class _FakeClient:
    """Stand-in for openai.OpenAI: only .chat.completions.create is used by
    call_llm_tagging."""

    def __init__(self, script):
        self.completions = _FakeCompletions(script)
        self.chat = types.SimpleNamespace(completions=self.completions)

    @property
    def prompts(self):
        return [c["messages"][1]["content"] for c in self.completions.calls]


class FailureTestBase(_IsolatedRegistryMixin, TestCase):
    """Shared helpers: run the tagger synchronously, wait for view-driven runs."""

    def setUp(self):
        super().setUp()
        self.client = Client()

    def tearDown(self):
        # PROGRESS_STATUS/PAUSE_FLAGS/CANCEL_FLAGS are module-level and shared
        # across the whole suite — never leave one test's runs in them.
        utils.PROGRESS_STATUS.clear()
        utils.PAUSE_FLAGS.clear()
        utils.CANCEL_FLAGS.clear()
        super().tearDown()

    def write_source_csv(self, n_rows=3, name_col="name"):
        csv_path = self._media_path("source.csv")
        pd.DataFrame({
            name_col: [f"item-{i}" for i in range(n_rows)],
            "qty": list(range(n_rows)),
        }).to_csv(csv_path, index=False)
        return csv_path

    def write_config_csv(self, definitions):
        """definitions: list of dicts with at least OutputColumn/PromptTemplate.
        Returns (config_path, output_definitions) with the definitions read back
        through load_config_file — the same path the app uses at run time."""
        path = self._media_path("config.csv")
        pd.DataFrame(definitions).to_csv(path, index=False)
        return path, utils.load_config_file(path)

    def _media_path(self, name):
        return os.path.join(settings.MEDIA_ROOT, name)

    def run_tagger(self, csv_path, config_path, output_definitions, session_key="s-test",
                    input_columns=None, start_row=0):
        utils.row_by_row_tagger(
            session_key, csv_path, config_path, input_columns or [],
            output_definitions, project_id=None, mode="text", start_row=start_row,
        )
        return utils.PROGRESS_STATUS[session_key]

    def tagged_path_for(self, csv_path):
        base, _ = csv_path.rsplit(".", 1)
        return base + "_tagged.csv"

    def other_thread_idents(self):
        me = threading.current_thread().ident
        return {t.ident for t in threading.enumerate() if t.ident != me}

    def wait_for_run(self, session_key, before=None, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            ps = utils.PROGRESS_STATUS.get(session_key)
            if ps:
                status = str(ps.get("status", ""))
                if status == "finished" or status.startswith("error") or status == "cancelled":
                    break
            time.sleep(0.05)
        else:
            raise AssertionError(f"run for {session_key} never reached a final status")
        if before is not None:
            # The view-driven run happens in a daemon thread whose last act is
            # update_project() — wait for it to actually exit, or that write
            # can land in the REAL projects.csv after tearDown lifts the
            # registry patches (a race, not a deterministic clean-up).
            deadline = time.time() + timeout
            while time.time() < deadline:
                if not (self.other_thread_idents() - before):
                    return ps
                time.sleep(0.02)
            raise AssertionError("run thread did not exit in time")
        return ps


# ─── 1. call_llm_tagging signals failure distinctly ──────────────────────────

class CallLlmTaggingFailureTests(FailureTestBase):

    def test_exception_returns_none_answer_with_reason(self):
        fake = _FakeClient(_fail("connection refused on port 1"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            best_answer, explanation, usage = utils.call_llm_tagging("sys", "user")
        self.assertIsNone(best_answer, "a failed call must signal failure with best_answer=None")
        self.assertIn("connection refused", explanation)

    def test_empty_reply_is_a_failure(self):
        for empty in ("", "   ", "\n"):
            fake = _FakeClient(_ok_answer(empty))
            with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
                best_answer, explanation, usage = utils.call_llm_tagging("sys", "user")
            self.assertIsNone(best_answer, f"empty reply {empty!r} must be a failure")
            self.assertTrue(explanation)

    def test_successful_reply_still_parses(self):
        fake = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: it is"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            best_answer, explanation, usage = utils.call_llm_tagging("sys", "user")
        self.assertEqual(best_answer, "YES")
        self.assertEqual(explanation, "it is")


# ─── 2. the loop: failed cells stay empty, dependents stay empty ─────────────

class TaggingLoopFailureTests(FailureTestBase):

    def test_all_calls_fail_no_cell_has_a_value_and_no_error_string(self):
        csv_path = self.write_source_csv(n_rows=3)
        config_path, defs = self.write_config_csv([
            {"OutputColumn": "verdict", "PromptTemplate": "classify {name}"},
        ])
        fake = _FakeClient(_fail("Connection refused"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            ps = self.run_tagger(csv_path, config_path, defs, input_columns=["name"])

        df = pd.read_csv(self.tagged_path_for(csv_path))
        for value in df["verdict"]:
            self.assertTrue(pd.isna(value) or str(value).strip() == "",
                            f"failed cell must stay empty, got {value!r}")
        with open(self.tagged_path_for(csv_path), encoding="utf-8") as f:
            self.assertNotIn("ERROR", f.read(), "no ERROR string may be stored anywhere")

        # Failures are not counted in the live analytics, and failed calls are
        # not recorded in stats.csv.
        self.assertEqual(ps.get("failed_cells", 0), 3)
        self.assertEqual(ps["column_stats"], {}, "failures must not enter live analytics")
        self.assertFalse(os.path.exists(utils.STATS_CSV),
                         "failed calls must not be passed to record_stat")

    def test_one_column_fails_dependents_empty_independents_filled(self):
        # A fails on every row; B depends on A as its condition field (with a
        # DefaultValue that must NOT leak into the cell); C is independent
        # (explicit input context that does not include A).
        csv_path = self.write_source_csv(n_rows=2)
        config_path, defs = self.write_config_csv([
            {"OutputColumn": "A", "PromptTemplate": "TASK_A: classify {name}",
             "ConditionField": "", "ConditionOp": "==", "ConditionValue": "",
             "DefaultValue": "", "InputColumns": ""},
            {"OutputColumn": "B", "PromptTemplate": "TASK_B: judge",
             "ConditionField": "A", "ConditionOp": "==", "ConditionValue": "yes",
             "DefaultValue": "N/A", "InputColumns": ""},
            {"OutputColumn": "C", "PromptTemplate": "TASK_C: label",
             "ConditionField": "", "ConditionOp": "==", "ConditionValue": "",
             "DefaultValue": "", "InputColumns": "name"},
        ])
        fake = _FakeClient(_fail_when("TASK_A"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            ps = self.run_tagger(csv_path, config_path, defs, input_columns=["name"])

        df = pd.read_csv(self.tagged_path_for(csv_path))
        for value in df["A"]:
            self.assertTrue(pd.isna(value) or str(value).strip() == "",
                            f"A (the failed column) must stay empty, got {value!r}")
        for value in df["B"]:
            self.assertTrue(pd.isna(value) or str(value).strip() == "",
                            f"B (depends on A as condition field) must stay empty, "
                            f"not get the default value, got {value!r}")
        for value in df["C"]:
            self.assertEqual(str(value).strip(), "YES",
                             f"C (independent) must be filled, got {value!r}")

        # B was never called; A and C were attempted once per row.
        self.assertFalse(any("TASK_B" in p for p in fake.prompts),
                         "a dependent column must not be called at all")
        self.assertEqual(sum("TASK_A" in p for p in fake.prompts), 2)
        self.assertEqual(sum("TASK_C" in p for p in fake.prompts), 2)

        # The failed column's explanation records the failure.
        self.assertTrue(df["A_exp"].astype(str).str.startswith("FAILED").all())

        # Live analytics only saw C's real answers.
        self.assertEqual(set(ps["column_stats"].keys()), {"C"})

    def test_five_consecutive_failures_stop_the_run(self):
        csv_path = self.write_source_csv(n_rows=20)
        config_path, defs = self.write_config_csv([
            {"OutputColumn": "verdict", "PromptTemplate": "classify {name}"},
        ])
        fake = _FakeClient(_fail("Connection refused"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            ps = self.run_tagger(csv_path, config_path, defs, input_columns=["name"])

        self.assertEqual(len(fake.completions.calls), 5,
                         "exactly five failed calls, then the run must stop")
        self.assertTrue(str(ps["status"]).startswith("error: model server not answering"),
                        f"status must report the stop reason, got {ps['status']!r}")
        self.assertIn("Connection refused", str(ps["status"]))
        self.assertEqual(ps["done"], 5)
        self.assertEqual(ps.get("failed_cells", 0), 5)

        with open(self.tagged_path_for(csv_path), encoding="utf-8") as f:
            self.assertNotIn("ERROR", f.read())


# ─── 3. resume / restart keeps finished work ─────────────────────────────────

class ResumeAndRetryTests(FailureTestBase):

    def test_retry_fills_only_the_gaps_and_does_not_recall_finished_cells(self):
        csv_path = self.write_source_csv(n_rows=3)
        config_path, defs = self.write_config_csv([
            {"OutputColumn": "verdict", "PromptTemplate": "classify {name}"},
        ])

        # First run: only the very first call fails (row 0), the rest answer.
        first = _FakeClient(_fail_when("item-0"))
        with mock.patch.object(utils, "get_llm_client", return_value=(first, "test-model")):
            ps = self.run_tagger(csv_path, config_path, defs, session_key="s-first",
                                 input_columns=["name"])
        self.assertEqual(ps["status"], "finished")
        df = pd.read_csv(self.tagged_path_for(csv_path))
        self.assertTrue(df["verdict"].iloc[0] is None or pd.isna(df["verdict"].iloc[0])
                        or str(df["verdict"].iloc[0]).strip() == "",
                        "row 0 failed, so its cell must be empty")
        self.assertEqual(str(df["verdict"].iloc[1]).strip(), "YES")

        # Second run (the "Retry failed" path): start_row=0 against the
        # existing tagged file. Only the empty cell may be re-called.
        second = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: ok"))
        with mock.patch.object(utils, "get_llm_client", return_value=(second, "test-model")):
            ps = self.run_tagger(csv_path, config_path, defs, session_key="s-second",
                                 input_columns=["name"], start_row=0)
        self.assertEqual(len(second.completions.calls), 1,
                         "retry must call the model only for the empty cell")
        df = pd.read_csv(self.tagged_path_for(csv_path))
        self.assertEqual(str(df["verdict"].iloc[0]).strip(), "YES",
                         "the gap must be filled by the retry")
        self.assertEqual(len(df), 3)

    def test_restart_after_first_row_failure_keeps_the_other_rows(self):
        """The brief's scenario end-to-end over HTTP: row 0 fails, the rest are
        done; a process restart (in-memory PROGRESS_STATUS gone) must not make
        the restart re-read the original file and re-call the finished rows."""
        csv_path = self.write_source_csv(n_rows=3)
        config_path, _defs = self.write_config_csv([
            {"OutputColumn": "verdict", "PromptTemplate": "classify {name}"},
        ])

        # Upload + define columns, exactly like the browser flow.
        with open(csv_path, "rb") as f:
            r = self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self.assertEqual(r.status_code, 302)
        r = self.client.post(reverse("define_columns"), {
            "input_columns": ["name"],
            "output_column": ["verdict"],
            "prompt_template": ["classify {name}"],
        })
        self.assertEqual(r.status_code, 302)

        # The uploaded project lives under media/<project_id>/ — that is the
        # path the run actually works on.
        csv_path = self.client.session["csv_filepath"]

        # Run 1: only the first call fails.
        first = _FakeClient(_fail_when("item-0"))
        with mock.patch.object(utils, "get_llm_client", return_value=(first, "test-model")):
            before = self.other_thread_idents()
            self.client.get(reverse("tagging"))
            session_key = self.client.session["tagging_session_key"]
            ps = self.wait_for_run(session_key, before=before)
        self.assertEqual(ps["status"], "finished")
        self.assertEqual(ps.get("failed_cells", 0), 1)

        # The progress endpoint reports the failure.
        data = self.client.get(reverse("tagging_progress")).json()
        self.assertEqual(data["failed_cells"], 1)

        tagged = self.tagged_path_for(csv_path)
        self.assertTrue(os.path.exists(tagged))
        df = pd.read_csv(tagged)
        self.assertEqual(str(df["verdict"].iloc[1]).strip(), "YES")
        self.assertEqual(str(df["verdict"].iloc[2]).strip(), "YES")

        # Process restart: the in-memory run state is gone; the session key is
        # stale. Re-opening the tagging page starts a fresh run.
        utils.PROGRESS_STATUS.clear()
        second = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: ok"))
        with mock.patch.object(utils, "get_llm_client", return_value=(second, "test-model")):
            before = self.other_thread_idents()
            self.client.get(reverse("tagging"))
            session_key2 = self.client.session["tagging_session_key"]
            ps2 = self.wait_for_run(session_key2, before=before)
        self.assertEqual(ps2["status"], "finished")
        self.assertEqual(len(second.completions.calls), 1,
                         "the restart must call the model only for the empty row 0")

        df = pd.read_csv(tagged)
        self.assertEqual(str(df["verdict"].iloc[0]).strip(), "YES",
                         "the gap must be filled and the finished rows kept")
        self.assertEqual(len(df), 3)

    def test_retry_failed_view_fills_only_the_empty_cells(self):
        csv_path = self.write_source_csv(n_rows=3)
        config_path, _defs = self.write_config_csv([
            {"OutputColumn": "verdict", "PromptTemplate": "classify {name}"},
        ])
        with open(csv_path, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self.client.post(reverse("define_columns"), {
            "input_columns": ["name"],
            "output_column": ["verdict"],
            "prompt_template": ["classify {name}"],
        })
        # The uploaded project lives under media/<project_id>/.
        csv_path = self.client.session["csv_filepath"]

        # Run 1: rows 1 and 2 fail, row 0 answers (so there is a gap in the
        # middle, which only per-cell gap-filling can handle).
        first = _FakeClient(_fail_when_n_fail_middle())
        with mock.patch.object(utils, "get_llm_client", return_value=(first, "test-model")):
            before = self.other_thread_idents()
            self.client.get(reverse("tagging"))
            ps = self.wait_for_run(self.client.session["tagging_session_key"], before=before)
        self.assertEqual(ps["status"], "finished")
        self.assertEqual(ps.get("failed_cells", 0), 2)

        tagged = self.tagged_path_for(csv_path)
        df = pd.read_csv(tagged)
        self.assertEqual(str(df["verdict"].iloc[0]).strip(), "YES")

        # The results page shows the failed count and the Retry failed button.
        r = self.client.get(reverse("results"))
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertIn("retry-failed-btn", body)
        self.assertIn("failed", body.lower())

        # POST Retry failed with a now-healthy client: only the empty cells are
        # called again.
        second = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: ok"))
        with mock.patch.object(utils, "get_llm_client", return_value=(second, "test-model")):
            before = self.other_thread_idents()
            r = self.client.post(reverse("retry_failed"))
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["success"])
            ps2 = self.wait_for_run(self.client.session["tagging_session_key"], before=before)
        self.assertEqual(ps2["status"], "finished")
        self.assertEqual(len(second.completions.calls), 2,
                         "retry must call the model only for the empty cells")
        df = pd.read_csv(tagged)
        self.assertTrue((df["verdict"].astype(str).str.strip() == "YES").all())


if __name__ == "__main__":
    unittest.main()
