"""
T03 — opening a page starts nothing; the live log keeps going; the badge.

  * Stop, then clicking "Tagging", silently started the run again: a GET
    created the thread.
  * The live log stopped at 100 entries: the cursor indexed the held entries,
    not all entries of the run.
  * A healthy run showed a red badge on Home: its status text is
    "Processing row i/N", which the page did not know.

Threads are faked except where a run has to happen, so no test here reaches a
model server.
"""
from unittest import mock

import pandas as pd
from django.core.cache import cache
from django.urls import reverse

from . import utils
from . import views
from .test_failures import FailureTestBase, _FakeClient, _ok_answer


class RunControlBase(FailureTestBase):

    def upload_and_define(self, n_rows=3, name="source.csv"):
        csv_path = self._media_path(name)
        pd.DataFrame({"name": [f"item-{i}" for i in range(n_rows)]}).to_csv(csv_path, index=False)
        with open(csv_path, "rb") as f:
            self.client.post(reverse("upload_file"), {"csv_file": f, "mode": "text"})
        self._define(["name"], ["verdict"], ["classify {name}"])
        return self.client.session["project_id"]

    def write_tagged(self, filled, total):
        """The tagged file of a run that got through `filled` rows."""
        csv_path = self.client.session["csv_filepath"]
        pd.DataFrame({
            "name": [f"item-{i}" for i in range(total)],
            "verdict": ["YES"] * filled + [""] * (total - filled),
            "verdict_exp": ["ok"] * filled + [""] * (total - filled),
        }).to_csv(self.tagged_path_for(csv_path), index=False)

    def set_session_key(self, key):
        session = self.client.session
        session["tagging_session_key"] = key
        session.save()

    def open_tagging(self):
        """GET the tagging page, asserting that it starts nothing."""
        with mock.patch.object(views.threading, "Thread") as thread:
            response = self.client.get(reverse("tagging"))
        thread.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'action="{reverse("start_tagging")}"')
        return response


class OpeningThePageStartsNothingTests(RunControlBase):

    def test_a_project_that_never_ran(self):
        self.upload_and_define()
        response = self.open_tagging()
        self.assertContains(response, "Not started: 3 rows")
        self.assertContains(response, 'var hasRun = "0"')
        self.assertEqual(utils.PROGRESS_STATUS, {})

    def test_a_stopped_run_stays_stopped(self):
        project_id = self.upload_and_define()
        self.write_tagged(filled=1, total=3)
        stopped = utils.new_run_progress(project_id, done=1, total=3)
        stopped["status"] = "cancelled"
        utils.PROGRESS_STATUS["stopped-run"] = stopped
        self.set_session_key("stopped-run")

        response = self.open_tagging()

        self.assertContains(response, "Stopped at row 1 of 3")
        self.assertEqual(list(utils.PROGRESS_STATUS), ["stopped-run"])

    def test_a_stale_session_key_after_a_restart(self):
        project_id = self.upload_and_define(n_rows=60)
        self.write_tagged(filled=6, total=60)
        # What a killed process leaves behind: the registry says running.
        utils.update_project(project_id, status="running", session_key="gone")
        self.set_session_key("gone")

        response = self.open_tagging()

        self.assertContains(response, "Stopped at row 6 of 60")
        self.assertContains(response, 'var hasRun = "0"')
        self.assertNotIn("tagging_session_key", self.client.session)

    def test_a_live_run_is_watched_not_restarted(self):
        project_id = self.upload_and_define()
        utils.PROGRESS_STATUS["live-run"] = utils.new_run_progress(project_id, total=3)
        response = self.open_tagging()
        self.assertContains(response, 'var isLive = "1"')
        self.assertEqual(self.client.session["tagging_session_key"], "live-run")


    def test_an_ended_run_stops_counting_time(self):
        project_id = self.upload_and_define()
        run = utils.new_run_progress(project_id, done=1, total=3)
        run.update(status="cancelled", start_time=1000.0, last_update=1007.0)
        utils.PROGRESS_STATUS["stopped-run"] = run
        self.set_session_key("stopped-run")

        data = self.client.get(reverse("tagging_progress")).json()

        self.assertEqual(data["elapsed"], 7.0)
        self.assertIsNone(data["remaining"])


