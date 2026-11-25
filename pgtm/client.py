"""Return a real Parallel client, or the offline demo client with the same interface."""
from __future__ import annotations

import os


def get_client(demo: bool = False):
    if demo:
        from .demo import FakeParallel

        return FakeParallel()
    from dotenv import load_dotenv
    from parallel import Parallel

    load_dotenv(override=True)  # this project's .env wins over keys exported in the shell
    if not os.environ.get("PARALLEL_API_KEY"):
        raise SystemExit("Set PARALLEL_API_KEY in .env (get one at https://platform.parallel.ai), or run with --demo.")
    from . import tracing

    tracing.init()  # no-op unless BRAINTRUST_API_KEY is set
    return tracing.wrap_client(Parallel(api_key=os.environ["PARALLEL_API_KEY"]))
