"""The API's random samples (issue #92, §11): asked for by ``sample_mode``, and
told by the run list."""

from __future__ import annotations

from typing import Any

from api_helpers import Api
from fastapi.testclient import TestClient

from odt.engine import runs

MODEL = "fake-model"
ROWS = 100
DATA = ("text\n" + "".join(f"synthetic note {i}\n" for i in range(ROWS))).encode()


def project_of(api: Api) -> str:
    project_id = api.project(data=DATA)
    api.column(project_id, "mood")
    return project_id


def taken(api: Api, run_id: str) -> Any:
    return api.ok("GET", f"/api/runs/{run_id}/rows?filter=all")["row_idx"]


def test_a_run_says_which_rows_it_took_and_its_seed_takes_them_again(api: Api) -> None:
    project_id = project_of(api)
    path = f"/api/projects/{project_id}/runs"
    wanted = {"models": [MODEL], "sample_rows": 5, "sample_mode": "random"}

    preview = api.ok("POST", f"{path}/preview", json={**wanted, "sample_seed": 7})
    assert (preview["rows"], preview["cells"], preview["sample_rows"]) == (5, 5, 5)
    assert api.ok("GET", path) == []  # a preview writes nothing (I5)

    drawn = api.ok("POST", path, json=wanted)
    [listed] = api.ok("GET", path)
    seed = listed["sample_seed"]
    assert isinstance(seed, int) and listed["sample_rows"] == 5
    assert taken(api, drawn["id"]) == runs.sampled_row_idxs(seed, ROWS, 5)

    again = api.ok("POST", path, json={**wanted, "sample_seed": seed})
    assert taken(api, again["id"]) == taken(api, drawn["id"])

    first = api.ok("POST", path, json={"models": [MODEL], "sample_rows": 5})
    full = api.ok("POST", path, json={"models": [MODEL]})
    assert taken(api, first["id"]) == [0, 1, 2, 3, 4]
    assert full["counts"]["total"] == ROWS
    assert [run["sample_seed"] for run in api.ok("GET", path)] == [seed, seed, None, None]


def test_a_sample_that_cannot_be_drawn_is_refused(api: Api, client: TestClient) -> None:
    project_id = project_of(api)
    for options in (
        {"sample_rows": 2, "sample_mode": "last"},
        {"sample_mode": "random"},
        {"sample_rows": 2, "sample_seed": 1},
        {"sample_rows": 2, "sample_mode": "random", "sample_seed": -1},
        {"sample_rows": 2, "sample_mode": "random", "sample_seed": 2**31},
    ):
        for path in ("runs", "runs/preview"):
            response = client.post(
                f"/api/projects/{project_id}/{path}", json={"models": [MODEL], **options}
            )
            assert response.status_code == 422, (path, options, response.text)
    assert api.ok("GET", f"/api/projects/{project_id}/runs") == []
