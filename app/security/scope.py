"""Request-local security scope. Legacy synthetic demo remains unscoped."""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

_workspace: ContextVar[Path | None] = ContextVar("ca360_workspace", default=None)
_actor: ContextVar[str | None] = ContextVar("ca360_actor", default=None)


@contextmanager
def firm_scope(root: Path, username: str):
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    workspace_token = _workspace.set(root)
    actor_token = _actor.set(username)
    try:
        yield
    finally:
        _actor.reset(actor_token)
        _workspace.reset(workspace_token)


def workspace() -> Path | None:
    return _workspace.get()


def actor() -> str | None:
    return _actor.get()


def directory(name: str, legacy: Path) -> Path:
    root = workspace()
    return root / name if root is not None else legacy


def file_within(path: Path, name: str) -> bool:
    """In the isolated API reject database file pointers outside the scoped area."""
    root = workspace()
    if root is None:
        return True
    try:
        return path.resolve().is_relative_to((root / name).resolve())
    except OSError:
        return False
