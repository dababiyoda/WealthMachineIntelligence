"""An append-only file's unfinished last line: set it aside, never guess at it."""
import os


def cut_unfinished_line(path: str, start: int = 0) -> None:
    """Move bytes after the last newline (from `start`) into `<path>.torn` and cut them off.

    Call it only while holding the file's write lock: then no writer is still at it,
    the append was interrupted, and its caller was never told it succeeded."""
    with open(path, "r+b") as fh:
        fh.seek(start)
        tail = fh.read()
        whole = tail.rfind(b"\n") + 1
        if whole == len(tail):
            return
        with open(path + ".torn", "ab") as torn:
            torn.write(tail[whole:] + b"\n")
            torn.flush()
            os.fsync(torn.fileno())
        fh.truncate(start + whole)
        fh.flush()
        os.fsync(fh.fileno())
