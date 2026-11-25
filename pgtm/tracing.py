"""Optional Braintrust tracing for every Parallel API call (task_run, search, extract, beta.findall).

Enabled only when BRAINTRUST_API_KEY is set and the `braintrust` package is installed
(`pip install -e ".[observability]"`). Otherwise everything here is a no-op.

Each CLI invocation becomes one root trace ("pgtm <args>"); each Parallel SDK call
becomes a child span with its input, output, latency, errors, and Parallel ids
(run_id, processor, findall_id) as metadata.
"""
from __future__ import annotations

import contextlib
import os
import sys
from typing import Any

_bt = None  # braintrust module once initialised


def _enabled() -> bool:
    return _bt is not None


def init() -> bool:
    """Initialise the Braintrust logger. Returns True if tracing is active."""
    global _bt
    if _bt is not None:
        return True
    from dotenv import load_dotenv

    load_dotenv(override=True)  # same precedence as get_client(): the project's .env wins
    if not os.environ.get("BRAINTRUST_API_KEY"):
        return False
    try:
        import braintrust
    except ImportError:
        print("BRAINTRUST_API_KEY is set but `braintrust` isn't installed: pip install -e '.[observability]'",
              file=sys.stderr)
        return False
    braintrust.init_logger(project=os.environ.get("BRAINTRUST_PROJECT", "parallel-gtm-engine"))
    _bt = braintrust
    return True


def flush() -> None:
    if _bt is not None:
        _bt.flush()


def _plain(obj: Any) -> Any:
    """SDK objects are Pydantic models; log plain dicts."""
    if hasattr(obj, "model_dump"):
        try:
            return obj.model_dump()
        except Exception:
            return repr(obj)
    return obj


def _metadata(path: str, args: tuple, kwargs: dict, result: Any = None) -> dict:
    md: dict[str, Any] = {"parallel_api": path}
    for k in ("processor", "mode", "api_timeout"):
        if k in kwargs:
            md[k] = kwargs[k]
    if path.endswith(".result") and args:
        md["run_id"] = args[0]
    r = _plain(result)
    if isinstance(r, dict):
        for k in ("run_id", "findall_id", "status"):
            if k in r:
                md[k] = r[k]
    return md


class _Traced:
    """Transparent proxy: attribute access recurses, callables get wrapped in a span."""

    def __init__(self, target: Any, path: str = ""):
        object.__setattr__(self, "_target", target)
        object.__setattr__(self, "_path", path)

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._target, name)
        path = f"{self._path}.{name}" if self._path else name
        if callable(attr):
            return self._wrap(attr, path)
        if name.startswith("_") or isinstance(attr, (str, int, float, bool, bytes, type(None))):
            return attr
        return _Traced(attr, path)

    @staticmethod
    def _wrap(fn, path: str):
        def call(*args, **kwargs):
            with _bt.start_span(name=f"parallel.{path}", type="tool") as span:
                span.log(input={"args": [_plain(a) for a in args], "kwargs": {k: _plain(v) for k, v in kwargs.items()}},
                         metadata=_metadata(path, args, kwargs))
                try:
                    out = fn(*args, **kwargs)
                except Exception as e:  # logged on the span, then re-raised unchanged
                    span.log(error=f"{type(e).__name__}: {e}")
                    raise
                span.log(output=_plain(out), metadata=_metadata(path, args, kwargs, out))
                return out

        return call


def wrap_client(client: Any) -> Any:
    """Return `client` unchanged when tracing is off, else a traced proxy with the same interface."""
    return _Traced(client) if _enabled() else client


@contextlib.contextmanager
def root_span(argv: list[str]):
    """One trace per CLI invocation. No-op when tracing is off."""
    if not _enabled():
        yield
        return
    with _bt.start_span(name=f"pgtm {' '.join(argv)}".strip(), type="task") as span:
        span.log(input={"argv": argv})
        try:
            yield
        except SystemExit as e:
            span.log(metadata={"exit": str(e.code)})
            raise
        except Exception as e:
            span.log(error=f"{type(e).__name__}: {e}")
            raise
    flush()
