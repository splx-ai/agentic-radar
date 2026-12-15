import os
from typing import Generator, Optional


def is_within_directory(directory: str, path: str) -> bool:
    """
    Check whether ``path`` resolves to a location inside ``directory``.

    Both paths are resolved with :func:`os.path.realpath`, so a symlink that
    points outside of ``directory`` is reported as not contained. This is used
    to keep the analyzers from reading files outside the user-provided input
    directory.
    """
    real_directory = os.path.realpath(directory)
    real_path = os.path.realpath(path)
    try:
        return os.path.commonpath([real_directory, real_path]) == real_directory
    except ValueError:
        # Paths on different Windows drives can never be contained.
        return False


def walk_files(
    root_dir: str, extensions: set[str], blacklist: Optional[list[str]] = None
) -> Generator[str, None, None]:
    if blacklist is None:
        blacklist = [".venv"]
    for root, dirs, files in os.walk(root_dir):
        # Remove blacklisted directories from the search
        dirs[:] = [d for d in dirs if d not in blacklist]
        for file in files:
            _, file_ext = os.path.splitext(file)
            # Only yield files with certain extensions
            if file_ext in extensions:
                file_path = os.path.join(root, file)
                # Skip files that resolve outside of root_dir via symlinks
                if is_within_directory(root_dir, file_path):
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
