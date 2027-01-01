"""Dashboard route handlers."""

from __future__ import annotations

import asyncio
import math
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from mediamanager.copier import CopyJob, organized_folders, run_copy
from mediamanager.duplicates import find_all_duplicates
from mediamanager.missing import find_missing
from mediamanager.renamer import execute_renames, plan_renames
from mediamanager.scanner import scan_directory
from mediamanager.settings import Settings, save_settings
from mediamanager.storage import list_drives, totals
from mediamanager.tidy import put_away_leftovers

from .serializers import (
    activity_to_dict,
    copy_job_to_dict,
    duplicate_group_to_dict,
    format_capacity,
    format_size,
    media_file_to_dict,
    rename_action_to_dict,
)
from .thumbs import get_thumbnail


def _require_json(request: Request):
    """Other websites cannot send JSON here without permission, which is never given."""
    kind = request.headers.get("content-type", "").split(";")[0].strip()
    if request.method == "POST" and kind != "application/json":
        raise HTTPException(415, "Expected JSON")


router = APIRouter(dependencies=[Depends(_require_json)])

_copy_tasks: set[asyncio.Task] = set()  # Tasks nobody refers to may be dropped

PAGE_SIZE = 50


def _paginate(items: list, page: int) -> tuple[list, int, int]:
    """Return (page_items, total_pages, current_page)."""
    total_pages = max(1, math.ceil(len(items) / PAGE_SIZE))
    page = max(1, min(page, total_pages))
    start = (page - 1) * PAGE_SIZE
    return items[start : start + PAGE_SIZE], total_pages, page


def _ctx(request: Request, page: str, **extra):
    """Build template context with common variables."""
    state = request.app.state.app_state
    return {
        "settings": request.app.state.settings,
        "request": request,
        "page": page,
        "state": state,
        "format_size": format_size,
        **extra,
    }


def _copyable(request: Request) -> list[tuple[Path, Path]]:
    """Folders in the scanned folder that are organized and have a library to go to."""
    state = request.app.state.app_state
    if not state.last_scan_path:
        return []
    pending = {a.source for a in state.rename_actions}
    return organized_folders(
        [mf for mf in state.media_files if mf.source not in pending],
        Path(state.last_scan_path), request.app.state.config, request.app.state.settings,
    )


async def _tidy(request: Request, moved_from: list[Path]) -> tuple[int, list[str]]:
    """Put away what organizing left behind, if there is a purge folder."""
    purge = request.app.state.settings.purge_dir
    if not purge:
        return 0, []
    if not Path(purge).is_dir():
        return 0, [f"{purge} is not there, so leftover folders stay"]
    base = Path(request.app.state.app_state.last_scan_path)
    config = request.app.state.config
    keep = {base / config.movies_root, base / config.tv_root}
    return await asyncio.to_thread(put_away_leftovers, moved_from, base, keep, Path(purge))


def _start_copy(state, settings: Settings, folders: list[tuple[Path, Path]], move: bool) -> None:
    purge = Path(settings.purge_dir) if settings.purge_dir else None
    job = state.copy_job = CopyJob(folders, move=move, purge=purge)

    async def copy():
        await asyncio.to_thread(run_copy, job)
        if job.moved or job.purged:
            # Point the library at the new locations
            new_places = dict(job.moved + job.purged)
            for mf in state.media_files:
                mf.source = new_places.get(mf.source, mf.source)
            state.index_thumbnails()
        state.log_activity("move" if move else "copy", job.summary(), file_count=job.copied)

    task = asyncio.create_task(copy())
    _copy_tasks.add(task)
    task.add_done_callback(_copy_tasks.discard)


# ── Page Routes ──────────────────────────────────────────────────────────


@router.get("/")
async def library_page(request: Request, q: str = "", type: str = "", p: int = Query(1, ge=1)):
    state = request.app.state.app_state
    templates = request.app.state.templates
    files = state.media_files
    if type:
        files = [mf for mf in files if mf.parsed.media_type.value == type]
    words = q.lower().split()
    if words:
        files = [
            mf for mf in files
            if all(w in f"{mf.title} {mf.source.name}".lower() for w in words)
        ]
    page_files, total_pages, current_page = _paginate(files, p)
    query = urlencode({k: v for k, v in (("q", q), ("type", type)) if v})
    return templates.TemplateResponse(
        request=request,
        name="library.html",
        context=_ctx(
            request,
            "library",
            files=[media_file_to_dict(mf) for mf in page_files],
            has_tmdb_key=bool(request.app.state.config.tmdb_api_key),
            shown_files=len(files),
            shown_size=sum(mf.size_bytes for mf in files),
            q=q,
            media_type=type,
            page_query=f"{query}&" if query else "",
            current_page=current_page,
            total_pages=total_pages,
        ),
    )


@router.get("/scanner")
async def scanner_page():
    """The scanner is now part of the library page; keep old bookmarks working."""
    return RedirectResponse("/")


