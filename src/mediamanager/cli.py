"""CLI entry point using Click."""

from __future__ import annotations

import asyncio
from pathlib import Path

import click

from mediamanager.config import load_config
from mediamanager.copier import CopyJob, organized_folders, run_copy
from mediamanager.duplicates import find_all_duplicates
from mediamanager.missing import find_missing
from mediamanager.output import (
    console,
    print_duplicate_report,
    print_organize_summary,
    print_scan_report,
)
from mediamanager.renamer import execute_renames, plan_renames
from mediamanager.scanner import scan_directory
from mediamanager.settings import load_settings
from mediamanager.tidy import put_away_leftovers


@click.group()
@click.version_option()
@click.pass_context
def cli(ctx):
    """MediaManager - Organize and rename your media library."""
    ctx.ensure_object(dict)
    ctx.obj["config"] = load_config()


@cli.command()
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.pass_context
def scan(ctx, path: Path):
    """Scan and preview what would be organized (dry run)."""
    config = ctx.obj["config"]

    console.print(f"[bold]Scanning:[/bold] {path}")
    media_files = asyncio.run(scan_directory(path, config))
    console.print(f"Found {len(media_files)} media files.\n")

    actions = plan_renames(media_files, config, path)
    print_scan_report(actions)


@cli.command()
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.option("--dry-run/--no-dry-run", default=True, help="Preview changes without moving files.")
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt.")
@click.option("--copy", is_flag=True, help="Then copy to the folders chosen in Settings.")
@click.pass_context
def organize(ctx, path: Path, dry_run: bool, yes: bool, copy: bool):
    """Rename and move files into a clean folder structure."""
    config = ctx.obj["config"]
    settings = load_settings()
    if copy and settings.problem():
        raise click.ClickException(settings.problem())

    console.print(f"[bold]Scanning:[/bold] {path}")
    media_files = asyncio.run(scan_directory(path, config))
    console.print(f"Found {len(media_files)} media files.\n")

    actions = plan_renames(media_files, config, path)
    if not actions:
        console.print("[green]Nothing to organize.[/green]")
        return

    print_scan_report(actions)

    if not dry_run and not yes:
        if not click.confirm(f"\nProceed with moving {len(actions)} files?"):
            console.print("Aborted.")
            return

    completed = execute_renames(actions, dry_run=dry_run)
    print_organize_summary(completed, dry_run)

    if not dry_run and settings.purge_dir and Path(settings.purge_dir).is_dir():
        keep = {path / config.movies_root, path / config.tv_root}
        count, problems = put_away_leftovers(
            [a.source for a in completed], path, keep, Path(settings.purge_dir)
        )
        console.print(f"{count} leftover folders put in {settings.purge_dir}/delete", markup=False)
        for problem in problems:
            console.print(problem, style="red", markup=False)

    if copy and not dry_run:
        for action in completed:
            action.media_file.source = action.destination
        organized = [a.media_file for a in completed]
        job = CopyJob(organized_folders(organized, path, config, settings))
        console.print("Copying to the library...")
        run_copy(job)
        console.print(job.summary())
        for problem in job.problems:
            console.print(problem, style="red", markup=False)


@cli.command()
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.pass_context
def duplicates(ctx, path: Path):
    """Find duplicate files by content hash and metadata."""
    config = ctx.obj["config"]

    console.print(f"[bold]Scanning for duplicates:[/bold] {path}")
    media_files = asyncio.run(scan_directory(path, config))
    console.print(f"Checking {len(media_files)} media files...\n")

    groups = find_all_duplicates(media_files, config.hash_chunk_size)
    print_duplicate_report(groups)


@cli.command()
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.option("--dry-run/--no-dry-run", default=True, help="Preview changes without renaming.")
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt.")
@click.pass_context
def clean(ctx, path: Path, dry_run: bool, yes: bool):
    """Clean filenames in-place without reorganizing folder structure."""
    config = ctx.obj["config"]

    console.print(f"[bold]Scanning:[/bold] {path}")
    media_files = asyncio.run(scan_directory(path, config))
    console.print(f"Found {len(media_files)} media files.\n")

    actions = plan_renames(media_files, config, path, in_place=True)
    if not actions:
        console.print("[green]All filenames are already clean.[/green]")
        return

    print_scan_report(actions)

    if not dry_run and not yes:
        if not click.confirm(f"\nRename {len(actions)} files?"):
            console.print("Aborted.")
            return

    completed = execute_renames(actions, dry_run=dry_run)
    print_organize_summary(completed, dry_run)


@cli.command()
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.pass_context
def missing(ctx, path: Path):
    """List aired TV episodes that are not in the folder."""
    config = ctx.obj["config"]

    async def check():
        problems: list[str] = []
        media_files = await scan_directory(path, config, problems)
        return await find_missing(media_files, config, problems), problems

    shows, problems = asyncio.run(check())
    for problem in problems:
        console.print(problem, style="red", markup=False)
    for show in shows:
        note = "" if show.checked else ", not on TMDb: numbering gaps only"
        console.print(f"{show.title}: {show.have} of {show.aired}{note}", style="bold", markup=False)
        for gap in show.gaps:
            listed = ", ".join(f"E{e.number:02d} {e.title}".strip() for e in gap.missing)
            text = f"whole season ({len(gap.missing)} episodes)" if gap.whole else listed
            console.print(f"  Season {gap.season}: {text}", markup=False)
    if not shows:
        console.print("No TV shows found.")


@cli.command()
@click.option("--host", default="127.0.0.1", help="Bind address.")
@click.option("--port", default=8000, type=int, help="Port number.")
@click.pass_context
def dashboard(ctx, host: str, port: int):
    """Launch the web dashboard."""
    try:
        import uvicorn
    except ImportError:
        click.echo("Dashboard requires extra dependencies: pip install mediamanager[dashboard]")
        raise SystemExit(1)

    from mediamanager.dashboard.app import create_app

    app = create_app(ctx.obj["config"])
    click.echo(f"Starting MediaManager Dashboard at http://{host}:{port}")
    uvicorn.run(app, host=host, port=port)
