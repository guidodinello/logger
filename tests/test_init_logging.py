import io
import logging
import re
import subprocess
import sys

import pytest

from logger import TELEGRAM_BOT_TOKEN, get_logger, init_logging


@pytest.fixture(autouse=True)
def bare_root_logger():
    """init_logging is a no-op once the root logger has handlers."""
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    root.handlers.clear()
    yield
    for handler in root.handlers:
        handler.close()
    root.handlers[:] = saved_handlers
    root.setLevel(saved_level)


TIMESTAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d"

# Made up, and assembled here so that no token-shaped literal is committed.
SECRET = "Fake" * 9
TOKEN = "123456789" + ":" + SECRET


class Terminal(io.StringIO):
    def isatty(self):
        return True


def test_log_lines_go_to_the_given_stream(capsys):
    stream = io.StringIO()
    init_logging(stream=stream)

    get_logger("app").info("synced 3 products")

    assert stream.getvalue() == "INFO     app — synced 3 products\n"
    assert capsys.readouterr().out == ""


def test_log_lines_go_to_stdout_when_no_stream_is_given(capsys):
    init_logging()

    get_logger("app").warning("disk almost full")

    captured = capsys.readouterr()
    assert captured.out == "WARNING  app — disk almost full\n"
    assert captured.err == ""


def test_lines_below_the_level_are_dropped():
    stream = io.StringIO()
    init_logging(level="WARNING", stream=stream)

    get_logger("app").info("noise")
    get_logger("app").error("broken")

    assert stream.getvalue() == "ERROR    app — broken\n"


def test_a_second_call_does_not_add_a_second_handler():
    first, second = io.StringIO(), io.StringIO()
    init_logging(stream=first)
    init_logging(stream=second)

    get_logger("app").info("once")

    assert (first.getvalue(), second.getvalue()) == ("INFO     app — once\n", "")


def test_the_log_file_gets_a_timestamped_line(tmp_path):
    log_file = tmp_path / "logs" / "app.log"
    init_logging(log_file=log_file, stream=io.StringIO())

    get_logger("app").info("written to file")

    line = log_file.read_text()
    assert "INFO     app test_the_log_file_gets_a_timestamped_line:" in line
    assert line.endswith("— written to file\n")


def test_console_lines_are_colored_on_a_terminal():
    terminal = Terminal()
    init_logging(stream=terminal)

    get_logger("app").info("synced")

    assert terminal.getvalue() == "\x1b[32mINFO     app — synced\x1b[0m\n"


def test_on_a_terminal_only_the_line_is_colored_not_its_traceback():
    terminal = Terminal()
    init_logging(stream=terminal)

    try:
        raise ValueError("boom")
    except ValueError:
        get_logger("app").exception("sync failed")

    assert terminal.getvalue().startswith(
        "\x1b[31;20mERROR    app — sync failed\x1b[0m\nTraceback (most recent call last):\n"
    )
    assert terminal.getvalue().endswith("ValueError: boom\n")


def test_a_traceback_follows_its_line_as_the_stdlib_prints_it():
    stream = io.StringIO()
    init_logging(stream=stream)

    try:
        raise ValueError("boom")
    except ValueError:
        get_logger("app").exception("sync failed")

    output = stream.getvalue()
    assert output.startswith("ERROR    app — sync failed\nTraceback (most recent call last):\n")
    assert output.endswith("ValueError: boom\n")


def test_a_file_line_is_time_level_name_and_location(tmp_path):
    log_file = tmp_path / "app.log"
    init_logging(log_file=log_file, stream=io.StringIO())

    get_logger("app").info("saved")

    expected = (
        TIMESTAMP + r" INFO     app test_a_file_line_is_time_level_name_and_location:\d+ — saved\n"
    )
    assert re.fullmatch(expected, log_file.read_text())


@pytest.mark.parametrize(
    "stream_class, line_start", [(io.StringIO, ""), (Terminal, "\x1b[32m")], ids=["plain", "color"]
)
def test_console_time_starts_each_console_line_with_the_time(stream_class, line_start):
    stream = stream_class()
    init_logging(stream=stream, console_time=True)

    get_logger("app").info("synced")

    line_end = "\x1b[0m\n" if line_start else "\n"
    expected = re.escape(line_start) + TIMESTAMP + " INFO     app — synced" + re.escape(line_end)
    assert re.fullmatch(expected, stream.getvalue())


def log_in_message(log):
    log.info("using " + TOKEN)


def log_in_args(log):
    log.info("using %s", TOKEN)


def log_in_traceback(log):
    try:
        raise ValueError(TOKEN)
    except ValueError:
        log.exception("request failed")


