"""Central logging set-up for the backend (standard library only).

All backend modules log through loggers named "backend.*"
(logging.getLogger(__name__)). setup_logging() attaches a console
handler and, if enabled, a rotating file handler to the "backend"
logger. It can be called any number of times (module reload, tests,
uvicorn --reload): handlers it added earlier are removed first, so
messages are never written twice.

Never pass passwords, API keys or other secrets to a logger.
"""

import logging
import sys
from logging.handlers import RotatingFileHandler

APP_LOGGER_NAME = "backend"

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# Rotate at 5 MB and keep 3 old files (backend.log.1 .. backend.log.3)
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 3

# Marks handlers created here, so a repeated set-up can find them
_HANDLER_MARK = "_smart_home_handler"


def _remove_own_handlers(logger):
    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            logger.removeHandler(handler)
            handler.close()


def _mark(handler, formatter):
    handler.setFormatter(formatter)
    setattr(handler, _HANDLER_MARK, True)
    return handler


def setup_logging(settings):
    """Configure the "backend" logger from Settings and return it."""

    logger = logging.getLogger(APP_LOGGER_NAME)
    _remove_own_handlers(logger)

    logger.setLevel(settings.log_level)
    # Do not also pass records to the root logger: that would print
    # them twice if anything else configures root handlers.
    logger.propagate = False

    formatter = logging.Formatter(LOG_FORMAT, DATE_FORMAT)
    logger.addHandler(_mark(logging.StreamHandler(sys.stderr), formatter))

    if settings.log_to_file:
        try:
            settings.log_dir.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                settings.log_path,
                maxBytes=LOG_MAX_BYTES,
                backupCount=LOG_BACKUP_COUNT,
                encoding="utf-8",
            )
        except OSError as error:
            # Keep the backend running with console logging only
            logger.warning(
                "File logging disabled: cannot write to %s (%s).",
                settings.log_path, error,
            )
        else:
            logger.addHandler(_mark(file_handler, formatter))

    return logger
