# logger

Minimal stdlib logging setup for Python projects — console + rotating file, one `init_logging()` call.

## Features

- Configures the root logger once at startup
- Console `StreamHandler` always active, on stdout unless you pass another stream
- Optional 5 MB `RotatingFileHandler` (3 backups)
- Optional redaction of secrets in everything those handlers write
- Optional time on console lines
- `get_logger(name)` — thin wrapper around `logging.getLogger`
- No dependencies beyond the stdlib

## Installation

Add it as a git dependency in `pyproject.toml`:

```toml
[project]
dependencies = ["logger"]

[tool.uv.sources]
# uv.lock pins the exact commit; upgrade with `uv lock --upgrade-package logger`.
logger = { git = "https://github.com/guidodinello/logger", branch = "main" }
```

A `file://` path only resolves on the machine that has the checkout, so CI and other
machines can't install it.

Requires Python 3.13+.

## Usage

Call `init_logging()` once at application startup (e.g. in `main()`), then use
`get_logger(__name__)` in every module:

```python
from logger import get_logger, init_logging
from pathlib import Path


def main() -> None:
    init_logging(log_file=Path("logs/app.log"), level="DEBUG")
    log = get_logger(__name__)
    log.info("started")
```

```python
# any other module
from logger import get_logger

log = get_logger(__name__)


def do_work() -> None:
    log.info("processing %d items", count)
```

### `init_logging(log_file, level, stream, *, console_time, redact)`

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `log_file` | `Path \| None` | `None` | Path for the rotating log file. Omit for console only. |
| `level` | `str` | `"INFO"` | Root log level (`"DEBUG"`, `"INFO"`, `"WARNING"`, …). |
| `stream` | `TextIO \| None` | `None` | Console stream. `None` means stdout. |
| `console_time` | `bool` | `False` | Start each console line with the time. File lines always have it. |
| `redact` | `Iterable[str \| re.Pattern]` | `()` | Regexes whose matches are replaced with `<redacted>`. |

In a CLI whose stdout is its output (a table, JSON for another program), pass
`stream=sys.stderr` so log lines never end up in that output:

```python
init_logging(stream=sys.stderr)
```

If the root logger already has handlers, `init_logging` adds none and leaves the level
alone, so it is safe to call in tests or libraries that call it themselves. `redact` is
the exception: it still applies to the handlers that are there.

### Time on console lines

Useful for a long-running service whose console output is collected as its log:

```python
init_logging(console_time=True)
```

### Hiding secrets

`redact` takes regexes, as strings or compiled. They apply to everything this package's
handlers write (message, arguments, traceback and stack), whichever logger the record
came from:

```python
import os
import re

from logger import TELEGRAM_BOT_TOKEN, init_logging

init_logging(redact=[TELEGRAM_BOT_TOKEN, re.escape(os.environ["API_KEY"])])
```

- A string is a **regex**. Wrap a literal secret in `re.escape`, or it may not match.
- A pattern that matches the empty string (`""`, `x*`) raises `ValueError` at startup,
  so an unset secret is noticed.
- `TELEGRAM_BOT_TOKEN` is a pattern that matches any bot token, not your token. It
  matches digits, `:` and 30 or more of `A-Z a-z 0-9 _ -`, so it can also hide
  something harmless of that shape.

**When something fails, the line is dropped, not printed.** By default, Python's logging
reports a failed line by printing its raw message and arguments to stderr. With
`redact`, a line that can't be formatted, redacted or written leaves only a notice like
this one:

```
logger: dropped a line after TypeError: INFO myapp.core (/app/myapp/core.py:12)
```

**Handlers that were already there.** When the root logger already has handlers,
`redact` changes them: their formatter is wrapped, and they report failures as above.
Patterns see what that formatter produces, including any color codes it adds.
Under pytest those are pytest's own handlers, which it keeps for the whole session, so
after one call with `redact`:

- `caplog.text` is redacted; `caplog.records` keeps the raw record.
- A log call with bad arguments no longer fails the test, later tests included. It
  prints the notice instead.

**Not covered:**

- Handlers added after `init_logging`, or given a new formatter after it.
- Handlers that don't write their formatter's output: those that send the record itself
  (Sentry's, for example) or hand it to another handler (`MemoryHandler`).
- A traceback that a handler renders itself from the record, such as Rich's
  `RichHandler(rich_tracebacks=True)`: the message line is redacted, the traceback and
  the exception text are not. `RichHandler` also raises a formatting error into the log
  call instead of printing the notice.
- Loggers with their own handlers.
- Uncaught exceptions that Python prints itself, and `print()`.

### Silencing noisy loggers

This needs no option. Raise a library's level to drop its routine lines:

```python
for name in ("httpx", "httpcore"):
    logging.getLogger(name).setLevel(logging.WARNING)
```

Or drop only some of them, here httpx's lines for Telegram polling:

```python
logging.getLogger("httpx").addFilter(
    lambda r: r.levelno != logging.INFO or "getUpdates" not in r.getMessage()
)
```

### A Telegram bot

```python
import logging
from pathlib import Path

from logger import TELEGRAM_BOT_TOKEN, get_logger, init_logging


def main() -> None:
    init_logging(
        log_file=Path("logs/bot.log"),
        console_time=True,
        redact=[TELEGRAM_BOT_TOKEN],  # httpx logs request URLs, which hold the token
    )
    # The bot polls with getUpdates, so drop those request lines.
    logging.getLogger("httpx").addFilter(
        lambda r: r.levelno != logging.INFO or "getUpdates" not in r.getMessage()
    )
    get_logger(__name__).info("bot started")
```

### Log format

```
INFO     myapp.core — console
2025-05-06 12:34:56 INFO     myapp.core — console with console_time=True
2025-05-06 12:34:56 INFO     myapp.core do_work:12 — log file
```

On a terminal, console lines are colored by level.

## Development

```bash
uv run ruff check --fix .   # lint
uv run pytest               # tests
```
