# mini_log_record_loss_counter

Wrap a logging handler and count the records it drops, emitting a periodic summary
record through the same handler.

```python
import logging

from mini_log_record_loss_counter import LossCountingHandler

sink = logging.StreamHandler()
handler = LossCountingHandler(sink, summary_every=50)

logger = logging.getLogger("app")
logger.addHandler(handler)
logger.setLevel(logging.INFO)

logger.info("this goes to the sink")
```

`LossCountingHandler` is a real `logging.Handler`. Install it with `addHandler` and
remove the handler it wraps from the logger, otherwise records are handled twice.

## Why this exists

`logging.Handler.handle` swallows exceptions raised by `emit` and routes them to
`handleError`, which by default prints to stderr and moves on. The record is gone and
nothing in the application notices. That is the right default for a logging library,
but it makes loss invisible: a full disk or a closed socket can quietly discard
everything while the counters you would normally watch stay flat.

This wrapper delegates `emit` to the handler it wraps and catches the failure itself,
so it can count it. When the count reaches `summary_every`, it writes one warning
record through the same handler and starts a new window. The lifetime count is
exposed as `total_lost`, so a reader can tell an ongoing problem from a one-off
burst.

The trade-off: the summary goes through the wrapped handler, not a separate sink.
That keeps the library dependency-free and puts the summary wherever your logs
already go. If the wrapped handler is broken for *all* records, the summary is lost
too. The counter is still reset at the attempt, so the next window starts clean
rather than replaying the same losses.

## The awkward edge

The summary record is emitted by calling the wrapped handler's `emit` directly,
not `handle`. That means the wrapped handler's own level filter is not applied to
the summary. If your wrapped handler is set to `ERROR` and the summary is a
`WARNING`, it will still be written. This is deliberate: a loss summary should not
be suppressed by the same filter that let the losses happen.

## API

- `LossCountingHandler(wrapped, summary_every=100, level=logging.NOTSET)`
  - `wrapped` must be a `logging.Handler`, otherwise `TypeError`.
  - `summary_every` must be a positive `int`, otherwise `ValueError` (or `TypeError`
    for non-ints).
  - `.wrapped` - the wrapped handler.
  - `.summary_every` - the configured threshold.
  - `.total_lost` - lifetime number of records lost.
  - `.flush()` and `.close()` delegate to the wrapped handler.
- `LossSummary(lost, total_lost)` - frozen dataclass attached to the summary record
  as `record.loss_summary`.

## Design notes

The window stores values eagerly rather than keeping running aggregates. Running
sums drift with floating point over long streams, and recomputing from a small
buffer is cheap enough that the drift is not worth the speed.