@router.get("/organize")
async def organize_page(request: Request, p: int = Query(1, ge=1)):
    state = request.app.state.app_state
    templates = request.app.state.templates
    page_actions, total_pages, current_page = _paginate(state.rename_actions, p)
    return templates.TemplateResponse(
        request=request,
        name="organize.html",
        context=_ctx(
            request,
            "organize",
            actions=[rename_action_to_dict(a) for a in page_actions],
            total_actions=len(state.rename_actions),
            copyable=len(_copyable(request)),
            current_page=current_page,
            total_pages=total_pages,
        ),
    )


@router.get("/duplicates")
async def duplicates_page(request: Request, p: int = Query(1, ge=1)):
    state = request.app.state.app_state
    templates = request.app.state.templates
    all_groups = [duplicate_group_to_dict(g) for g in state.duplicate_groups]
    page_groups, total_pages, current_page = _paginate(all_groups, p)
    # Pre-compute totals for summary cards
    total_dup_files = sum(len(g["duplicates"]) for g in all_groups)
    total_wasted = sum(g["wasted_bytes"] for g in all_groups)
    return templates.TemplateResponse(
        request=request,
        name="duplicates.html",
        context=_ctx(
            request,
            "duplicates",
            groups=page_groups,
            total_groups=len(all_groups),
            total_dup_files=total_dup_files,
            total_wasted=total_wasted,
            current_page=current_page,
            total_pages=total_pages,
        ),
    )


@router.get("/missing")
async def missing_page(request: Request):
    templates = request.app.state.templates
    return templates.TemplateResponse(
        request=request,
        name="missing.html",
        context=_ctx(
            request, "missing", has_tmdb_key=bool(request.app.state.config.tmdb_api_key)
        ),
    )


@router.get("/storage")
async def storage_page(request: Request, details: bool = False):
    """Shows space at once; the page then asks again with details, which can be slow."""
    drives, complete = await asyncio.to_thread(
        list_drives, request.app.state.settings,
        request.app.state.app_state.last_scan_path, details,
    )
    total, free = totals(drives)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="storage.html",
        context=_ctx(
            request, "storage", drives=drives, complete=complete or details,
            total=total, free=free, capacity=format_capacity,
        ),
    )


@router.get("/settings")
async def settings_page(request: Request):
    return request.app.state.templates.TemplateResponse(
        request=request, name="settings.html", context=_ctx(request, "settings")
    )


@router.get("/activity")
async def activity_page(request: Request):
    state = request.app.state.app_state
    templates = request.app.state.templates
    log = [activity_to_dict(e) for e in state.activity_log]
    return templates.TemplateResponse(
        request=request,
        name="activity.html",
        context=_ctx(request, "activity", log=log),
    )


# ── API Routes ───────────────────────────────────────────────────────────


@router.post("/api/scan")
async def api_scan(request: Request):
    body = await request.json()
    scan_path = body.get("path", "").strip()

    if not scan_path:
        return JSONResponse({"error": "Path is required"}, status_code=400)

    p = Path(scan_path)
    if not p.is_dir():
        return JSONResponse({"error": f"Not a valid directory: {scan_path}"}, status_code=400)

    config = request.app.state.config
    state = request.app.state.app_state
    if state.busy:
        return JSONResponse({"error": state.busy}, status_code=409)

    state.scan_in_progress = True
    try:
        problems: list[str] = []
        try:
            media_files = await scan_directory(p, config, problems)
        except OSError as e:
            return JSONResponse(
                {"error": f"Cannot read {scan_path}: {e.strerror}"}, status_code=403
            )
        shows = await find_missing(media_files, config, problems)
        # In threads, so the dashboard keeps responding
        rename_actions = await asyncio.to_thread(plan_renames, media_files, config, p)
        duplicate_groups = await asyncio.to_thread(
            find_all_duplicates, media_files, config.hash_chunk_size
        )

        state.media_files = media_files
        state.rename_actions = rename_actions
        state.duplicate_groups = duplicate_groups
        state.shows = shows
        state.problems = problems
        state.index_thumbnails()
        state.last_scan_path = scan_path
        state.last_scan_time = datetime.now().isoformat(timespec="seconds")

        state.log_activity(
            "scan",
            f"Scanned {scan_path}: {len(media_files)} files found",
            file_count=len(media_files),
        )

        return {
            "total": len(media_files),
            "movies": state.movie_count,
            "tv": state.tv_count,
            "unknown": state.unknown_count,
            "renames": len(rename_actions),
            "duplicates": len(duplicate_groups),
            "missing_episodes": state.missing_count,
            "total_size": format_size(state.total_size),
        }
    finally:
        state.scan_in_progress = False


