#!/usr/bin/env python3
"""Validate an untrusted workflow artifact tarball before extraction.

Rejects absolute paths, parent-directory traversal, ``.git`` entries, symlinks/hardlinks, and
special files. Exit 0 only for a safe archive of regular files/directories.
"""

from __future__ import annotations

import os
import sys
import tarfile


def validate(path: str) -> list[str]:
    bad: list[str] = []
    try:
        with tarfile.open(path, "r:gz") as tf:
            for member in tf.getmembers():
                name = member.name
                norm = os.path.normpath(name)
                if not (member.isdir() or member.isfile()):
                    bad.append("special:" + name)
                    continue
                if name.startswith("/") or norm == ".." or norm.startswith("../"):
                    bad.append("path:" + name)
                elif ".git" in norm.split("/"):
                    bad.append("git:" + name)
    except Exception as exc:  # noqa: BLE001 - fail closed with a clear error
        return [f"invalid archive: {exc}"]
    return bad


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: validate_artifact_tar.py <archive.tar.gz>", file=sys.stderr)
        return 2
    bad = validate(argv[1])
    if bad:
        print("artifact contains unsafe entries: " + "; ".join(bad[:10]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
