import os
from pathlib import Path
from typing import Generator, Optional, Set, Union


def resolve_root_dir(root_dir: Union[str, Path]) -> Optional[Path]:
    """Resolve root_dir strictly to a canonical directory path, or None if invalid."""
    try:
        resolved_root = Path(root_dir).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not resolved_root.is_dir():
        return None
    return resolved_root


def is_within_root(
    candidate: Union[str, Path], resolved_root: Path
) -> Optional[Path]:
    """Resolve candidate strictly and return it if contained within resolved_root."""
    try:
        resolved = Path(candidate).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not resolved.is_relative_to(resolved_root):
        return None
    return resolved


def walk_files(
    root_dir: str, extensions: set[str], blacklist: Optional[list[str]] = None
) -> Generator[str, None, None]:
    if blacklist is None:
        blacklist = [".venv"]

    resolved_root = resolve_root_dir(root_dir)
    if resolved_root is None:
        return

    blacklist_set = set(blacklist)
    seen_resolved: Set[Path] = set()
    is_junction = getattr(os.path, "isjunction", None)

    for root, dirs, files in os.walk(root_dir, followlinks=False):
        # Prune blacklisted directories, symlinks/junctions, and any dir resolving outside root
        safe_dirs: list[str] = []
        for d in dirs:
            if d in blacklist_set:
                continue
            dir_path = os.path.join(root, d)
            if os.path.islink(dir_path) or (
                callable(is_junction) and is_junction(dir_path)
            ):
                continue
            resolved_dir = is_within_root(dir_path, resolved_root)
            if resolved_dir is None:
                continue
            if any(
                part in blacklist_set
                for part in resolved_dir.relative_to(resolved_root).parts
            ):
                continue
            safe_dirs.append(d)
        dirs[:] = safe_dirs

        for file in files:
            _, file_ext = os.path.splitext(file)
            # Only yield files with certain extensions
            if file_ext not in extensions:
                continue
            file_path = os.path.join(root, file)
            resolved_file = is_within_root(file_path, resolved_root)
            if resolved_file is None or not resolved_file.is_file():
                continue
            if any(
                part in blacklist_set
                for part in resolved_file.relative_to(resolved_root).parts
            ):
                continue
            if resolved_file in seen_resolved:
                continue
            seen_resolved.add(resolved_file)
            yield file_path


def walk_python_files(
    root_dir: str, blacklist: Optional[list[str]] = None
) -> Generator[str, None, None]:
    """
    Walk through all Python files in a directory, optionally skipping blacklisted folders.
    :param root_dir: The base directory to start the search.
    :param blacklist: A list of folder names to skip. Defaults to ['.venv'].
    :return: A generator yielding paths to Python files.
    """
    if blacklist is None:
        blacklist = [".venv"]
    allowed_extensions = [".py"]
    yield from walk_files(
        root_dir=root_dir, extensions=set(allowed_extensions), blacklist=blacklist
    )


def walk_python_files_and_notebooks(
    root_dir: str, blacklist: Optional[list[str]] = None
) -> Generator[str, None, None]:
    """
    Walk through all Python files and Jupyter notebooks in a directory, optionally skipping blacklisted folders.
    :param root_dir: The base directory to start the search.
    :param blacklist: A list of folder names to skip. Defaults to ['.venv'].
    :return: A generator yielding paths to Python files and Jupyter notebooks.
    """
    if blacklist is None:
        blacklist = [".venv"]
    allowed_extensions = [".py", ".ipynb"]
    yield from walk_files(
        root_dir=root_dir, extensions=set(allowed_extensions), blacklist=blacklist
    )


def walk_yaml_files(
    root_dir: str, blacklist: Optional[list[str]] = None
) -> Generator[str, None, None]:
    """
    Walk through all YAML files in a directory, optionally skipping blacklisted folders.
    :param root_dir: The base directory to start the search.
    :param blacklist: A list of folder names to skip. Defaults to ['.venv'].
    :return: A generator yielding paths to YAML files.
    """
    if blacklist is None:
        blacklist = [".venv"]
    allowed_extensions = [".yaml", ".yml"]
    yield from walk_files(
        root_dir=root_dir, extensions=set(allowed_extensions), blacklist=blacklist
    )


def walk_json_files(
    root_dir: str, blacklist: Optional[list[str]] = None
) -> Generator[str, None, None]:
    """
    Walk through all JSON files in a directory, optionally skipping blacklisted folders.
    :param root_dir: The base directory to start the search.
    :param blacklist: A list of folder names to skip. Defaults to ['.venv'].
    :return: A generator yielding paths to JSON files.
    """
    if blacklist is None:
        blacklist = [".venv"]
    allowed_extensions = [".json"]
    yield from walk_files(
        root_dir=root_dir, extensions=set(allowed_extensions), blacklist=blacklist
    )