class OnlyPostStartsTests(RunControlBase):

    def test_saving_the_columns_starts(self):
        self.upload_and_define()
        with mock.patch.object(views.threading, "Thread") as thread:
            response = self.client.post(reverse("define_columns"), {
                "input_columns": ["name"], "output_column": ["verdict"],
                "prompt_template": ["classify {name}"],
            })
        self.assertEqual(response["Location"], reverse("tagging"))
        thread.return_value.start.assert_called_once_with()

    def test_start_resumes_at_the_first_unfinished_row(self):
        self.upload_and_define()
        self.write_tagged(filled=2, total=3)
        with mock.patch.object(views.threading, "Thread") as thread:
            self._start()
        thread.return_value.start.assert_called_once_with()
        self.assertEqual(thread.call_args.kwargs["kwargs"]["start_row"], 2)

    def test_start_by_get_does_nothing(self):
        self.upload_and_define()
        with mock.patch.object(views.threading, "Thread") as thread:
            response = self.client.get(reverse("start_tagging"))
        thread.assert_not_called()
        self.assertEqual(response["Location"], reverse("tagging"))


class ResultsFollowTheProjectTests(RunControlBase):
    """A stale session key must not show another project's results."""

    def test_results_of_the_opened_project_not_of_the_cached_key(self):
        first = self.upload_and_define(name="first.csv")
        self.write_tagged(filled=3, total=3)
        other = self._media_path("other_tagged.csv")
        pd.DataFrame({"somebody_elses": ["x"]}).to_csv(other, index=False)
        self.upload_and_define(name="second.csv")
        self.set_session_key("second-run")
        cache.set("tagged_file_second-run", other)

        self.client.get(reverse("project_open", args=[first]) + "?action=edit")
        response = self.client.get(reverse("results"))

        self.assertIn("verdict", response.context["table_columns"])
        self.assertNotIn("somebody_elses", response.context["table_columns"])


class LiveLogCursorTests(RunControlBase):

    def test_the_cursor_keeps_counting_past_the_entries_held(self):
        csv_path = self.write_source_csv(n_rows=150)
        config_path, outputs = self.write_config_csv(
            [{"OutputColumn": "a", "PromptTemplate": "A?"}])
        with mock.patch.object(utils, "get_llm_client",
                               return_value=(_FakeClient(_ok_answer()), "m")):
            self.run_tagger(csv_path, config_path, outputs, session_key="long")
        self.set_session_key("long")

        def progress(since):
            data = self.client.get(reverse("tagging_progress") + f"?since={since}").json()
            return data["log_total"], [entry["row_index"] for entry in data["logs"]]

        self.assertEqual(progress(0), (150, list(range(50, 150))))  # the last 100 are held
        self.assertEqual(progress(120), (150, list(range(120, 150))))
        self.assertEqual(progress(150), (150, []))


class HomeBadgeTests(RunControlBase):

    # status held by this process -> badge
    LIVE = [
        ("running", "running"),
        ("Processing row 2/3", "running"),
        ("stopping", "running"),
        ("paused", "paused"),
        ("finished", "finished"),
        ("cancelled", "stopped"),
        ("error: model server not answering: x", "error"),
    ]
    # status only in the registry, with no run in this process -> badge
    STORED = [
        ("idle", "idle"),
        ("finished", "finished"),
        ("cancelled", "stopped"),
        ("error", "error"),
        ("running", "stopped"),
        ("paused", "stopped"),
        ("stopping", "stopped"),
    ]

    def badge(self):
        response = self.client.get(reverse("home"))
        (project,) = response.context["projects"]
        return project["badge"], response.content.decode()

    def test_a_status_held_by_this_process(self):
        project_id = self.upload_and_define()
        for status, expected in self.LIVE:
            with self.subTest(status=status):
                run = utils.new_run_progress(project_id, total=3)
                run["status"] = status
                utils.PROGRESS_STATUS.clear()
                utils.PROGRESS_STATUS["run"] = run
                utils.update_project(project_id, session_key="run")
                self.assertEqual(self.badge()[0], expected)

    def test_a_status_left_in_the_registry(self):
        project_id = self.upload_and_define()
        for status, expected in self.STORED:
            with self.subTest(status=status):
                utils.update_project(project_id, status=status, session_key="gone")
                self.assertEqual(self.badge()[0], expected)

    def test_a_working_run_is_shown_running_and_the_page_reloads(self):
        project_id = self.upload_and_define()
        run = utils.new_run_progress(project_id, total=3)
        run["status"] = "Processing row 1/3"
        utils.PROGRESS_STATUS["run"] = run
        _, page = self.badge()
        self.assertIn("> Running", page)
        self.assertIn("hasRunning = true", page)
        self.assertNotIn("bg-red-100", page)

        run["status"] = "finished"
        _, page = self.badge()
        self.assertNotIn("hasRunning = true", page)
