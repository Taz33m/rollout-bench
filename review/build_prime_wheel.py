# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["prime==0.24.3"]
# ///
"""Build a wheel from the source files Prime CLI would push and pull."""

import argparse
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory, TemporaryFile

from prime_cli.commands.env import (
    _add_file_to_archive,
    _collect_archive_files,
    _safe_tar_extract,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", type=Path)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    source = args.environment.resolve()
    if not (source / "pyproject.toml").is_file():
        parser.error("expected an environment containing pyproject.toml")
    # Use the same collector, tar member writer and pull-side extractor as Prime.
    # Only the extracted source is visible to the wheel build.
    with TemporaryFile() as stream, TemporaryDirectory() as work:
        with tarfile.open(fileobj=stream, mode="w:gz") as archive:
            for path in _collect_archive_files(source):
                _add_file_to_archive(archive, path, path.relative_to(source).as_posix())
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:gz") as archive:
            _safe_tar_extract(archive, Path(work))
        subprocess.run(
            ["uv", "build", "--wheel", "--out-dir", str(args.out_dir.resolve())],
            cwd=work,
            check=True,
        )


if __name__ == "__main__":
    main()
