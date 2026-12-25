"""HTTP API for Story Factory, under /api/factory."""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException

from app import security
from app.factory.projects import Busy, JobRequest, NewProject, ProjectEdit, ProjectManager

router = APIRouter(prefix="/api/factory")
projects = ProjectManager()
PID = re.compile(r"^[0-9a-f]{32}$")


def _url(pid: str, rel: str) -> str:
    return security.sign(f"/factory/{pid}/{rel}") if rel else ""


def _view(p: dict) -> dict:
    """Project as the page sees it: media paths become signed links."""
    pid = p["id"]
    for item in p["characters"] + p["locations"] + p["shots"]:
        for key in ("image", "video"):
            if key in item:
                item[key + "_url"] = _url(pid, item.get(key, ""))
    if p.get("film"):
        p["film"] = {**p["film"], **{k + "_url": _url(pid, p["film"].get(k, "")) for k in ("video", "thumb", "srt")}}
    return p


def _get(pid: str) -> dict:
    p = projects.get(pid) if PID.match(pid) else None
    if not p:
        raise HTTPException(404, "Project not found")
    return p


@router.get("/projects")
def list_projects():
    out = []
    for p in projects.list():
        thumb = next((s["image"] for s in p["shots"] if s.get("image")), "") or next(
            (c["image"] for c in p["characters"] if c.get("image")), "")
        out.append({
            "id": p["id"], "title": p["title"], "updated": p["updated"], "shots": len(p["shots"]),
            "thumb_url": _url(p["id"], thumb), "film": bool(p.get("film")),
            "job": p.get("job"),
        })
    return out


@router.post("/projects")
def create_project(req: NewProject):
    return _view(projects.create(req))


@router.get("/projects/{pid}")
def get_project(pid: str):
    return _view(_get(pid))


@router.patch("/projects/{pid}")
def edit_project(pid: str, req: ProjectEdit):
    _get(pid)
    try:
        return _view(projects.edit(pid, req))
    except Busy as exc:
        raise HTTPException(409, str(exc)) from exc


@router.delete("/projects/{pid}")
def delete_project(pid: str):
    _get(pid)
    if not projects.delete(pid):
        raise HTTPException(409, "Wait for the current job to finish before deleting.")
    return {"ok": True}


@router.post("/projects/{pid}/jobs")
def start_job(pid: str, req: JobRequest):
    _get(pid)
    try:
        return _view(projects.start(pid, req))
    except Busy as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
