"""Rich terminal output formatting."""

from __future__ import annotations

from rich.console import Console
from rich.table import Table

from mediamanager.models import DuplicateGroup, RenameAction

console = Console()


def _format_size(size_bytes: int) -> str:
    """Format bytes to human-readable size."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size_bytes) < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024  # type: ignore[assignment]
    return f"{size_bytes:.1f} PB"


def print_scan_report(actions: list[RenameAction]) -> None:
    """Display planned rename actions as a table."""
    if not actions:
        console.print("[green]All files are already organized.[/green]")
        return

    table = Table(title=f"Planned Changes ({len(actions)} files)")
    table.add_column("Source", style="red", no_wrap=False)
    table.add_column("Destination", style="green", no_wrap=False)
    table.add_column("Size", justify="right")

    for action in actions:
        table.add_row(
            str(action.source.name),
            str(action.destination),
            _format_size(action.media_file.size_bytes),
        )

    console.print(table)


def print_duplicate_report(groups: list[DuplicateGroup]) -> None:
    """Display duplicate file groups."""
    if not groups:
        console.print("[green]No duplicates found.[/green]")
        return

    total_waste = 0
    table = Table(title=f"Duplicates Found ({len(groups)} groups)")
    table.add_column("Keep", style="green", no_wrap=False)
    table.add_column("Duplicates", style="red", no_wrap=False)
    table.add_column("Match", style="yellow")
    table.add_column("Wasted", justify="right")

    for group in groups:
        dup_size = sum(d.size_bytes for d in group.duplicates)
        total_waste += dup_size
        dup_names = "\n".join(str(d.source) for d in group.duplicates)
        table.add_row(
            str(group.canonical.source),
            dup_names,
            group.match_reason,
            _format_size(dup_size),
        )

    console.print(table)
    console.print(f"\n[bold]Total wasted space:[/bold] {_format_size(total_waste)}")


def print_organize_summary(completed: list[RenameAction], dry_run: bool) -> None:
    """Print summary after organizing."""
    prefix = "[DRY RUN] " if dry_run else ""
    console.print(f"\n[bold]{prefix}{len(completed)} files organized.[/bold]")
