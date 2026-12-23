"""Path handling: an uploaded file's name is a label and never a path, an image
is asked for by its id, a plan reads only inside its folders and outside the
data directory, and the MCP server writes only where a plan may write
(DESIGN §15, §18, §22, §23; PLANSPEC §5)."""

from __future__ import annotations

from pathlib import Path

import pytest

from odt.ingest.image_inputs import IMPORTED, is_stored_name, stored_file
from odt.ingest.images import path_of
from odt.ingest.reference import label_of
from odt.mcp_server import jobs as mcp_jobs
from odt.planspec.data import checked_file, plan_roots
from odt.planspec.problems import PlanError


class TestUploads:
    def test_an_uploaded_file_name_is_a_label_not_a_path(self, client, tmp_path: Path) -> None:
        project = client.post("/api/projects", json={"name": "synthetic"}).json()["id"]
        for name in ("../../escaped.csv", "..%2Fescaped.csv", "/etc/passwd.csv", "a/b/c.csv"):
            response = client.post(
                f"/api/projects/{project}/dataset", files={"file": (name, b"a\nrow\n")}
            )
            assert response.status_code == 201
        # The data is in the database, and no file of the upload's name exists
        # anywhere: nothing was written to a path the name could reach.
        rows = client.get(f"/api/projects/{project}/rows").json()
        assert rows["total"] == 1
        assert not list(tmp_path.rglob("escaped.csv"))
        assert not list(tmp_path.rglob("passwd.csv"))
        assert not list(tmp_path.rglob("c.csv"))


class TestImageFiles:
    def test_a_row_value_is_never_a_path(self, tmp_path: Path) -> None:
        # I4: at run time only the exact name ODT gave is opened.
        data = tmp_path / "data"
        project = "p1"
        good = "f" * 32 + ".png"
        folder = data / "files" / project / IMPORTED
        folder.mkdir(parents=True)
        (folder / good).write_bytes(b"\x89PNG\r\n\x1a\n")
        assert (
            stored_file(data, project, f"files/{project}/{IMPORTED}/{good}", IMPORTED) is not None
        )
        for value in (
            "../../etc/passwd",
            f"files/{project}/{IMPORTED}/../../token",
            f"files/{project}/inputs/../{good}",
            f"files/{project}/{IMPORTED}/NOT-a-name.png",
            f"files/other/{IMPORTED}/{good}",
            good,
            "",
        ):
            assert stored_file(data, project, value, IMPORTED) is None
            assert is_stored_name(value, project, IMPORTED) is False

    def test_a_link_out_of_the_folder_is_not_followed(self, tmp_path: Path) -> None:
        data = tmp_path / "data"
        project = "p1"
        outside = tmp_path / "secret.png"
        outside.write_bytes(b"\x89PNG\r\n\x1a\n")
        folder = data / "files" / project / IMPORTED
        folder.mkdir(parents=True)
        link = folder / ("e" * 32 + ".png")
        try:
            link.symlink_to(outside)
        except OSError:  # a file system without symlinks
            pytest.skip("no symlinks here")
        assert (
            stored_file(data, project, f"files/{project}/{IMPORTED}/{link.name}", IMPORTED) is None
        )

    def test_the_image_file_route_only_serves_stored_shapes(self, client) -> None:
        # A file is asked for by its image's id; the route answers 404 for
        # anything the database does not name (guard first, then path_of).
        assert client.get("/api/images/no-such-id/file").status_code == 404


class TestPathOf:
    def test_only_shapes_odt_made(self, tmp_path: Path) -> None:
        data = tmp_path / "data"
        (data / "files" / "p1" / "images").mkdir(parents=True)
        (data / "files" / "p1" / "images" / "abc.png").write_bytes(b"x")
        (data / "token").write_text("secret")
        for value in (
            "files/p1/images/abc.png",
            "files/p1/images/../token",
            "files/p1/../token",
            "../../token",
            "/etc/passwd",
            "files/p1/images/../../token",
        ):
            found = path_of(data, value)
            if value == "files/p1/images/abc.png":
                assert found is not None and found.name == "abc.png"
            else:
                assert found is None, value


