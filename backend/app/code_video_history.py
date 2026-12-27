"""Shared code-video project operations and desktop history routes."""
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException

from .code_video_previews import PreviewUnavailable, previews
from .code_video_builds import check_cancelled
from .code_video_projects import Plans, ProjectMismatch, _LOCK


def _projects(store, project_id):
    try:
        project = store.project(project_id)
    except KeyError as exc:
        raise HTTPException(404, "Project not found") from exc
    root = Path(project.canonical_path)
    if project.archived or project.removed or not root.is_dir():
        raise HTTPException(409, "Project is unavailable")
    return Plans(root)


class VideoNotFound(ValueError):
    pass


def _checked_folder(plans: Plans, plan_id: str, revision: int | None = None) -> Path:
    try:
        state = plans.load(plan_id)
        folder = plans.project_folder(plan_id)
        if folder.resolve() != folder or folder.parent not in (plans.base, plans.base / 'projects'):
            raise ValueError('Invalid video folder')
        if not state['brief']['title'].strip():
            raise ValueError('Missing title')
    except ProjectMismatch:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise VideoNotFound("Video not found or invalid project metadata") from exc
    if revision is not None and state['revision'] != revision:
        raise ValueError('Stale revision. Check the current project before deleting.')
    return folder


def stop_project_preview(plans: Plans, plan_id: str, *, cancel=None):
    _checked_folder(plans, plan_id)
    if cancel is not None:
        check_cancelled(cancel)
    with previews.stopped((plans.root, plan_id)):
        return


def delete_video_project(plans: Plans, plan_id: str, *, revision: int | None = None, cancel=None):
    target = _checked_folder(plans, plan_id, revision)
    if cancel is not None:
        check_cancelled(cancel)
    # Keep the publish lock through removal. A preparation or edit may have finished during shutdown.
    with previews.stopped((plans.root, plan_id)), _LOCK:
        if _checked_folder(plans, plan_id, revision) != target:
            raise ValueError("Video project changed")
        if cancel is not None:
            check_cancelled(cancel)
        shutil.rmtree(target)
        if plans.binding:
            plans.binding.clear_if_selected(plan_id)


def register_video_history(app: FastAPI, store):
    route = "/code-video/projects/{project_id}"

    @app.get(route)
    def history(project_id: str):
        plans = _projects(store, project_id)
        items = []
        for directory in plans.project_dirs():
            try:
                path = directory / 'plan' / 'plan.json'
                if path.resolve() != path:
                    continue
                state = json.loads(path.read_text('utf-8'))
                pid = state['plan_id']
                if not re.fullmatch('[0-9a-f]{32}', pid) or not (
                        directory.name == pid or directory.name.endswith('-' + pid[:8])):
                    continue
                title = state['brief']['title']
                if not isinstance(title, str) or not title.strip():
                    continue
                items.append(dict(plan_id=pid, title=title, folder=directory.name,
                                  updated_at=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                                  running=previews.running((plans.root, pid))))
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
        return sorted(items, key=lambda item: item['updated_at'], reverse=True)

    @app.post(route + "/{plan_id}/stop")
    def stop_video(project_id: str, plan_id: str):
        plans = _projects(store, project_id)
        try:
            stop_project_preview(plans, plan_id)
        except VideoNotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except PreviewUnavailable as exc:
            raise HTTPException(409, "HyperFrames is still running") from exc
        return {"ok": True}

    @app.delete(route + "/{plan_id}")
    def delete_video(project_id: str, plan_id: str):
        plans = _projects(store, project_id)
        try:
            delete_video_project(plans, plan_id)
        except VideoNotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except PreviewUnavailable as exc:
            raise HTTPException(409, "Could not stop HyperFrames. No files were deleted.") from exc
        except OSError as exc:
            raise HTTPException(409, "Could not remove all project files. Check for open files.") from exc
        return {"ok": True}