def log_in_stack(log):
    # A real stack shows source lines, not values, so the record is built by hand.
    record = log.makeRecord(
        log.name, logging.INFO, "bot.py", 1, "here", (), None, sinfo="Stack: " + TOKEN
    )
    log.handle(record)


@pytest.mark.parametrize("stream_class", [io.StringIO, Terminal], ids=["plain", "color"])
@pytest.mark.parametrize("log_token", [log_in_message, log_in_args, log_in_traceback, log_in_stack])
def test_a_redacted_secret_reaches_neither_console_nor_file(stream_class, log_token, tmp_path):
    stream, log_file = stream_class(), tmp_path / "app.log"
    init_logging(log_file=log_file, stream=stream, redact=[TELEGRAM_BOT_TOKEN])

    log_token(get_logger("telegram.ext"))

    for output in (stream.getvalue(), log_file.read_text()):
        assert SECRET not in output
        assert "<redacted>" in output


@pytest.mark.parametrize(
    "text, shown",
    [
        (
            f"POST https://api.telegram.org/bot{TOKEN}/sendMessage",
            "POST https://api.telegram.org/bot<redacted>/sendMessage",
        ),
        (f"token={TOKEN}!", "token=<redacted>!"),
        ("chat 123456789: message sent", "chat 123456789: message sent"),
        (f"{TOKEN}{TOKEN}", "<redacted>"),
        (f"{TOKEN}-{TOKEN}", "<redacted>"),
        (f"{TOKEN}_{TOKEN}", "<redacted>"),
    ],
    ids=["url", "bare", "not a token", "joined", "joined by -", "joined by _"],
)
def test_the_telegram_pattern_hides_the_token_and_nothing_around_it(text, shown):
    stream = io.StringIO()
    init_logging(stream=stream, redact=[TELEGRAM_BOT_TOKEN])

    get_logger("httpx").info(text)

    assert stream.getvalue() == f"INFO     httpx — {shown}\n"


def test_patterns_from_a_generator_apply_to_every_line():
    stream = io.StringIO()
    init_logging(
        stream=stream, redact=(p for p in ["hunter2", re.compile("s3cret", re.IGNORECASE)])
    )

    get_logger("app").info("hunter2 S3CRET")
    get_logger("app").info("hunter2 again")

    assert stream.getvalue() == (
        "INFO     app — <redacted> <redacted>\nINFO     app — <redacted> again\n"
    )


@pytest.mark.parametrize(
    "patterns", [["pass", "password123"], ["password123", "pass"], ["passwo", "word123"]]
)
def test_overlapping_patterns_leave_no_part_of_either_match(patterns):
    stream = io.StringIO()
    init_logging(stream=stream, redact=patterns)

    get_logger("app").info("key=password123;")

    assert stream.getvalue() == "INFO     app — key=<redacted>;\n"


@pytest.mark.parametrize(
    "redact, error, message",
    [("hunter2", TypeError, "not a single string"), (["ok", "("], re.error, "unterminated")],
    ids=["bare string", "invalid regex"],
)
def test_bad_patterns_fail_at_startup_and_install_nothing(redact, error, message):
    with pytest.raises(error, match=message):
        init_logging(redact=redact)

    assert logging.getLogger().handlers == []


@pytest.mark.parametrize("logger_name", ["app", f"app.{TOKEN}"], ids=["plain", "token in name"])
def test_a_line_that_cannot_be_formatted_is_dropped_without_its_arguments(logger_name, capsys):
    stream = io.StringIO()
    init_logging(stream=stream, redact=[TELEGRAM_BOT_TOKEN])

    get_logger(logger_name).info("%d", TOKEN)

    shown_name = logger_name.replace(TOKEN, "<redacted>")
    notice = capsys.readouterr().err
    assert stream.getvalue() == ""
    assert notice.startswith(f"logger: dropped a line after TypeError: INFO {shown_name} (")
    assert notice.count("\n") == 1
    assert SECRET not in notice


def test_a_line_that_cannot_be_written_is_dropped_without_the_error_text(capsys):
    class BrokenStream(io.StringIO):
        def write(self, text):
            raise OSError("cannot write " + text)

    init_logging(stream=BrokenStream(), redact=[TELEGRAM_BOT_TOKEN])

    get_logger("app").info("using %s", TOKEN)

    notice = capsys.readouterr().err
    assert notice.startswith("logger: dropped a line after OSError: INFO app (")
    assert SECRET not in notice


def test_a_line_that_cannot_be_redacted_is_not_written(capsys):
    class BytesFormatter(logging.Formatter):
        def format(self, record):
            return record.getMessage().encode()

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(BytesFormatter())
    logging.getLogger().addHandler(handler)
    init_logging(redact=[TELEGRAM_BOT_TOKEN])

    get_logger("app").warning(TOKEN)

    notice = capsys.readouterr().err
    assert stream.getvalue() == ""
    assert notice.startswith("logger: dropped a line after TypeError: WARNING app (")
    assert SECRET not in notice


