"""Exclusive wall times. A scope belongs to one job or foreground browser call."""
from contextlib import ContextDecorator, ExitStack, suppress
from contextvars import ContextVar
from functools import wraps
from threading import Lock
from time import perf_counter_ns


class Timeline:
    def __init__(self, phase):
        self.phase = phase
        self.start = perf_counter_ns()
        self.totals = {}
        self.lock = Lock()
        self.parallel = {}
        self.in_flight = {}

    def switch(self, phase):
        with self.lock:
            now = perf_counter_ns()
            old = self.phase
            self.totals[old] = self.totals.get(old, 0) + now - self.start
            self.phase, self.start = phase, now
            return old

    def parallel_phase(self, name):
        stack = ExitStack()
        token = object()
        with suppress(Exception), self.lock:
            self.in_flight[token] = (name, perf_counter_ns())
            def finish():
                with suppress(Exception), self.lock:
                    _, started = self.in_flight.pop(token)
                    self.parallel[name] = self.parallel.get(name, 0) + perf_counter_ns() - started
            stack.callback(finish)
        return stack

    def milliseconds(self):
        with self.lock:
            totals = self.totals.copy()
            now = perf_counter_ns()
            totals[self.phase] = totals.get(self.phase, 0) + now - self.start
            totals.update(self.parallel)
            for name, start in self.in_flight.values():
                totals[name] = totals.get(name, 0) + now - start
            return {name: round(ns / 1_000_000) for name, ns in totals.items()}


class _Phase(ContextDecorator):
    def __init__(self, stages, name):
        self.stages = stages
        self.name = name

    def _recreate_cm(self):
        return _Phase(self.stages, self.name)

    def __enter__(self):
        self.previous = self.stages.switch(self.name)

    def __exit__(self, *exc):
        if self.previous is not None:
            self.stages.switch(self.previous)


class Stages:
    def __init__(self, name):
        self.current = ContextVar(name, default=None)

    def bind(self, timeline):
        stack = ExitStack()
        stack.callback(self.current.reset, self.current.set(timeline))
        return stack

    def switch(self, phase):
        clock = self.current.get()
        if clock is not None:
            with suppress(Exception):
                return clock.switch(phase)

    def phase(self, name):
        return _Phase(self, name)


job = Stages("job_stages")
browser = Stages("browser_stages")
_report = ContextVar("browser_timing_report", default=None)
_last = ContextVar("last_gateway_timing", default=None)


def new_clock(phase):
    with suppress(Exception):
        return Timeline(phase)


def browser_call(function):
    @wraps(function)
    def measured(*args, **kwargs):
        sink = _report.get()
        if sink is None or browser.current.get() is not None:
            return function(*args, **kwargs)
        clock = new_clock("other")
        with browser.bind(clock):
            try:
                return function(*args, **kwargs)
            finally:
                with suppress(Exception):
                    sink(clock.milliseconds())
    return measured


def measure_tool(function):
    @wraps(function)
    def measured(gateway, spec, arguments, *, job_id, **kwargs):
        _last.set(None)
        if not spec.name.startswith("browser_"):
            return function(gateway, spec, arguments, job_id=job_id, **kwargs)
        reports = []
        token = _report.set(reports.append)
        try:
            return function(gateway, spec, arguments, job_id=job_id, **kwargs)
        finally:
            _report.reset(token)
            if reports:
                with suppress(Exception):
                    times = {}
                    for report in reports:
                        for name, ms in report.items():
                            times[name] = times.get(name, 0) + ms
                    _last.set((job_id, spec.name, times))
                    gateway.events.publish("browser_stage_times", {"job_id": job_id, "tool": spec.name, "_stage_ms": times})
    return measured


def take_tool_times(job_id, name):
    last = _last.get()
    _last.set(None)
    if last and last[:2] == (job_id, name):
        return last[2]
