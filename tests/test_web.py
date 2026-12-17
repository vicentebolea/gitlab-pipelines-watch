from fastapi.testclient import TestClient

from pipelines_watch import entries, prom
from pipelines_watch.config import Settings
from pipelines_watch.corpus import State
from pipelines_watch.entries import Entry
from pipelines_watch.web import create_app

E = dict(pipeline_id=2, ref="r", job_name="j", platform="linux", error_type="git",
         snippet="fatal: index file corrupt")


def client(tmp_path):
    return TestClient(create_app(Settings(knowledge_dir=str(tmp_path), state_dir=str(tmp_path),
                                          web_project="vtk/vtk", gitlab_token="")))


def test_jobs_merges_decisions_and_undecided_failures(tmp_path, monkeypatch):
    State(tmp_path).record("vtk/vtk", 10, 2, "j", True, "network", 11)
    monkeypatch.setattr(prom, "failed_jobs", lambda url: [
        ("vtk/vtk", 10, "j", "script_failure"), ("vtk/vtk", 12, "k", "script_failure"),
        ("other/p", 13, "k", "script_failure")])
    d = client(tmp_path).get("/api/jobs").json()
    assert [r["job_id"] for r in d["decisions"]] == [10]
    assert [p["job_id"] for p in d["pending"]] == [12]


def test_jobs_without_prometheus(tmp_path, monkeypatch):
    monkeypatch.setattr(prom, "failed_jobs", lambda url: 1 / 0)
    d = client(tmp_path).get("/api/jobs").json()
    assert d["pending"] == [] and d["error"].startswith("Prometheus")


def test_errors_grouped_for_the_project(tmp_path):
    for i, (outcome, runner) in enumerate([("retry_passed", "a.x"), ("retry_passed", None), ("retry_failed", "a.y")]):
        entries.save(tmp_path, Entry(**E, project="vtk/vtk", job_id=i, outcome=outcome, runner=runner))
    entries.save(tmp_path, Entry(**E, project="other/p", job_id=9, outcome="retry_failed"))
    [g] = client(tmp_path).get("/api/errors").json()
    assert (g["error_type"], g["count"], g["passed"]) == ("git", 3, 2)
    assert g["hosts"] == [["a", 2], ["unknown", 1]]


def test_runners_need_a_token(tmp_path):
    assert client(tmp_path).get("/api/runners").status_code == 503