def test_a_dropped_line_whose_notice_cannot_be_built_still_gets_one(capsys):
    class Unprintable:
        def __str__(self):
            raise RuntimeError(TOKEN)

    stream = io.StringIO()
    init_logging(stream=stream, redact=[TELEGRAM_BOT_TOKEN])
    log = get_logger("app")
    record = log.makeRecord(Unprintable(), logging.INFO, "bot.py", 1, "here", (), None)

    log.handle(record)

    assert capsys.readouterr().err == "logger: dropped a line\n"
    assert stream.getvalue() == ""


@pytest.mark.parametrize("stderr", [None, "closed"])
def test_an_unusable_stderr_does_not_turn_a_dropped_line_into_an_error(stderr, monkeypatch):
    if stderr == "closed":
        stderr = io.StringIO()
        stderr.close()
    init_logging(stream=io.StringIO(), redact=[TELEGRAM_BOT_TOKEN])
    monkeypatch.setattr(sys, "stderr", stderr)

    get_logger("app").info("%d", TOKEN)


def test_no_notice_when_logging_exceptions_are_turned_off(monkeypatch, capsys):
    monkeypatch.setattr(logging, "raiseExceptions", False)
    init_logging(stream=io.StringIO(), redact=[TELEGRAM_BOT_TOKEN])

    get_logger("app").info("%d", TOKEN)

    assert capsys.readouterr().err == ""


def test_without_redact_the_stdlib_reports_a_bad_call(capsys):
    init_logging(stream=io.StringIO())

    get_logger("app").info("%d", "not a number")

    assert "--- Logging error ---" in capsys.readouterr().err


@pytest.mark.parametrize(
    "formatter, shown",
    [(logging.Formatter("custom %(message)s"), "custom <redacted>"), (None, "<redacted>")],
    ids=["own formatter", "no formatter"],
)
def test_redact_covers_the_handlers_the_root_logger_already_has(formatter, shown, capsys):
    root, stream = logging.getLogger(), io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(formatter)
    root.addHandler(handler)
    root.setLevel(logging.ERROR)

    init_logging(level="DEBUG", redact=[TELEGRAM_BOT_TOKEN])
    get_logger("app").error(TOKEN)
    get_logger("app").error("%d", TOKEN)

    assert stream.getvalue() == f"{shown}\n"
    assert (root.handlers, root.level) == ([handler], logging.ERROR)
    assert SECRET not in capsys.readouterr().err


def test_existing_handlers_are_left_alone_without_redact():
    handler = logging.StreamHandler(io.StringIO())
    formatter = logging.Formatter("%(message)s")
    handler.setFormatter(formatter)
    logging.getLogger().addHandler(handler)

    init_logging()

    assert handler.formatter is formatter
    assert "handleError" not in vars(handler)


def test_a_later_call_adds_its_patterns_to_the_earlier_ones():
    stream = io.StringIO()
    init_logging(stream=stream, redact=["hunter2"])
    init_logging(redact=["s3cret"])

    get_logger("app").info("hunter2 s3cret")

    assert stream.getvalue() == "INFO     app — <redacted> <redacted>\n"


def test_calling_again_and_again_does_not_stack_wrappers():
    stream = io.StringIO()
    for _ in range(sys.getrecursionlimit()):
        init_logging(stream=stream, redact=["hunter2"])

    get_logger("app").info("hunter2")

    assert stream.getvalue() == "INFO     app — <redacted>\n"


@pytest.fixture
def httpx_logger():
    logger = logging.getLogger("httpx")
    saved = logger.filters[:]
    yield logger
    logger.filters[:] = saved


def test_the_readme_filter_drops_only_the_polling_lines(httpx_logger):
    stream = io.StringIO()
    init_logging(stream=stream)
    httpx_logger.addFilter(
        lambda r: r.levelno != logging.INFO or "getUpdates" not in r.getMessage()
    )

    httpx_logger.info("POST %s", "/getUpdates")
    httpx_logger.info("POST %s", "/sendMessage")
    httpx_logger.warning("POST %s", "/getUpdates")

    assert stream.getvalue() == (
        "INFO     httpx — POST /sendMessage\nWARNING  httpx — POST /getUpdates\n"
    )


# pytest's logging plugin is off in this repo, so its real handlers need their own run.
BOT_TESTS = """
import logging

from logger import TELEGRAM_BOT_TOKEN, init_logging

TOKEN = "123456789" + ":" + "Fake" * 9


def test_the_bot_starts(caplog):
    assert logging.getLogger().handlers  # pytest's own: init_logging adds none
    init_logging(redact=[TELEGRAM_BOT_TOKEN])

    logging.getLogger("bot").warning("using %s", TOKEN)
    logging.getLogger("bot").warning("%d", TOKEN)

    assert "using <redacted>" in caplog.text
    assert TOKEN not in caplog.text


def test_a_later_test_is_still_covered(caplog):
    logging.getLogger("bot").warning("later %s", TOKEN)

    assert "later <redacted>" in caplog.text
    assert TOKEN not in caplog.text
"""


