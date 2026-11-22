import logging
import unittest

from mini_log_record_loss_counter import LossCountingHandler, LossSummary


class _RecordingHandler(logging.Handler):
    """Collects records in memory; can be told to fail on chosen records."""

    def __init__(self, fail_on=None):
        super().__init__()
        self.records = []
        self.fail_on = fail_on or (lambda record: False)
        self.flush_calls = 0
        self.close_calls = 0

    def emit(self, record):
        if self.fail_on(record):
            raise OSError("sink is closed")
        self.records.append(record)

    def flush(self):
        self.flush_calls += 1

    def close(self):
        self.close_calls += 1
        super().close()


def _make_record(msg="hello"):
    return logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=(),
        exc_info=None,
    )


class LossCountingHandlerTests(unittest.TestCase):
    def test_rejects_non_handler(self):
        with self.assertRaises(TypeError):
            LossCountingHandler("not a handler")

    def test_rejects_non_positive_summary_every(self):
        with self.assertRaises(ValueError):
            LossCountingHandler(_RecordingHandler(), summary_every=0)
        with self.assertRaises(ValueError):
            LossCountingHandler(_RecordingHandler(), summary_every=-3)

    def test_rejects_non_int_summary_every(self):
        with self.assertRaises(TypeError):
            LossCountingHandler(_RecordingHandler(), summary_every=2.5)
        with self.assertRaises(TypeError):
            LossCountingHandler(_RecordingHandler(), summary_every=True)

    def test_successful_records_pass_through_uncounted(self):
        inner = _RecordingHandler()
        handler = LossCountingHandler(inner, summary_every=2)
        handler.emit(_make_record("a"))
        handler.emit(_make_record("b"))
        self.assertEqual([r.getMessage() for r in inner.records], ["a", "b"])
        self.assertEqual(handler.total_lost, 0)

    def test_loss_below_threshold_is_counted_but_not_emitted(self):
        inner = _RecordingHandler(fail_on=lambda r: r.getMessage() == "bad")
        handler = LossCountingHandler(inner, summary_every=3)
        handler.emit(_make_record("bad"))
        handler.emit(_make_record("good"))
        self.assertEqual(handler.total_lost, 1)
        self.assertEqual(len(inner.records), 1)
        self.assertEqual(inner.records[0].getMessage(), "good")

    def test_summary_emitted_when_threshold_reached(self):
        inner = _RecordingHandler(fail_on=lambda r: r.getMessage() == "bad")
        handler = LossCountingHandler(inner, summary_every=2)
        handler.emit(_make_record("bad"))
        handler.emit(_make_record("bad"))
        self.assertEqual(len(inner.records), 1)
        summary_record = inner.records[0]
        self.assertEqual(summary_record.levelno, logging.WARNING)
        self.assertEqual(
            summary_record.getMessage(),
            "log handler lost 2 record(s); 2 total",
        )
        self.assertEqual(summary_record.loss_summary, LossSummary(lost=2, total_lost=2))
        self.assertEqual(handler.total_lost, 2)

    def test_window_resets_after_summary(self):
        inner = _RecordingHandler(fail_on=lambda r: r.getMessage() == "bad")
        handler = LossCountingHandler(inner, summary_every=2)
        for _ in range(4):
            handler.emit(_make_record("bad"))
        # Two windows of two losses, so two summaries.
        self.assertEqual(len(inner.records), 2)
        self.assertEqual(inner.records[0].loss_summary, LossSummary(lost=2, total_lost=2))
        self.assertEqual(inner.records[1].loss_summary, LossSummary(lost=2, total_lost=4))
        self.assertEqual(handler.total_lost, 4)

    def test_failing_summary_does_not_escape_or_recount(self):
        # The sink fails for everything, including the summary record.
        inner = _RecordingHandler(fail_on=lambda r: True)
        handler = LossCountingHandler(inner, summary_every=1)
        handler.emit(_make_record("bad"))
        # The summary attempt failed silently; the lifetime count stands.
        self.assertEqual(handler.total_lost, 1)
        self.assertEqual(inner.records, [])
        # A later loss opens a fresh window rather than replaying the old one.
        handler.emit(_make_record("bad"))
        self.assertEqual(handler.total_lost, 2)

    def test_flush_and_close_delegate(self):
        inner = _RecordingHandler()
        handler = LossCountingHandler(inner)
        handler.flush()
        self.assertEqual(inner.flush_calls, 1)
        handler.close()
        self.assertEqual(inner.close_calls, 1)

    def test_wraps_real_logger(self):
        inner = _RecordingHandler(fail_on=lambda r: r.getMessage() == "bad")
        handler = LossCountingHandler(inner, summary_every=1)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger = logging.getLogger("mini_loss_test_logger")
        logger.handlers = [handler]
        logger.setLevel(logging.INFO)
        logger.propagate = False
        try:
            logger.info("bad")
            logger.info("good")
        finally:
            logger.handlers = []
        self.assertEqual(handler.total_lost, 1)
        messages = [r.getMessage() for r in inner.records]
        self.assertEqual(
            messages,
            [
                "log handler lost 1 record(s); 1 total",
                "good",
            ],
        )

    def test_properties_expose_configuration(self):
        inner = _RecordingHandler()
        handler = LossCountingHandler(inner, summary_every=7)
        self.assertIs(handler.wrapped, inner)
        self.assertEqual(handler.summary_every, 7)
        self.assertEqual(handler.total_lost, 0)


if __name__ == "__main__":
    unittest.main()
