"""Path identity checks for input and output files."""

from pathlib import Path


def paths_alias(first: Path, second: Path) -> bool:
    """Compare normalized paths and existing file identities."""
    left, right = first.resolve(), second.resolve()
    if left == right:
        return True
    try:
        return left.samefile(right)
    except FileNotFoundError:
        return False
