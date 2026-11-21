"""Count log records dropped by a wrapped handler and emit periodic summaries.

A logging handler can raise while handling a record: the stream may be closed,
the socket may be gone, the disk may be full. ``logging.Handler.handle`` swallows
that exception and calls ``handleError``, so the record is silently lost. This
module wraps another handler and counts those losses, then writes a single
summary record through the same handler once a threshold is reached.

Design decision: the summary is emitted *through the wrapped handler* rather
than through a separate sink. That keeps the library dependency-free and means
the summary lands wherever the application's logs already go. The trade-off is
that if the wrapped handler is broken for all records, the summary is lost too;
the counter is still reset at the attempt so the next summary window starts
clean.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

__all__ = ["LossCountingHandler", "LossSummary"]


@dataclass(frozen=True)
class LossSummary:
    """Immutable snapshot of how many records were dropped in one window.

    ``lost`` is the number of records the wrapped handler failed to handle
    since the previous summary. ``total_lost`` is the lifetime count for this
    handler instance, which lets a reader see whether loss is ongoing or was
    a one-off burst.
    """

    lost: int
    total_lost: int


class LossCountingHandler(logging.Handler):
    """Wrap a handler and count records it fails to handle.

    Parameters
    ----------
    wrapped:
        The handler that actually writes records. It must be a
        ``logging.Handler``; anything else raises ``TypeError`` at
        construction time rather than failing later inside ``emit``.
    summary_every:
        Emit one summary record after this many losses. Must be a positive
        integer. Defaults to 100.
    level:
        Level for the wrapper itself. Defaults to ``NOTSET`` so the wrapper
        inherits the logger's effective level and does not filter records
        before the wrapped handler sees them.

    The wrapper is a real handler: install it with ``addHandler`` and remove
    the wrapped handler from the logger, otherwise records are handled twice.
    """

    def __init__(
        self,
        wrapped: logging.Handler,
        summary_every: int = 100,
        level: int = logging.NOTSET,
    ) -> None:
        if not isinstance(wrapped, logging.Handler):
            raise TypeError(
                "wrapped must be a logging.Handler, got %r" % (type(wrapped).__name__,)
            )
        if not isinstance(summary_every, int) or isinstance(summary_every, bool):
            raise TypeError("summary_every must be an int")
        if summary_every <= 0:
            raise ValueError("summary_every must be positive")

        super().__init__(level=level)
        self._wrapped = wrapped
        self._summary_every = summary_every
        self._lock = threading.Lock()
        self._lost_since_summary = 0
        self._total_lost = 0

    @property
    def wrapped(self) -> logging.Handler:
        """The handler this instance delegates to."""

        return self._wrapped

    @property
    def summary_every(self) -> int:
        """Number of losses that triggers a summary record."""

        return self._summary_every

    @property
    def total_lost(self) -> int:
        """Lifetime number of records lost by the wrapped handler."""

        with self._lock:
            return self._total_lost

    def emit(self, record: logging.LogRecord) -> None:
        """Delegate to the wrapped handler, counting a loss on failure.

        The wrapped handler's own ``emit`` is called directly rather than
        ``handle``, because ``handle`` would apply the wrapped handler's level
        filter a second time and would also swallow the exception we need to
        see. Formatting and stream errors both surface here.
        """

        try:
            self._wrapped.emit(record)
        except Exception:  # noqa: BLE001 - any failure means the record is lost
            self._record_loss()

    def _record_loss(self) -> None:
        """Bump the counters and emit a summary when the window fills."""

        with self._lock:
            self._lost_since_summary += 1
            self._total_lost += 1
            lost = self._lost_since_summary
            total = self._total_lost
            if lost < self._summary_every:
                return
            # Reset before emitting so a failing summary cannot cause the
            # next window to include this one's losses again.
            self._lost_since_summary = 0

        self._emit_summary(lost, total)

    def _emit_summary(self, lost: int, total: int) -> None:
        """Write one summary record through the wrapped handler.

        A failure here is deliberately ignored: we are already in an error
        path, and raising would turn a counted loss into an uncounted one.
        """

        summary = LossSummary(lost=lost, total_lost=total)
        record = logging.LogRecord(
            name=self.name or "mini_log_record_loss_counter",
            level=logging.WARNING,
            pathname=__file__,
            lineno=0,
            msg="log handler lost %d record(s); %d total",
            args=(summary.lost, summary.total_lost),
            exc_info=None,
        )
        record.loss_summary = summary
        try:
            self._wrapped.emit(record)
        except Exception:  # noqa: BLE001 - summary failure must not escape
            pass

    def flush(self) -> None:
        """Flush the wrapped handler."""

        self._wrapped.flush()

    def close(self) -> None:
        """Close this wrapper and the handler it wraps."""

        try:
            self._wrapped.close()
        finally:
            super().close()
