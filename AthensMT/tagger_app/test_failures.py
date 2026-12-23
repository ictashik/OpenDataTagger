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
from . import views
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

    def _define(self, input_columns, output_column, prompt_template):
        """POST the Define Columns form the way the browser does."""
        return self._save_layout({
            "input_columns": input_columns,
            "output_column": output_column,
            "prompt_template": prompt_template,
        })

    def _save_layout(self, fields):
        """Saving the layout also starts a run. Hold that one back, so each
        test starts its run itself, under its own model client."""
        with mock.patch.object(views.threading, "Thread"):
            response = self.client.post(reverse("define_columns"), fields)
        utils.PROGRESS_STATUS.clear()
        return response

    def _start(self):
        """The Start / Resume button."""
        response = self.client.post(reverse("start_tagging"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("tagging"),
                         "the run must start, not redirect elsewhere")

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
        r = self._save_layout({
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
            self._start()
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
        # stale. Start / Resume begins a fresh run.
        utils.PROGRESS_STATUS.clear()
        second = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: ok"))
        with mock.patch.object(utils, "get_llm_client", return_value=(second, "test-model")):
            before = self.other_thread_idents()
            self._start()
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
        self._save_layout({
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
            self._start()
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


# ─── Review finding 1: the tagged file is read back with keep_default_na=False ─

class TaggedFileReadBackTests(FailureTestBase):
    """Review finding 1: pandas' default missing-value strings — 'N/A' (what
    v1 writes when a condition is false), 'None', 'NA', 'null', 'nan' — must
    read back as answers, not blanks, wherever the TAGGED file is read. A cell
    counts as failed only when it is empty AND its <col>_exp starts with
    FAILED:."""

    def _two_tag_setup(self):
        """4-row source; 'verdict' answered with the NA-string gauntlet, 'note'
        conditioned on verdict==yes with DefaultValue 'N/A' (the v1 condition-
        false default)."""
        csv_path = self.write_source_csv(n_rows=4)
        config_path, defs = self.write_config_csv([
            {"OutputColumn": "verdict", "PromptTemplate": "TASK_VERDICT: classify {name}",
             "ConditionField": "", "ConditionOp": "==", "ConditionValue": "",
             "DefaultValue": "", "InputColumns": ""},
            {"OutputColumn": "note", "PromptTemplate": "TASK_NOTE: explain",
             "ConditionField": "verdict", "ConditionOp": "==", "ConditionValue": "yes",
             "DefaultValue": "N/A", "InputColumns": ""},
        ])
        return csv_path, config_path, defs

    @staticmethod
    def _verdict_script():
        verdict_answers = {"item-0": "YES", "item-1": "NO", "item-2": "None", "item-3": "nan"}

        def script(n, kwargs):
            prompt = kwargs["messages"][1]["content"]
            if "TASK_NOTE" in prompt:
                return _resp("Best Answer: null\nExplanation: because")
            for item, answer in verdict_answers.items():
                if item in prompt:
                    return _resp(f"Best Answer: {answer}\nExplanation: because")
            return _resp("Best Answer: YES\nExplanation: because")
        return script

    def test_na_string_answers_are_not_blank_on_retry_or_resume(self):
        csv_path, config_path, defs = self._two_tag_setup()

        fake = _FakeClient(self._verdict_script())
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            ps = self.run_tagger(csv_path, config_path, defs, input_columns=["name"])
        self.assertEqual(ps["status"], "finished")
        self.assertEqual(ps.get("failed_cells", 0), 0)

        # Every written cell is a value — none may read back as blank: the
        # resume point must be "all done", not the first NA-string row.
        self.assertEqual(utils.infer_resume_row(csv_path, defs), 4)

        # A retry therefore calls the model zero times.
        second = _FakeClient(_ok_answer("Best Answer: RETRIED\nExplanation: x"))
        with mock.patch.object(utils, "get_llm_client", return_value=(second, "test-model")):
            ps2 = self.run_tagger(csv_path, config_path, defs, session_key="s-second",
                                  input_columns=["name"], start_row=0)
        self.assertEqual(ps2["status"], "finished")
        self.assertEqual(len(second.completions.calls), 0,
                         "NA-string answers ('None', 'null', 'N/A') must not be "
                         "re-called as if they were blank cells")

    def test_results_page_does_not_report_na_strings_as_failed(self):
        """The reviewer's exact symptom: the results page reported N/A/None
        answers as failed cells, and Retry re-called the model."""
        csv_path = self.write_source_csv(n_rows=4)
        with open(csv_path, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self._save_layout({
            "input_columns": ["name"],
            "output_column": ["verdict", "note"],
            "prompt_template": ["TASK_VERDICT: classify {name}", "TASK_NOTE: explain"],
            "condition_field": ["", "verdict"],
            "condition_op": ["==", "=="],
            "condition_value": ["", "yes"],
            "default_value": ["", "N/A"],
        })
        csv_path = self.client.session["csv_filepath"]  # the uploaded copy

        fake = _FakeClient(self._verdict_script())
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            before = self.other_thread_idents()
            self._start()
            ps = self.wait_for_run(self.client.session["tagging_session_key"], before=before)
        self.assertEqual(ps["status"], "finished")
        self.assertEqual(ps.get("failed_cells", 0), 0)

        # The results page must show no failed-cell banner: every answer here
        # ('N/A', 'None', 'null', 'nan') is a value, not a failure.
        r = self.client.get(reverse("results"))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("failed (left empty)", r.content.decode(),
                         "NA-string answers must not be reported as failed cells")

        # Retry therefore starts a run that calls the model zero times.
        second = _FakeClient(_ok_answer("Best Answer: RETRIED\nExplanation: x"))
        with mock.patch.object(utils, "get_llm_client", return_value=(second, "test-model")):
            before = self.other_thread_idents()
            r = self.client.post(reverse("retry_failed"))
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["success"])
            ps2 = self.wait_for_run(self.client.session["tagging_session_key"], before=before)
        self.assertEqual(ps2["status"], "finished")
        self.assertEqual(len(second.completions.calls), 0,
                         "retry must not re-call cells that already hold a value")

    def test_failed_count_requires_failed_explanation(self):
        """Review finding 1: a cell is failed only when it is empty AND its
        <col>_exp starts with FAILED: — an empty cell whose explanation does
        not say FAILED: is not a failed cell."""
        config_path, _defs = self.write_config_csv([
            {"OutputColumn": "verdict", "PromptTemplate": "TASK: x"},
        ])
        df = pd.DataFrame({
            "verdict":      ["", "N/A", ""],
            "verdict_exp": ["FAILED: connection refused", "", "Condition not met"],
        })
        self.assertEqual(views._count_empty_output_cells(df, config_path), 1)


# ─── Review finding 2: a retried cell gets the prompt of the run it repairs ───

class RetryPromptMatchesFirstRunTests(FailureTestBase):
    """Review finding 2: the gap-fill `continue` for a finished cell also
    skipped filling generated/generated_detail, so a retried cell got a
    different prompt from the run it repairs (the reviewer saw first-run
    prompt `note: x`, `a: A1` vs retry `note: x` only), and the
    send-context block for a condition column was lost the same way."""

    def test_retry_prompt_matches_the_first_run_prompt(self):
        csv_path = self.write_source_csv(n_rows=1)
        config_path, defs = self.write_config_csv([
            {"OutputColumn": "a", "PromptTemplate": "TASK_A: classify {name}",
             "ConditionField": "", "ConditionOp": "==", "ConditionValue": "",
             "DefaultValue": "", "InputColumns": "", "SendContext": ""},
            {"OutputColumn": "b", "PromptTemplate": "TASK_B: judge {a} for {name}",
             "ConditionField": "a", "ConditionOp": "==", "ConditionValue": "yes",
             "DefaultValue": "N/A", "InputColumns": "", "SendContext": "1"},
        ])

        # Run 1: 'a' answers; 'b's call fails (b consumes 'a' as its
        # condition field and asks for its context via SendContext).
        first = _FakeClient(_fail_when("TASK_B"))
        with mock.patch.object(utils, "get_llm_client", return_value=(first, "test-model")):
            ps = self.run_tagger(csv_path, config_path, defs, session_key="s-first",
                                 input_columns=["name"])
        self.assertEqual(ps["status"], "finished")
        self.assertEqual(len(first.completions.calls), 2)
        first_b_prompt = first.prompts[1]

        # Run 2 (the "Retry failed" path): 'a' is finished (gap-fill skip),
        # 'b' is re-called. The reviewer's requirement, in their words:
        # compare the retry prompt with the first-run prompt — they must
        # match.
        second = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: ok"))
        with mock.patch.object(utils, "get_llm_client", return_value=(second, "test-model")):
            ps2 = self.run_tagger(csv_path, config_path, defs, session_key="s-second",
                                  input_columns=["name"], start_row=0)
        self.assertEqual(ps2["status"], "finished")
        self.assertEqual(len(second.completions.calls), 1,
                         "retry must call the model once, for the failed column")
        self.assertEqual(second.prompts[0], first_b_prompt,
                         "a retried cell must get the same prompt the run it "
                         "repairs would have sent")


# ─── Review finding 3: no second run while one is live for the project ───────

class RetryWhileLiveRefusedTests(FailureTestBase):
    """Review finding 3: nothing checked for a run already in progress, and
    the results page offers Retry during one (reviewer: 5 rows, Retry
    pressed mid-run → 8 model calls). A retry must be refused while ANY
    live run belongs to this project — matched by project_id across
    PROGRESS_STATUS, not by this browser's session key."""

    def _setup_project(self):
        csv_path = self.write_source_csv(n_rows=3)
        with open(csv_path, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self._save_layout({
            "input_columns": ["name"],
            "output_column": ["verdict"],
            "prompt_template": ["classify {name}"],
        })
        return self.client.session["project_id"]

    def _live_entry(self, project_id, status="running"):
        return {"done": 0, "total": 3, "status": status, "tagged_file": "",
                "start_time": time.time(), "last_update": time.time(),
                "live_logs": [], "column_stats": {}, "project_id": project_id,
                "prompt_tokens": 0, "completion_tokens": 0, "llm_time_sec": 0.0,
                "failed_cells": 0}

    def test_retry_refused_while_a_run_is_live_for_the_project(self):
        pid = self._setup_project()
        utils.PROGRESS_STATUS["live-run"] = self._live_entry(pid, "running")
        fake = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: x"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            r = self.client.post(reverse("retry_failed"))
        self.assertEqual(r.status_code, 409)
        self.assertFalse(r.json()["success"])
        self.assertIn("already", r.json()["error"].lower(),
                      "the refusal must carry a clear message")
        time.sleep(0.3)
        self.assertEqual(len(fake.completions.calls), 0,
                         "a refused retry must cause no model calls")
        self.assertEqual(list(utils.PROGRESS_STATUS), ["live-run"],
                         "a refused retry must not register a new run")

    def test_retry_not_refused_by_a_live_run_of_another_project(self):
        pid = self._setup_project()
        utils.PROGRESS_STATUS["other-run"] = self._live_entry("some-other-project", "running")
        fake = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: x"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            before = self.other_thread_idents()
            r = self.client.post(reverse("retry_failed"))
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["success"])
            ps = self.wait_for_run(self.client.session["tagging_session_key"], before=before)
        self.assertEqual(ps["status"], "finished")
        self.assertEqual(len(fake.completions.calls), 3,
                         "the retry runs normally when the live run belongs to another project")

    def test_retry_allowed_when_the_previous_run_ended_in_error(self):
        pid = self._setup_project()
        utils.PROGRESS_STATUS["dead-run"] = self._live_entry(pid, "error: model server not answering: x")
        fake = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: x"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            before = self.other_thread_idents()
            r = self.client.post(reverse("retry_failed"))
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["success"])
            ps = self.wait_for_run(self.client.session["tagging_session_key"], before=before)
        self.assertEqual(ps["status"], "finished")
        self.assertEqual(len(fake.completions.calls), 3)


# ─── Review finding 4: input columns are saved with the project ──────────────

class InputColumnsPersistenceTests(FailureTestBase):
    """Review finding 4: the input columns come from the browser session,
    which project_open_view does not restore — reopen project A after
    defining project B and Retry sends B's columns (an empty prompt), or
    every column when the session is empty. The columns are now saved with
    the project when they are saved, and the runs use the saved value."""

    def test_retry_after_reopen_uses_the_saved_input_columns(self):
        # Project A: input column 'name'; run it with gaps in rows 1 and 2.
        a_csv = self.write_source_csv(n_rows=3, name_col="name")
        with open(a_csv, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self._define(["name"], ["verdict"], ["classify {name}"])
        a_pid = self.client.session["project_id"]

        first = _FakeClient(_fail_when_n_fail_middle())
        with mock.patch.object(utils, "get_llm_client", return_value=(first, "test-model")):
            before = self.other_thread_idents()
            self._start()
            ps = self.wait_for_run(self.client.session["tagging_session_key"], before=before)
        self.assertEqual(ps["status"], "finished")

        # Project B: different column names — defining its columns leaves the
        # session's input_columns pointing at B's.
        b_csv = self._media_path("b.csv")
        pd.DataFrame({"label": ["x"], "score": [1]}).to_csv(b_csv, index=False)
        with open(b_csv, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self._define(["label"], ["b_out"], ["judge {label}"])
        self.assertNotEqual(self.client.session["project_id"], a_pid)
        self.assertEqual(self.client.session["input_columns"], ["label"])

        # Re-open project A: the session still carries B's input columns.
        self.client.get(reverse("project_open", args=[a_pid]))
        self.assertEqual(self.client.session["project_id"], a_pid)
        self.assertEqual(self.client.session["input_columns"], ["label"],
                         "precondition: project_open_view does not restore them")

        # Press Retry: the run must use A's saved input columns, not the
        # session's.
        second = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: ok"))
        with mock.patch.object(utils, "get_llm_client", return_value=(second, "test-model")):
            before = self.other_thread_idents()
            r = self.client.post(reverse("retry_failed"))
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["success"])
            ps2 = self.wait_for_run(self.client.session["tagging_session_key"], before=before)
        self.assertEqual(ps2["status"], "finished")
        self.assertEqual(len(second.completions.calls), 2, "only the two gaps are retried")
        for prompt in second.prompts:
            self.assertIn("name: item-", prompt,
                          "the retry prompt must carry project A's input columns")
            self.assertNotIn("label", prompt)

    def test_retry_refused_when_input_columns_unknown(self):
        # The "never saved" state: a project whose registry row predates the
        # input_columns column (it reads back as ''). Ruling: '' keeps the
        # current behaviour — refuse rather than guess. ("Saved, none
        # selected" is a different state — see
        # SavedEmptyInputColumnsRunAllTests.)
        csv_path = self.write_source_csv(n_rows=1)
        config_path, _defs = self.write_config_csv([
            {"OutputColumn": "verdict", "PromptTemplate": "classify {name}"},
        ])
        with open(csv_path, "rb") as f, open(config_path, "rb") as cf:
            self.client.post(reverse("upload_file"),
                             {"csv_file": f, "config_file": cf, "mode": "text"})
        fake = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: x"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            r = self.client.post(reverse("retry_failed"))
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.json()["success"])
        self.assertIn("input columns", r.json()["error"].lower())
        time.sleep(0.3)
        self.assertEqual(len(fake.completions.calls), 0,
                         "a refused retry must cause no model calls")

    def test_tagging_view_refuses_when_input_columns_unknown(self):
        # Same "never saved" state: opening Tagging guides back to Define
        # Columns instead of starting a run with guessed columns.
        csv_path = self.write_source_csv(n_rows=1)
        with open(csv_path, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        fake = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: x"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            r = self.client.get(reverse("tagging"))
            started = self.client.post(reverse("start_tagging"))
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("define_columns"), r["Location"])
        self.assertIn(reverse("define_columns"), started["Location"])
        time.sleep(0.3)
        self.assertEqual(len(fake.completions.calls), 0,
                         "the unknown state must not start a run")


# ─── Review finding 5: the dependency semantics ruling ────────────────────────

class FailedDependencyRulingTests(FailureTestBase):
    """Review finding 5 — the ruling, in the reviewer's words: "a column with
    no InputColumns receives the earlier answers in its prompt, so it does
    depend on them. Leave it empty. Otherwise it is answered without a failed
    column and never redone. Independent means: no context, or explicit
    columns and a condition that do not name the failed one." """

    def test_fallthrough_column_left_empty_when_earlier_column_failed(self):
        csv_path = self.write_source_csv(n_rows=2)
        config_path, defs = self.write_config_csv([
            # A fails on every row (the mocked script raises on TASK_A).
            {"OutputColumn": "A", "PromptTemplate": "TASK_A: classify {name}",
             "ConditionField": "", "ConditionOp": "==", "ConditionValue": "",
             "DefaultValue": "", "InputColumns": ""},
            # B: no InputColumns — the full-context fall-through gives its
            # prompt every earlier generated column, so it depends on A and
            # must stay empty (never be called, never get a default).
            {"OutputColumn": "B", "PromptTemplate": "TASK_B: judge {name}",
             "ConditionField": "", "ConditionOp": "==", "ConditionValue": "",
             "DefaultValue": "N/A", "InputColumns": ""},
            # C: explicit input context that does not name A — independent,
            # filled.
            {"OutputColumn": "C", "PromptTemplate": "TASK_C: label {name}",
             "ConditionField": "", "ConditionOp": "==", "ConditionValue": "",
             "DefaultValue": "", "InputColumns": "name"},
            # D: explicitly no context — independent, filled.
            {"OutputColumn": "D", "PromptTemplate": "TASK_D: tag",
             "ConditionField": "", "ConditionOp": "==", "ConditionValue": "",
             "DefaultValue": "", "InputColumns": utils.NO_CONTEXT_COLUMNS},
        ])
        fake = _FakeClient(_fail_when("TASK_A"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            ps = self.run_tagger(csv_path, config_path, defs, input_columns=["name"])

        df = pd.read_csv(self.tagged_path_for(csv_path))
        for col in ("A", "B"):
            for value in df[col]:
                self.assertTrue(pd.isna(value) or str(value).strip() == "",
                                f"{col} must stay empty, got {value!r}")
        for col in ("C", "D"):
            for value in df[col]:
                self.assertEqual(str(value).strip(), "YES",
                                 f"{col} (independent) must be filled, got {value!r}")

        # B was never called; A, C and D were attempted once per row.
        self.assertFalse(any("TASK_B" in p for p in fake.prompts),
                         "a fall-through column must not be called at all")
        for task in ("TASK_A", "TASK_C", "TASK_D"):
            self.assertEqual(sum(task in p for p in fake.prompts), 2,
                             f"{task} must be attempted once per row")

        # A failed and B was skipped as its dependent — 2 rows each.
        self.assertEqual(ps.get("failed_cells", 0), 4)

    def test_explicit_independent_column_still_filled(self):
        """The other half of the ruling, pinned separately: a column with
        explicit InputColumns (or none) whose condition does not name a failed
        column is independent and is filled even when an earlier column
        failed."""
        csv_path = self.write_source_csv(n_rows=1)
        config_path, defs = self.write_config_csv([
            {"OutputColumn": "A", "PromptTemplate": "TASK_A: classify {name}",
             "ConditionField": "", "ConditionOp": "==", "ConditionValue": "",
             "DefaultValue": "", "InputColumns": ""},
            # B names only 'qty' as input context and conditions on the source
            # column — neither names the failed A, so B is independent.
            {"OutputColumn": "B", "PromptTemplate": "TASK_B: judge {qty}",
             "ConditionField": "name", "ConditionOp": "is_not_empty",
             "ConditionValue": "", "DefaultValue": "", "InputColumns": "qty"},
        ])
        fake = _FakeClient(_fail_when("TASK_A"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            ps = self.run_tagger(csv_path, config_path, defs, input_columns=["name"])

        df = pd.read_csv(self.tagged_path_for(csv_path))
        self.assertTrue(pd.isna(df["A"].iloc[0]) or str(df["A"].iloc[0]).strip() == "",
                        "A (the failed column) stays empty")
        self.assertEqual(str(df["B"].iloc[0]).strip(), "YES",
                         "B (explicit columns, condition does not name A) is filled")
        self.assertTrue(any("TASK_B" in p for p in fake.prompts),
                        "an independent column must be called")


# ─── Review round 2, finding 1: input column NAMES survive the round trip ────

class InputColumnNameFidelityTests(FailureTestBase):
    """Review round-2 finding 1: the input columns were saved comma-joined,
    stripped on the way back, and names that no longer matched were silently
    dropped — all on a first run that is correct on main:
      * header 'id, note' (space after the comma): the column really is
        ' note'; stripping it to 'note' made it match nothing, so only 'id'
        reached the model;
      * column 'Age, years': comma-joining made it unreadable;
      * column '2020' with another project's registry row empty: pandas'
        default read inferred float64 and the name came back '2020.0'.
    They are saved as a JSON list, read back as a string, and never
    stripped."""

    def _upload_and_run(self, csv_path, input_columns):
        """Upload the source, define its columns, run it over HTTP with a
        mocked client; return the recorded user prompts."""
        with open(csv_path, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self._define(input_columns, ["verdict"], ["classify {name}"])
        fake = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: x"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            before = self.other_thread_idents()
            self._start()
            session_key = self.client.session["tagging_session_key"]
            ps = self.wait_for_run(session_key, before=before)
        self.assertEqual(ps["status"], "finished")
        self.assertEqual(ps.get("failed_cells", 0), 0)
        return fake.prompts

    def test_header_with_space_after_comma_reaches_the_model(self):
        # Header 'id, note': pandas keeps the column name ' note' (with its
        # leading space). Selecting BOTH columns on a first run must send
        # both — main does.
        csv_path = self._media_path("spaced.csv")
        pd.DataFrame({"id": [1, 2], " note": ["a", "b"]}).to_csv(csv_path, index=False)
        prompts = self._upload_and_run(csv_path, ["id", " note"])
        self.assertEqual(len(prompts), 2)
        for prompt, note_value in zip(prompts, ("a", "b")):
            self.assertIn("id:", prompt, "the 'id' column must reach the model")
            self.assertIn(f"note: {note_value}", prompt,
                          "the ' note' column must reach the model, space and all")

    def test_column_name_containing_a_comma_reaches_the_model(self):
        # Column 'Age, years': comma-joining made it unreadable, so selecting
        # it on its own sent no row data at all (the reviewer's "Row 1/1:"
        # with no data) — and the answer was stored anyway.
        csv_path = self._media_path("comma.csv")
        pd.DataFrame({"Age, years": [30], "name": ["x"]}).to_csv(csv_path, index=False)
        prompts = self._upload_and_run(csv_path, ["Age, years"])
        self.assertEqual(len(prompts), 1)
        self.assertIn("Age, years: 30", prompts[0],
                      "a column whose name contains a comma must reach the model")

    def test_numeric_column_name_survives_the_registry(self):
        # Column '2020', with another project's registry row empty: the
        # default registry read inferred float64 and the saved name came back
        # '2020.0', matching no column — so it was never sent.
        other_csv = self._media_path("other.csv")
        pd.DataFrame({"label": ["z"]}).to_csv(other_csv, index=False)
        with open(other_csv, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        csv_path = self._media_path("numeric.csv")
        pd.DataFrame({"2020": [2020], "name": ["x"]}).to_csv(csv_path, index=False)
        prompts = self._upload_and_run(csv_path, ["2020"])
        self.assertEqual(len(prompts), 1)
        self.assertIn("2020: 2020", prompts[0],
                      "a numeric-looking column name must survive the registry")


# ─── Review round 2, finding 2: saved-empty means ALL columns ────────────────

class SavedEmptyInputColumnsRunAllTests(FailureTestBase):
    """Review round-2 finding 2: a layout saved with NO input columns runs on
    main with all columns. Ruling: 'never saved' ('') keeps the current
    behaviour (fall back to the session, refuse when that is unknown too —
    pinned by InputColumnsPersistenceTests); 'saved, none selected' ('[]')
    means run with ALL columns, like main."""

    def test_tagging_runs_with_all_columns_when_none_saved(self):
        csv_path = self.write_source_csv(n_rows=1)  # name, qty
        with open(csv_path, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        # Saved with ZERO input columns selected — a choice, not an unknown.
        self._define([], ["verdict"], ["classify {name}"])
        fake = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: x"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            before = self.other_thread_idents()
            self._start()
            session_key = self.client.session["tagging_session_key"]
            ps = self.wait_for_run(session_key, before=before)
        self.assertEqual(ps["status"], "finished")
        self.assertEqual(len(fake.completions.calls), 1)
        for prompt in fake.prompts:
            self.assertIn("name: item-", prompt, "every column must reach the model")
            self.assertIn("qty:", prompt, "every column must reach the model")

    def test_retry_runs_with_all_columns_when_none_saved(self):
        csv_path = self.write_source_csv(n_rows=1)
        with open(csv_path, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self._define([], ["verdict"], ["classify {name}"])
        fake = _FakeClient(_ok_answer("Best Answer: YES\nExplanation: x"))
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "test-model")):
            before = self.other_thread_idents()
            r = self.client.post(reverse("retry_failed"))
            self.assertEqual(r.status_code, 200,
                             "a saved-empty layout must not be refused with 400")
            self.assertTrue(r.json()["success"])
            ps = self.wait_for_run(self.client.session["tagging_session_key"], before=before)
        self.assertEqual(ps["status"], "finished")
        self.assertEqual(len(fake.completions.calls), 1)
        for prompt in fake.prompts:
            self.assertIn("name: item-", prompt, "every column must reach the model")
            self.assertIn("qty:", prompt, "every column must reach the model")


# ─── Second review: the retried run must see what the first run saw ──────────

def _config(*columns):
    """(output, prompt) pairs, or dicts, as tag definitions."""
    return [c if isinstance(c, dict) else {"OutputColumn": c[0], "PromptTemplate": c[1]}
            for c in columns]


class RetryFidelityTests(FailureTestBase):
    """Brief item 7: a retried cell gets the same prompt it would have had in
    the first run. The gap-fill read the whole tagged file back and used it as
    the prompt input, so a retried cell saw the failure notes and the answers
    of later columns, empty source cells changed from 'nan' to '', and
    finished answers such as '007' were rewritten as 7."""

    def _fail_then_retry(self, source, definitions, fail_task, input_columns,
                         answer="Best Answer: YES\nExplanation: because"):
        csv_path = self._media_path("source.csv")
        with open(csv_path, "w") as f:
            f.write(source)
        config_path, outputs = self.write_config_csv(_config(*definitions))

        def first_script(n, kwargs):
            if f"Task: {fail_task}\n" in kwargs["messages"][1]["content"]:
                raise RuntimeError("Connection refused")
            return _resp(answer)

        first = _FakeClient(first_script)
        with mock.patch.object(utils, "get_llm_client", return_value=(first, "m")):
            self.run_tagger(csv_path, config_path, outputs, input_columns=input_columns)
        retry = _FakeClient(_ok_answer(answer))
        with mock.patch.object(utils, "get_llm_client", return_value=(retry, "m")):
            self.run_tagger(csv_path, config_path, outputs, session_key="s-retry",
                            input_columns=input_columns)
        first_prompt = next(p for p in first.prompts if f"Task: {fail_task}\n" in p)
        self.assertEqual(len(retry.prompts), 1)
        tagged = pd.read_csv(self.tagged_path_for(csv_path), dtype=str, keep_default_na=False)
        return first_prompt, retry.prompts[0], tagged

    def test_retry_with_all_columns_does_not_see_later_answers_or_failure_notes(self):
        first, retry, _ = self._fail_then_retry(
            "name,qty\nalpha,1\n",
            [("a", "A?"), {"OutputColumn": "b", "PromptTemplate": "B?", "InputColumns": "name"}],
            "A?", input_columns=[])
        self.assertEqual(retry, first)

    def test_retry_sees_an_empty_source_cell_as_the_first_run_did(self):
        first, retry, _ = self._fail_then_retry(
            "name,qty\nalpha,\n", [("a", "A?")], "A?", input_columns=["name", "qty"])
        self.assertEqual(retry, first)

    def test_retry_leaves_finished_answers_as_written(self):
        first, retry, tagged = self._fail_then_retry(
            "name\nalpha\n", [("a", "A?"), ("b", "B?")], "B?", input_columns=["name"],
            answer="Best Answer: 007\nExplanation: because")
        self.assertEqual(tagged.at[0, "a"], "007")
        self.assertIn("a: 007", retry)

    def test_source_column_named_like_an_output_is_still_tagged(self):
        # A first run must not mistake the uploaded values for its own
        # finished answers: no call made, old values reported as results.
        csv_path = self._media_path("source.csv")
        pd.DataFrame({"name": ["x", "y"], "a": ["OLD", "OLD"]}).to_csv(csv_path, index=False)
        config_path, outputs = self.write_config_csv(_config(("a", "A?")))
        fake = _FakeClient(_ok_answer())
        with mock.patch.object(utils, "get_llm_client", return_value=(fake, "m")):
            self.run_tagger(csv_path, config_path, outputs, input_columns=["name"])
        tagged = pd.read_csv(self.tagged_path_for(csv_path), dtype=str, keep_default_na=False)
        self.assertEqual(len(fake.completions.calls), 2)
        self.assertEqual(list(tagged["a"]), ["YES", "YES"])

    def test_stopped_run_leaves_no_uploaded_values_in_rows_it_never_reached(self):
        csv_path = self._media_path("source.csv")
        pd.DataFrame({"name": [f"n{i}" for i in range(7)], "a": ["OLD"] * 7}
                     ).to_csv(csv_path, index=False)
        config_path, outputs = self.write_config_csv(_config(("a", "A?")))
        with mock.patch.object(utils, "get_llm_client",
                               return_value=(_FakeClient(_fail()), "m")):
            self.run_tagger(csv_path, config_path, outputs, input_columns=["name"])
        tagged = pd.read_csv(self.tagged_path_for(csv_path), dtype=str, keep_default_na=False)
        self.assertEqual(list(tagged["a"]), [""] * 7)
        self.assertEqual(utils.infer_resume_row(csv_path, outputs), 0)


class UnreadableTaggedFileTests(FailureTestBase):

    def test_an_unreadable_tagged_file_is_left_as_it_is(self):
        # A run that dies before it has taken over the earlier answers must
        # not write the source rows over them.
        csv_path = self.write_source_csv(n_rows=2)
        config_path, outputs = self.write_config_csv(_config(("a", "A?")))
        damaged = 'name,qty,a,a_exp\nitem-0,0,YES,kept\nitem-1,1,"unterminated\n'
        with open(self.tagged_path_for(csv_path), "w") as f:
            f.write(damaged)
        utils.PROGRESS_STATUS["s-test"] = utils.new_run_progress(None)
        with mock.patch.object(utils, "get_llm_client",
                               return_value=(_FakeClient(_ok_answer()), "m")):
            status = self.run_tagger(csv_path, config_path, outputs, input_columns=["name"])
        self.assertTrue(status["status"].startswith("error"), status["status"])
        with open(self.tagged_path_for(csv_path)) as f:
            self.assertEqual(f.read(), damaged)


class OneLiveRunPerProjectTests(FailureTestBase):
    """Brief item 7: no second run starts while one is live for the project.
    Only the Retry endpoint checked; the tagging page looked at this
    browser's own session key, so another tab started a second run."""

    def test_another_browser_attaches_to_the_live_run(self):
        csv_path = self.write_source_csv(n_rows=2)
        with open(csv_path, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        layout = {"input_columns": ["name"], "output_column": ["verdict"],
                  "prompt_template": ["classify {name}"]}
        other = Client()
        # The thread is never started, which is also the moment between
        # starting a run and that run reporting its first progress.
        with mock.patch.object(views.threading, "Thread") as thread:
            self.client.post(reverse("define_columns"), layout)
            project_id = self.client.session["project_id"]
            other.get(reverse("project_open", args=[project_id]) + "?action=edit")
            other.post(reverse("define_columns"), layout)
            other.post(reverse("start_tagging"))
            response = other.get(reverse("tagging"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(thread.call_count, 1)
        self.assertEqual(other.session["tagging_session_key"],
                         self.client.session["tagging_session_key"])


class SavedColumnsReachEveryStartTests(FailureTestBase):

    def test_define_columns_prechecks_the_saved_columns(self):
        # Reopening project A after defining project B pre-checked B's
        # columns, so saving A's layout again replaced A's saved columns.
        first = self._media_path("a.csv")
        pd.DataFrame({"name": ["x"], "secret": ["s"]}).to_csv(first, index=False)
        with open(first, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self._define(["name"], ["verdict"], ["classify {name}"])
        project_id = self.client.session["project_id"]
        second = self._media_path("b.csv")
        pd.DataFrame({"secret": ["s"], "name": ["x"]}).to_csv(second, index=False)
        with open(second, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self._define(["secret"], ["verdict"], ["classify {name}"])

        self.client.get(reverse("project_open", args=[project_id]) + "?action=edit")
        response = self.client.get(reverse("define_columns"))

        self.assertEqual(response.context["selected_columns"], ["name"])
        checked = [line for line in response.content.decode().split("<label")
                   if 'class="chip-cb"' in line and "checked" in line]
        self.assertEqual(len(checked), 1)
        self.assertIn('value="name"', checked[0])

    def test_image_test_run_with_no_input_columns_starts(self):
        # The throwaway test project had no saved columns, and an empty
        # session list counts as unknown: Test Run bounced back to Define
        # Columns.
        csv_path = self.write_source_csv(n_rows=2)
        with mock.patch.object(utils, "IMAGE_CONNECTIONS_CSV",
                               self._media_path("image_connections.csv")):
            with open(csv_path, "rb") as f:
                self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "image"})
            with mock.patch.object(views.threading, "Thread") as thread:
                response = self.client.post(reverse("define_columns"), {
                    "output_column": ["picture"], "prompt_template": ["draw {name}"],
                    "test_run": "1",
                })
        self.assertEqual(response["Location"], reverse("tagging"))
        self.assertEqual(thread.call_count, 1)


if __name__ == "__main__":
    unittest.main()
