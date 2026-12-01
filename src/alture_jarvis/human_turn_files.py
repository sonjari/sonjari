"""Hold local directory handles across I/O. POSIX child operations are relative to the fd."""
import os
import stat
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path


def identity(st):
    return [st.st_dev, st.st_ino]


def redirected(st):
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


class PinnedFolder:
    def __init__(self, path, stack):
        self.path = Path(path)
        self.fd = None
        self.chain = []
        for part in (*reversed(self.path.parents), self.path):
            if os.name == "nt":
                import _winapi
                metadata = part.lstat()
                if part == self.path:
                    import msvcrt
                    # Open the directory itself without following a reparse point.
                    self.handle = _winapi.CreateFile(str(part), 0xA1, 3, 0, 3, 0x02200000, 0)
                    fd = msvcrt.open_osfhandle(self.handle, os.O_RDONLY)
                    stack.callback(os.close, fd)
                    if identity(os.fstat(fd)) != identity(metadata):
                        raise ValueError("directory_changed")
            else:
                flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
                self.fd = os.open(part.name if self.fd is not None else part, flags, dir_fd=self.fd)
                stack.callback(os.close, self.fd)
                metadata = os.fstat(self.fd)
            if redirected(metadata) or not stat.S_ISDIR(metadata.st_mode) or (part == self.path and not metadata.st_ino):
                raise PermissionError("path_not_granted")
            self.chain.append((part, identity(metadata)))
        self.verify()

    def verify(self):
        for path, expected in self.chain:
            st = path.lstat()
            if redirected(st) or identity(st) != expected:
                raise ValueError("directory_changed")

    def child(self, name):
        if not name or Path(name).name != name or name in {".", ".."}:
            raise ValueError("invalid_filename")
        return self.path / name if self.fd is None else name

    def entries(self):
        if self.fd is None:
            from .human_turn_winfile import entries
            yield from entries(self.handle)
        else:
            with os.scandir(self.fd) as entries:
                for entry in entries:
                    yield entry.name

    def metadata(self, name):
        if self.fd is None:
            from .human_turn_winfile import relative_fd
            fd = relative_fd(self.handle, name, attributes_only=True)
            try:
                return os.fstat(fd)
            finally:
                os.close(fd)
        return os.stat(self.child(name), dir_fd=self.fd, follow_symlinks=False)

    @contextmanager
    def reader(self, name):
        st = self.metadata(name)
        if redirected(st) or not stat.S_ISREG(st.st_mode):
            raise PermissionError("path_not_granted")
        if os.name == "nt":
            from .human_turn_winfile import relative_fd
            fd = relative_fd(self.handle, name)
        else:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
        with os.fdopen(fd, "rb") as stream:
            if identity(os.fstat(fd)) != identity(st):
                raise ValueError("file_changed")
            self.verify()
            yield stream
            self.verify()

    @contextmanager
    def staging(self, authorize):
        name = ".human-turn-" + uuid.uuid4().hex + ".tmp"
        authorize(self.path / name, "write")
        if os.name == "nt":
            from .human_turn_winfile import staging
            with staging(self.handle, name) as result:
                yield result
            return
        fd = os.open(self.child(name), os.O_CREAT | os.O_EXCL | os.O_WRONLY |
                     getattr(os, "O_BINARY", 0), 0o600, dir_fd=self.fd)
        try:
            with os.fdopen(os.dup(fd), "w", encoding="utf-8", newline="\n") as writer:
                yield (name, fd), writer
        finally:
            try:
                if identity(self.metadata(name)) == identity(os.fstat(fd)):
                    os.unlink(name, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            finally:
                os.close(fd)

    @contextmanager
    def publish(self, temp, review_id, authorize):
        self.verify()
        for number in range(1000):
            suffix = f"-{number}" if number else ""
            name = f"이사-{review_id}{suffix}.txt"
            authorize(self.path / name, "write")
            try:
                if self.fd is None:
                    temp.rename(name)
                else:
                    source_name, source_fd = temp
                    expected = identity(os.fstat(source_fd))
                    if identity(self.metadata(source_name)) != expected:
                        raise ValueError("file_changed")
                    os.link(source_name, name, src_dir_fd=self.fd, dst_dir_fd=self.fd, follow_symlinks=False)
            except FileExistsError:
                continue
            try:
                if self.fd is not None and identity(self.metadata(name)) != expected:
                    raise ValueError("file_changed")
                self.verify()
                yield str(self.path / name)
            except BaseException:
                if self.fd is not None and identity(self.metadata(name)) == expected:
                    os.unlink(name, dir_fd=self.fd)
                raise
            if self.fd is None:
                temp.published = True
            return
        raise ValueError("output_conflict")


@contextmanager
def pinned(path):
    with ExitStack() as stack:
        yield PinnedFolder(path, stack)


@contextmanager
def card_commit_lock(database, ident):
    """Coordinate the final state check, publication and save across backend processes."""
    # Only ids already found in the DB enter here. A bounded set of locks survives restarts.
    slot = int(ident[:2], 16) % 64
    with (database.parent / f".turn-lock-{slot}").open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield  # Closing the descriptor releases the lock, including on process exit.
