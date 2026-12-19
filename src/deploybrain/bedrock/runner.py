"""Run the live SDK in a disposable process bounded by the original wall-clock budget."""

import logging
import multiprocessing

from deploybrain.ingestion.ports_impl import SystemClock

from .budget import Blocked, ledger_path, reserve, settle
from .nova import NovaClient
from .pilot import execute, preflight, prepare


def unknown(reason):
    return {"state": "needs_review", "reason": reason, "requests": None, "estimated_nanos": None}


def _worker(sender, action, deadline, pilot):
    # Even DEBUG SDK logging can include the entire request and signed headers.
    logging.disable(logging.CRITICAL)
    clock = SystemClock()
    with sender:
        try:
            if clock.monotonic() >= deadline:
                report = unknown("deadline")
            else:
                client = NovaClient()
                report = execute(action, client, clock, deadline, pilot)
        except Exception:
            report = unknown("provider_unavailable")
        sender.send(report)


def bounded(action, clock, deadline, pilot):
    # Socket timeouts alone do not bound DNS, credential refresh or a trickling read.
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_worker, args=(sender, action, deadline, pilot))
    with receiver, sender:
        process.start()
        sender.close()
        try:
            if receiver.poll(max(0, deadline - clock.monotonic())):
                result = receiver.recv()
                if clock.monotonic() < deadline:
                    return result
            return unknown("deadline")
        finally:
            if process.is_alive():
                process.kill()
            process.join()
            process.close()


def run(action: str, authorized: bool) -> dict:
    if action == "preflight":
        return preflight()
    if authorized is not True:
        raise Blocked("authorization_required")
    pilot = prepare() if action == "investigate" else None
    path = ledger_path()
    clock = SystemClock()
    deadline = clock.monotonic() + 45
    key = reserve(path, action, clock.now())
    try:
        report = bounded(action, clock, deadline, pilot)
    except Exception:
        report = unknown("worker_unavailable")
    return settle(path, key, action, report)
