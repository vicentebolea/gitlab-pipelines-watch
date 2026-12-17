import time
from collections import Counter, defaultdict
from pathlib import Path

import gitlab
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from . import entries, prom
from .corpus import State

RUNNERS_TTL = 300  # seconds; runners change slowly and each one costs a GitLab request


def create_app(cfg):
    """Read-only UI for one project: watcher decisions, common errors in the knowledge, runners."""
    app = FastAPI(title="pipelines-watch")
    state = State(cfg.state_dir)
    project = cfg.web_project
    cache = {}

    @app.get("/")
    def index():
        return FileResponse(Path(__file__).parent / "static" / "index.html")

    @app.get("/api/info")
    def info():
        return {"project": project, "gitlab_url": cfg.gitlab_url.rstrip("/")}

    @app.get("/api/jobs")
    def jobs():
        rows = state.decisions(project)
        decided = {r["job_id"] for r in rows}
        error = None
        try:
            pending = [dict(project=p, job_id=j, job_name=n, failure_reason=r)
                       for p, j, n, r in prom.failed_jobs(cfg.prometheus_url)
                       if p == project and j not in decided]
        except Exception as e:  # the decisions are still worth showing without Prometheus
            pending, error = [], f"Prometheus: {e}"
        return {"decisions": rows, "pending": pending, "error": error}

    @app.get("/api/errors")
    def errors():
        groups = defaultdict(list)
        for e, _ in entries.load_all(cfg.knowledge_dir):
            if e.project == project:
                groups[(e.error_type, e.platform)].append(e)
        out = []
        for (error_type, platform), es in groups.items():
            passed = sum(e.outcome == "retry_passed" for e in es)
            out.append(dict(error_type=error_type, platform=platform, count=len(es), passed=passed,
                            pass_rate=passed / len(es), jobs=sorted({e.job_name for e in es}),
                            # runner descriptions are host.queue, e.g. fitho.vtk.concurrent
                            hosts=Counter((e.runner or "unknown").split(".")[0] for e in es).most_common(),
                            runners=sorted({e.runner for e in es if e.runner}),
                            snippet=es[-1].snippet, example_job_id=es[-1].job_id))
        return sorted(out, key=lambda g: -g["count"])

    @app.get("/api/runners")
    def runners():
        if not cfg.gitlab_token:
            raise HTTPException(503, "PW_GITLAB_TOKEN is not set")
        if cache.get("at", 0) > time.time() - RUNNERS_TTL:
            return cache["runners"]
        gl = gitlab.Gitlab(cfg.gitlab_url, private_token=cfg.gitlab_token, retry_transient_errors=True)
        try:
            listed = gl.projects.get(project, lazy=True).runners.list(get_all=True)
        except gitlab.GitlabError as e:
            raise HTTPException(502, f"GitLab: {e}")
        out = []
        for r in listed:
            a = dict(r.attributes)
            try:  # tags, version and last contact are only in the details
                a.update(gl.runners.get(r.id).attributes)
            except gitlab.GitlabError:
                pass
            out.append({k: a.get(k) for k in (
                "id", "description", "runner_type", "status", "paused", "online", "tag_list",
                "version", "platform", "architecture", "contacted_at")})
        cache.update(at=time.time(), runners=out)
        return out

    return app
