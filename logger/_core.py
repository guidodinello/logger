import contextlib
import logging
import re
import sys
from collections.abc import Iterable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Literal, TextIO

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

# A pattern that matches a Telegram bot token ("<bot id>:<secret>"), for `redact=`. The
# secret part repeats for tokens written back to back, where the first one's takes the
# next bot id with it.
TELEGRAM_BOT_TOKEN = re.compile(r"\d+(?::[A-Za-z0-9_-]{30,})+")

_5MB = 5 * 1024 * 1024

_CONSOLE_FMT = "%(levelname)-8s %(name)s — %(message)s"
_FILE_FMT = "%(asctime)s %(levelname)-8s %(name)s %(funcName)s:%(lineno)d — %(message)s"
_DATE_FMT = "%Y-%m-%d %H:%M:%S"

_COLORS = {
    logging.DEBUG: "\x1b[38;20m",
    logging.INFO: "\x1b[32m",
    logging.WARNING: "\x1b[33;20m",
    logging.ERROR: "\x1b[31;20m",
    logging.CRITICAL: "\x1b[31;1m",
}
_RESET = "\x1b[0m"


def _redact(text: str, patterns: tuple[re.Pattern[str], ...]) -> str:
    # Every pattern searches the original text: substituting one after another would
    # let a short match break a longer one and leave the rest of that secret behind.
    spans = sorted(match.span() for pattern in patterns for match in pattern.finditer(text))
    pieces, end = [], 0
    for start, stop in spans:
        if start >= end:
            pieces += [text[end:start], "<redacted>"]
        end = max(end, stop)
    return "".join([*pieces, text[end:]])


class _ColorFormatter(logging.Formatter):
    """Colors the line of a record, not the traceback under it."""

    def __init__(self, line_format: str) -> None:
        super().__init__(line_format, datefmt=_DATE_FMT)
        self._line_format = line_format

    def format(self, record: logging.LogRecord) -> str:
        color = _COLORS.get(record.levelno, "")
        formatter = logging.Formatter(color + self._line_format + _RESET, datefmt=_DATE_FMT)
        return formatter.format(record)

    def format_redacted(
        self, record: logging.LogRecord, patterns: tuple[re.Pattern[str], ...]
    ) -> str:
        # Redact the plain text, then color it: an escape code next to a secret can stop
        # a pattern from matching.
        text = _redact(super().format(record), patterns)
        line = _redact(self.formatMessage(record), patterns)
        # A match that reaches past the line leaves no boundary to end the color at.
        end = len(line) if text.startswith(line) else len(text)
        return _COLORS.get(record.levelno, "") + text[:end] + _RESET + text[end:]


class _RedactingFormatter(logging.Formatter):
    """Redacts what another formatter produced: message, args, traceback and stack."""

    def __init__(self, inner: logging.Formatter, patterns: tuple[re.Pattern[str], ...]) -> None:
        super().__init__()
        self.inner = inner
        self.patterns = patterns

    def format(self, record: logging.LogRecord) -> str:
        if isinstance(self.inner, _ColorFormatter):
            return self.inner.format_redacted(record, self.patterns)
        return _redact(self.inner.format(record), self.patterns)

    def formatMessage(self, record: logging.LogRecord) -> str:
        # Some handlers build the line from this, as Rich's does for an exception.
        return _redact(self.inner.formatMessage(record), self.patterns)

    def handle_error(self, record: logging.LogRecord) -> None:
        """Stand-in for Handler.handleError, which prints the raw message and args."""
        if not logging.raiseExceptions:
            return
        try:
            notice = _redact(
                f"logger: dropped a line after {type(sys.exception()).__name__}: "
                f"{record.levelname} {record.name} ({record.pathname}:{record.lineno})",
                self.patterns,
            )
        except Exception:  # noqa: BLE001 - a record can raise anything; never reach the caller
            notice = "logger: dropped a line"
        # A missing or closed stderr must not turn a log call into an error.
        with contextlib.suppress(Exception):
            sys.stderr.write(notice + "\n")


def _compile(redact: Iterable[str | re.Pattern[str]]) -> tuple[re.Pattern[str], ...]:
    if isinstance(redact, str):
        raise TypeError("redact takes a list of patterns, not a single string")
    patterns = tuple(re.compile(pattern) for pattern in redact)
    # The message leaves the pattern out: it may be a secret.
    if any(pattern.search("") for pattern in patterns):
        raise ValueError("a redact pattern matches the empty string (built from an empty value?)")
    return patterns


def _protect(handler: logging.Handler, patterns: tuple[re.Pattern[str], ...]) -> None:
    """Make `handler` redact its output and never print a record it failed to write."""
    formatter = handler.formatter
    if isinstance(formatter, _RedactingFormatter):
        formatter.patterns = tuple(dict.fromkeys(formatter.patterns + patterns))
    else:
        formatter = _RedactingFormatter(formatter or logging.Formatter(), patterns)
        handler.setFormatter(formatter)
    handler.handleError = formatter.handle_error


def init_logging(
    log_file: Path | None = None,
    level: LogLevel = "INFO",
    stream: TextIO | None = None,
    *,
    console_time: bool = False,
    redact: Iterable[str | re.Pattern[str]] = (),
) -> None:
    """Configure the root logger. Call once at application startup.

    Installs a console StreamHandler on `stream` (stdout when omitted) and, if
    log_file is given, a 5 MB RotatingFileHandler (3 backups). Pass
    `stream=sys.stderr` in a CLI whose stdout carries its results, so log lines
    never mix into them. `console_time=True` starts console lines with the time.

    Every match of a `redact` pattern (a regex, as a string or compiled) is
    replaced with `<redacted>` in each handler's output. A line that can't be
    formatted or written is dropped, with a notice on stderr that leaves out its
    message and arguments.

    If the root logger already has handlers, none are added and the level is not
    changed; `redact` still applies to the handlers that are there.
    """
    patterns = _compile(redact)
    root = logging.getLogger()
    if root.handlers:
        if patterns:
            for handler in root.handlers:
                _protect(handler, patterns)
        return

    def add(handler: logging.Handler, formatter: logging.Formatter) -> None:
        handler.setFormatter(formatter)
        if patterns:
            _protect(handler, patterns)
        root.addHandler(handler)

    console = sys.stdout if stream is None else stream
    console_format = f"%(asctime)s {_CONSOLE_FMT}" if console_time else _CONSOLE_FMT
    add(
        logging.StreamHandler(console),
        _ColorFormatter(console_format)
        if console.isatty()
        else logging.Formatter(console_format, datefmt=_DATE_FMT),
    )

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        add(
            RotatingFileHandler(log_file, maxBytes=_5MB, backupCount=3),
            logging.Formatter(_FILE_FMT, datefmt=_DATE_FMT),
        )

    root.setLevel(level.upper())


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
