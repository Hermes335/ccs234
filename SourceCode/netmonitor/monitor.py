"""Continuous (live) ping monitoring with latency, jitter and packet-loss series.

Each monitor sends one ICMP echo per interval to one authorized address until it
is stopped, the address is blocklisted, or the safety cap (MAX_DURATION) ends it.
Samples are kept in a bounded ring buffer, so memory use is fixed.

Jitter follows RFC 3550: J += (|D| - J) / 16, where D is the difference between
consecutive reply RTTs. Packet loss is computed over a sliding window of
confirmed attempts; local API errors are excluded as in core.statistics.
"""
from __future__ import annotations

from collections import deque
import threading
import time

from .core import Probe, timestamp

MAX_MONITORS = 8
MAX_SAMPLES = 3600            # one hour at 1 s
MAX_DURATION = 2 * 60 * 60    # seconds
INTERVALS_MS = (1000, 2000, 5000)
LOSS_WINDOW = 10              # samples in the rolling loss series
TIMEOUT_MS = 800


class Monitor:
    def __init__(self, ip, target, interval_ms, transport, is_blocked=lambda ip: False,
                 clock=time.time, sleep=None, max_duration=MAX_DURATION):
        if interval_ms not in INTERVALS_MS:
            raise ValueError("Choose an interval of 1, 2 or 5 seconds.")
        self.ip, self.target, self.interval_ms = ip, target, interval_ms
        self.transport, self.is_blocked, self.clock = transport, is_blocked, clock
        self.max_duration = max_duration
        self.started_at, self.started = timestamp(), clock()
        self.samples = deque(maxlen=MAX_SAMPLES)  # (epoch_ms, rtt|None, jitter|None, kind)
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.sleep = sleep or self.stop_event.wait
        self.stopped_reason = ""
        self.sequence = 0
        self.jitter = None
        self.last_rtt = None
        self.thread = None

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive() and not self.stop_event.is_set()

    def start(self):
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def stop(self, reason="Stopped by user."):
        if not self.stopped_reason:
            self.stopped_reason = reason
        self.stop_event.set()

    def record(self, probe):
        now_ms = int(self.clock() * 1000)
        with self.lock:
            if probe.status == "reply":
                rtt = float(probe.latency_ms)
                if self.last_rtt is not None:
                    delta = abs(rtt - self.last_rtt)
                    self.jitter = delta if self.jitter is None else self.jitter + (delta - self.jitter) / 16
                self.last_rtt = rtt
                self.samples.append((now_ms, rtt, self.jitter, "reply"))
            elif probe.status == "error":
                self.samples.append((now_ms, None, self.jitter, "error"))
            else:
                self.samples.append((now_ms, None, self.jitter, "lost"))

    def tick(self):
        if self.is_blocked(self.ip):
            self.stop(f"{self.ip} was added to the blocklist.")
            return False
        if self.clock() - self.started >= self.max_duration:
            self.stop(f"Reached the {self.max_duration // 3600} h safety limit.")
            return False
        self.sequence += 1
        try:
            probe = self.transport(self.ip, TIMEOUT_MS, self.sequence)
        except (OSError, TimeoutError) as exc:
            probe = Probe(self.sequence, "error", detail=str(exc))
        self.record(probe)
        return True

    def loop(self):
        while not self.stop_event.is_set():
            begun = self.clock()
            if not self.tick():
                break
            remaining = self.interval_ms / 1000 - (self.clock() - begun)
            if remaining > 0:
                self.sleep(remaining)

    def summary(self, window_s=None):
        with self.lock:
            rows = list(self.samples)
        if window_s:
            cutoff = (rows[-1][0] if rows else 0) - window_s * 1000
            rows = [r for r in rows if r[0] >= cutoff]
        replies = [r[1] for r in rows if r[3] == "reply"]
        attempted = sum(r[3] != "error" for r in rows)
        recent = [r for r in rows if r[3] != "error"][-LOSS_WINDOW:]
        last = rows[-1] if rows else None
        loss = 100 * (attempted - len(replies)) / attempted if attempted else None
        return {
            "ip": self.ip, "target": self.target, "interval_ms": self.interval_ms,
            "started_at": self.started_at, "running": self.running, "stopped_reason": self.stopped_reason,
            "samples": len(rows), "attempted": attempted, "received": len(replies),
            "errors": len(rows) - attempted,
            "current_ms": last[1] if last else None,
            "current_state": last[3] if last else None,
            "average_ms": sum(replies) / len(replies) if replies else None,
            "minimum_ms": min(replies) if replies else None,
            "maximum_ms": max(replies) if replies else None,
            "jitter_ms": rows[-1][2] if rows else None,
            "loss_percent": loss,
            "recent_loss_percent": 100 * sum(r[3] == "lost" for r in recent) / len(recent) if recent else None,
            "health": health(loss, self.jitter, sum(replies) / len(replies) if replies else None, attempted),
        }

    def series(self, since_ms=0):
        with self.lock:
            return [list(r) for r in self.samples if r[0] > since_ms]


def health(loss, jitter, average, attempted):
    """Project heuristics, labelled as such in the UI: good / fair / poor / down."""
    if not attempted:
        return "waiting"
    if loss is not None and loss >= 100:
        return "down"
    if (loss or 0) >= 5 or (average or 0) >= 100 or (jitter or 0) >= 30:
        return "poor"
    if (loss or 0) > 0 or (average or 0) >= 50 or (jitter or 0) >= 10:
        return "fair"
    return "good"


class MonitorManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.monitors = {}

    def start(self, monitor):
        with self.lock:
            current = self.monitors.get(monitor.ip)
            if current and current.running:
                raise ValueError(f"{monitor.ip} is already being monitored.")
            active = [m for m in self.monitors.values() if m.running]
            if len(active) >= MAX_MONITORS:
                raise ValueError(f"At most {MAX_MONITORS} live monitors can run at once. Stop one first.")
            self.monitors[monitor.ip] = monitor
        monitor.start()
        return monitor

    def stop(self, ip):
        with self.lock:
            monitor = self.monitors.get(ip)
        if monitor is None:
            raise ValueError(f"No live monitor for {ip}.")
        monitor.stop()

    def remove(self, ip):
        with self.lock:
            monitor = self.monitors.pop(ip, None)
        if monitor:
            monitor.stop()

    def stop_all(self):
        with self.lock:
            monitors = list(self.monitors.values())
        for monitor in monitors:
            monitor.stop("Application stopped.")

    def get(self, ip):
        with self.lock:
            return self.monitors.get(ip)

    def summaries(self):
        with self.lock:
            monitors = list(self.monitors.values())
        return [m.summary() for m in monitors]