def test_redaction_holds_on_pytests_own_root_handlers(tmp_path):
    (tmp_path / "test_bot.py").write_text(BOT_TESTS)

    # -rP prints what passing tests captured, which is pytest's report handler.
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-rP", "-p", "no:cacheprovider", "test_bot.py"],
        check=False,
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )

    assert run.returncode == 0, run.stdout
    assert "2 passed" in run.stdout
    assert "using <redacted>" in run.stdout
    assert "logger: dropped a line after TypeError" in run.stdout
    assert SECRET not in run.stdout + run.stderr


@pytest.mark.parametrize("pattern", ["", "x*", "^", "hunter2|"])
def test_a_pattern_that_matches_nothing_at_all_fails_at_startup_unprinted(pattern):
    with pytest.raises(ValueError, match="matches the empty string") as raised:
        init_logging(redact=["ok", pattern])

    assert "hunter2" not in str(raised.value)
    assert logging.getLogger().handlers == []


@pytest.mark.parametrize(
    "already_set_up", [False, True], ids=["own handler", "handler from before"]
)
def test_a_terminal_redacts_a_secret_at_the_end_of_its_line(already_set_up):
    terminal = Terminal()
    if already_set_up:
        init_logging(stream=terminal)
    init_logging(stream=terminal, redact=[r"key=\w+$"])

    get_logger("app").info("key=abc123")

    assert terminal.getvalue() == "\x1b[32mINFO     app — <redacted>\x1b[0m\n"


def test_redacting_on_a_terminal_colors_the_same_part_of_the_record():
    terminal = Terminal()
    init_logging(stream=terminal, redact=["hunter2"])

    try:
        raise ValueError("hunter2")
    except ValueError:
        get_logger("app").exception("password=hunter2")

    assert terminal.getvalue().startswith(
        "\x1b[31;20mERROR    app — password=<redacted>\x1b[0m\nTraceback (most recent call last):\n"
    )
    assert terminal.getvalue().endswith("ValueError: <redacted>\n")


def test_a_match_that_runs_into_the_traceback_colors_the_whole_record():
    terminal = Terminal()
    init_logging(stream=terminal, redact=[r"(?s)hunter2.*Traceback"])

    try:
        raise ValueError("boom")
    except ValueError:
        get_logger("app").exception("password=hunter2")

    assert terminal.getvalue().startswith(
        "\x1b[31;20mERROR    app — password=<redacted> (most recent call last):\n"
    )
    assert terminal.getvalue().endswith("ValueError: boom\x1b[0m\n")


@pytest.mark.parametrize(
    "pattern",
    [r"key=\w+$", r"key=\w+(?=\s|$)", r"password=\S+", r"boom$", r"(?s)abc123.*Traceback"],
)
@pytest.mark.parametrize("failing", [False, True], ids=["line", "with traceback"])
def test_a_terminal_hides_exactly_what_a_plain_stream_hides(pattern, failing):
    def output_of(stream):
        logging.getLogger().handlers.clear()
        init_logging(stream=stream, redact=[pattern])
        try:
            raise ValueError("boom")
        except ValueError:
            get_logger("app").error("password=hunter2 key=abc123", exc_info=failing)
        return stream.getvalue()

    colored = output_of(Terminal())

    assert re.sub(r"\x1b\[[\d;]*m", "", colored) == output_of(io.StringIO())
    assert colored.startswith("\x1b[31;20m")
    assert "\x1b[0m" in colored


class RebuildingHandler(logging.StreamHandler):
    """Writes the line it rebuilds with formatMessage, as Rich's handler does on an exception."""

    def emit(self, record):
        self.format(record)
        record.message = record.getMessage()
        self.stream.write(self.formatter.formatMessage(record) + "\n")


@pytest.mark.parametrize(
    "formatter, shown",
    [
        (logging.Formatter("custom %(message)s"), "custom using <redacted>"),
        (None, "using <redacted>"),
    ],
    ids=["own formatter", "no formatter"],
)
def test_redact_covers_a_handler_that_rebuilds_the_line(formatter, shown):
    stream = io.StringIO()
    handler = RebuildingHandler(stream)
    handler.setFormatter(formatter)
    logging.getLogger().addHandler(handler)
    init_logging(redact=[TELEGRAM_BOT_TOKEN])

    get_logger("app").error("using %s", TOKEN)

    assert stream.getvalue() == f"{shown}\n"
