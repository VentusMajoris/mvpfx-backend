import logging
from contextvars import ContextVar

TRACE_ID: ContextVar[str] = ContextVar("TRACE_ID", default="-")

class TraceIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, "trace_id"):
            record.trace_id = TRACE_ID.get("-")
        return True

def _attach_filter_to_logger_and_handlers(logger: logging.Logger, flt: logging.Filter):
    logger.addFilter(flt)
    for h in logger.handlers:
        h.addFilter(flt)

def setup_logging(level: int = logging.INFO):
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s trace_id=%(trace_id)s %(name)s %(message)s",
    )
    flt = TraceIdFilter()

    root = logging.getLogger()
    _attach_filter_to_logger_and_handlers(root, flt)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi", "sqlalchemy"):
        _attach_filter_to_logger_and_handlers(logging.getLogger(name), flt)

    return TRACE_ID