@router.post("/api/organize")
async def api_organize(request: Request):
    body = await request.json()
    dry_run = body.get("dry_run", True)
    move = body.get("move") is True and not dry_run
    copy = move or (body.get("copy") is True and not dry_run)
    settings = request.app.state.settings

    state = request.app.state.app_state

    if state.busy:
        return JSONResponse({"error": state.busy}, status_code=409)
    if state.copying and not dry_run:
        return JSONResponse(
            {"error": "Files are being copied. Wait for that to finish."}, status_code=409
        )
    if copy and settings.problem():  # Before anything is moved
        return JSONResponse({"error": settings.problem()}, status_code=400)
    if not state.rename_actions:
        return JSONResponse({"error": "No rename actions. Run a scan first."}, status_code=400)

    actions = state.rename_actions
    state.organize_in_progress = True
    tidied, tidy_problems = 0, []
    try:
        completed = await asyncio.to_thread(execute_renames, actions, dry_run)
        if not dry_run:
            # Point the library at the new locations
            for action in completed:
                action.media_file.source = action.destination
            state.rename_actions = []
            state.index_thumbnails()
            tidied, tidy_problems = await _tidy(request, [a.source for a in completed])
    finally:
        state.organize_in_progress = False
    skipped = len(actions) - len(completed)
    folders = []
    if copy:
        folders = organized_folders(
            [a.media_file for a in completed], Path(state.last_scan_path),
            request.app.state.config, settings,
        )
    if folders:
        _start_copy(state, settings, folders, move)

    mode = "dry run" if dry_run else "executed"
    state.log_activity(
        "organize",
        f"Organized {len(completed)} files ({mode})"
        + (f", {skipped} skipped" if skipped else "")
        + (f", {tidied} leftover folders put in purge/delete" if tidied else ""),
        file_count=len(completed),
    )

    return {
        "completed": len(completed),
        "skipped": skipped,
        "copying": len(folders),
        "tidied": tidied,
        "problems": tidy_problems,
        "dry_run": dry_run,
    }


@router.post("/api/settings")
async def api_settings(request: Request):
    body = await request.json()
    settings = Settings(
        str(body.get("movies_dir", "")).strip(), str(body.get("tv_dir", "")).strip(),
        body.get("copy_after") is True, str(body.get("purge_dir", "")).strip(),
    )
    if (settings != Settings()) and settings.problem():
        return JSONResponse({"error": settings.problem()}, status_code=400)
    try:
        save_settings(settings, request.app.state.settings_file)
    except OSError as e:
        return JSONResponse({"error": f"Could not save: {e.strerror}"}, status_code=500)
    request.app.state.settings = settings
    return {"saved": True}


@router.post("/api/copy")
async def api_copy(request: Request):
    """Copy or move everything in the scanned folder that is already organized."""
    move = (await request.json()).get("move") is True
    state = request.app.state.app_state
    problem = state.busy or request.app.state.settings.problem()
    if state.copying:
        problem = "Files are already being copied or moved."
    folders = [] if problem else _copyable(request)
    if not folders:
        return JSONResponse({"error": problem or "Nothing to copy or move."}, status_code=409)
    _start_copy(state, request.app.state.settings, folders, move)
    return {"copying": len(folders)}


@router.get("/api/copy")
async def api_copy_status(request: Request):
    job = request.app.state.app_state.copy_job
    if not job:
        return {"running": False, "summary": ""}
    return copy_job_to_dict(job)


@router.post("/api/copy/cancel")
async def api_copy_cancel(request: Request):
    job = request.app.state.app_state.copy_job
    if job and job.running:
        job.cancel()
    return {"cancelled": True}


@router.get("/api/browse")
async def api_browse(path: str = "/"):
    """List subdirectories at the given path for the folder picker."""
    p = Path(path)
    if not p.is_absolute():
        p = Path("/") / p
    if not p.is_dir():
        return JSONResponse({"error": "Not a valid directory"}, status_code=400)

    dirs = []
    try:
        for entry in sorted(p.iterdir()):
            if entry.is_dir() and not entry.name.startswith("."):
                dirs.append(entry.name)
    except PermissionError:
        return JSONResponse(
            {
                "error": (
                    f"Permission denied while reading {p}. On macOS, allow the app running "
                    "MediaManager to access removable volumes in System Settings > Privacy & "
                    "Security > Files and Folders, then restart the dashboard."
                )
            },
            status_code=403,
        )

    return {
        "current": str(p),
        "parent": str(p.parent) if p != p.parent else None,
        "dirs": dirs,
    }


@router.get("/api/thumb/{file_id}")
def api_thumb(request: Request, file_id: str):
    """Thumbnail for a scanned file. Runs in a worker thread because ffmpeg is slow."""
    source = request.app.state.app_state.thumb_sources.get(file_id)
    thumb = get_thumbnail(source) if source else None
    if thumb:
        return FileResponse(thumb, media_type="image/jpeg")
    return Response(status_code=404)


@router.get("/api/stats")
async def api_stats(request: Request):
    state = request.app.state.app_state
    return {
        "total_files": len(state.media_files),
        "movies": state.movie_count,
        "tv": state.tv_count,
        "unknown": state.unknown_count,
        "total_size": format_size(state.total_size),
        "duplicates": len(state.duplicate_groups),
        "wasted_space": format_size(state.wasted_space),
        "last_scan_path": state.last_scan_path,
        "last_scan_time": state.last_scan_time,
        "scan_in_progress": state.scan_in_progress,
    }