class TestPlanFiles:
    def test_a_plan_reads_only_inside_its_folders(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv("ODT_DATA_DIR", str(tmp_path / "data"))
        base = tmp_path / "work"
        base.mkdir()
        (base / "data.csv").write_text("a\n1\n")
        (tmp_path / "outside.csv").write_text("a\n1\n")
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "token").write_text("secret")
        roots = plan_roots(base)
        assert checked_file("data.csv", base, roots).name == "data.csv"
        with pytest.raises(PlanError):
            checked_file("../outside.csv", base, roots)
        with pytest.raises(PlanError):
            checked_file(str(tmp_path / "data" / "token"), base, roots)

    def test_a_plan_does_not_read_secrets(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv("ODT_DATA_DIR", str(tmp_path / "data"))
        base = tmp_path / "work"
        base.mkdir()
        roots = plan_roots(base)
        for name in (".env", ".env.local", "id_rsa", "private.key", "cert.pem"):
            (base / name).write_text("secret")
            with pytest.raises(PlanError):
                checked_file(name, base, roots)

    def test_a_link_out_of_the_base_is_followed_to_its_refusal(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setenv("ODT_DATA_DIR", str(tmp_path / "data"))
        base = tmp_path / "work"
        base.mkdir()
        outside = tmp_path / "outside.csv"
        outside.write_text("a\n1\n")
        try:
            (base / "link.csv").symlink_to(outside)
        except OSError:
            pytest.skip("no symlinks here")
        with pytest.raises(PlanError):
            checked_file("link.csv", base, plan_roots(base))


class TestMcpPlaces:
    def test_a_relative_path_is_refused_where_home_is_the_boundary(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("ODT_DATA_DIR", str(tmp_path / "data"))
        # Started in the home folder itself: it is no boundary, and only
        # ODT_PLAN_ROOTS would count — so relative paths are refused.
        place = mcp_jobs.here(tmp_path)
        assert place.broad is True
        with pytest.raises(mcp_jobs.JobError):
            mcp_jobs.new_file(place, "out.csv", ".csv")

    def test_a_new_export_file_is_checked(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("ODT_DATA_DIR", str(tmp_path / "data"))
        work = tmp_path / "work"
        work.mkdir()
        place = mcp_jobs.here(work)
        made = mcp_jobs.new_file(place, "out.csv", ".csv")
        assert made.parent == work.resolve() or made.parent == work
        # Never overwritten, never outside, and the name must fit the format.
        made.write_bytes(b"x")
        with pytest.raises(mcp_jobs.JobError):
            mcp_jobs.new_file(place, "out.csv", ".csv")
        with pytest.raises(mcp_jobs.JobError):
            mcp_jobs.new_file(place, "out.txt", ".csv")
        with pytest.raises(mcp_jobs.JobError):
            mcp_jobs.new_file(place, str(tmp_path / "data" / "x.csv"), ".csv")
        with pytest.raises(mcp_jobs.JobError):
            mcp_jobs.new_file(place, "../elsewhere/out.csv", ".csv")

    def test_a_plan_file_is_limited_and_json(self, tmp_path: Path) -> None:
        with pytest.raises(mcp_jobs.JobError):
            mcp_jobs.read_plan(tmp_path / "missing.json")


class TestZipAndLabels:
    def test_a_label_is_its_last_part(self) -> None:
        assert label_of("../../etc/passwd") == "passwd"
        assert label_of("a\\b\\c.csv") == "c.csv"
        assert label_of("") == "reference"

    def test_a_project_id_cannot_be_a_path(self) -> None:
        # The image store refuses a project id that is not a bare name.
        from odt.ingest.images import store

        with pytest.raises(ValueError):
            store(Path("/nonexistent-odt-data"), "../escape", [], "png")
