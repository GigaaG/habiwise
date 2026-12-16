"""The supported output boundary for configured KNMI keys.

`protected_output` is shared by every active context: the first installs one pair
of redacting streams and the last restores what it replaced. Overlapping contexts
in several threads, nesting and exceptions leave the streams correct, and a key
that is split across several writes is still redacted. Only the two configured
values are protected, and only in output that passes through these streams.
"""

import functools
import sys
import threading
from collections.abc import Callable, Iterator
from io import StringIO
from typing import Any

import pytest

from habiwise import _credentials as credentials

EDR = "edr-0123456789-abcdef-dummy-key"
NOTIFICATION = "notification-9876543210-fedcba-dummy-key"
OVERLAP = "edr-0123456789-abcdef-dummy-key-extended"  # contains the EDR key


@pytest.fixture(autouse=True)
def configured_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv(credentials.EDR_API_KEY_ENV, EDR)
    monkeypatch.setenv(credentials.NOTIFICATION_API_KEY_ENV, NOTIFICATION)
    yield
    assert credentials._protection.depth == 0, "no context may stay open"


@pytest.fixture
def streams() -> None:
    """Placeholder fixture: `capturing` supplies the streams inside the test body."""


def capturing(test: Callable[..., None]) -> Callable[..., None]:
    """Install fresh in-memory streams while the test body runs.

    Pytest swaps `sys.stdout` at the start of every phase, so the streams must be
    replaced inside the call phase for the tests to observe and compare them.
    """

    @functools.wraps(test)
    def run(*args: Any, **kwargs: Any) -> None:
        out, err = StringIO(), StringIO()
        original = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = out, err
        try:
            test(*args, **{**kwargs, "streams": (out, err)})
        finally:
            sys.stdout, sys.stderr = original

    return run


@capturing
def test_a_single_context_redacts_both_keys_on_both_streams_and_restores_them(
    streams: tuple[StringIO, StringIO],
) -> None:
    out, err = streams
    with credentials.protected_output():
        print(f"edr {EDR}")
        print(f"notification {NOTIFICATION}", file=sys.stderr)
    assert sys.stdout is out and sys.stderr is err
    assert out.getvalue() == "edr [redacted]\n"
    assert err.getvalue() == "notification [redacted]\n"


@capturing
def test_overlapping_contexts_in_two_threads_never_expose_a_key(
    streams: tuple[StringIO, StringIO],
) -> None:
    """The first context to end must not uncover the other context's output."""
    out, _ = streams
    first_in, second_in = threading.Event(), threading.Event()
    first_out, finish = threading.Event(), threading.Event()
    failures: list[BaseException] = []

    def first() -> None:
        try:
            with credentials.protected_output():
                first_in.set()
                second_in.wait(5)
                print(f"first {EDR}")
            first_out.set()
        except BaseException as error:  # noqa: BLE001 - reported to the test
            failures.append(error)
            first_out.set()

    def second() -> None:
        try:
            first_in.wait(5)
            with credentials.protected_output():
                second_in.set()
                first_out.wait(5)  # the first context has already ended
                print(f"second {NOTIFICATION}")
                sys.stderr.write(f"second {EDR}\n")
                finish.set()
        except BaseException as error:  # noqa: BLE001
            failures.append(error)
            finish.set()

    threads = [threading.Thread(target=first), threading.Thread(target=second)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert not failures and finish.is_set()
    assert EDR not in out.getvalue() and NOTIFICATION not in out.getvalue()
    assert sys.stdout is out, "the original stream is back after the last context"
    assert "second [redacted]" in out.getvalue()


@capturing
def test_the_streams_are_restored_in_any_order_of_ending(
    streams: tuple[StringIO, StringIO],
) -> None:
    out, err = streams
    outer, inner = credentials.protected_output(), credentials.protected_output()
    outer.__enter__()
    wrapped = sys.stdout
    inner.__enter__()
    assert sys.stdout is wrapped, "contexts share one pair of streams"
    outer.__exit__(None, None, None)  # the outer one ends first
    assert sys.stdout is wrapped, "the inner context is still protected"
    print(EDR)
    inner.__exit__(None, None, None)
    assert sys.stdout is out and sys.stderr is err
    assert out.getvalue() == "[redacted]\n"


@capturing
def test_a_stream_replaced_meanwhile_is_not_clobbered_on_exit(
    streams: tuple[StringIO, StringIO],
) -> None:
    replacement = StringIO()
    with credentials.protected_output():
        sys.stdout = replacement
    assert sys.stdout is replacement, "only streams this context installed are restored"
    assert streams[1] is sys.stderr


@pytest.mark.parametrize(
    "failure", [AssertionError("assertion"), KeyboardInterrupt(), SystemExit(4)]
)
@capturing
def test_exceptions_pass_through_and_the_streams_are_restored(
    streams: tuple[StringIO, StringIO], failure: BaseException
) -> None:
    out, err = streams
    with pytest.raises(type(failure)):
        with credentials.protected_output(), credentials.protected_output():
            print(f"before {EDR}")
            raise failure
    assert sys.stdout is out and sys.stderr is err
    assert out.getvalue() == "before [redacted]\n"


@capturing
def test_a_cancellation_style_base_exception_is_not_swallowed(
    streams: tuple[StringIO, StringIO],
) -> None:
    class Isolation(BaseException):
        pass

    with pytest.raises(Isolation):
        with credentials.protected_output():
            raise Isolation


@pytest.mark.parametrize("key", [EDR, NOTIFICATION])
@pytest.mark.parametrize("size", [1, 2, 7])
@capturing
def test_a_key_split_across_writes_is_redacted(
    streams: tuple[StringIO, StringIO], key: str, size: int
) -> None:
    out, _ = streams
    text = f"token {key} done\n"
    with credentials.protected_output():
        for start in range(0, len(text), size):
            sys.stdout.write(text[start : start + size])
    assert out.getvalue() == "token [redacted] done\n"


@capturing
def test_a_key_split_across_print_calls_and_flushes_is_redacted(
    streams: tuple[StringIO, StringIO],
) -> None:
    out, _ = streams
    with credentials.protected_output():
        print(EDR[:10], end="")
        sys.stdout.flush()  # a flush does not release a held-back fragment
        assert EDR[:10] not in out.getvalue()
        print(EDR[10:], file=sys.stdout)
    assert out.getvalue() == "[redacted]\n"


@capturing
def test_fragments_that_never_complete_a_key_are_released_unchanged_at_exit(
    streams: tuple[StringIO, StringIO],
) -> None:
    out, _ = streams
    with credentials.protected_output():
        sys.stdout.write("note " + EDR[:6])
        assert out.getvalue() == "note "
    assert out.getvalue() == "note " + EDR[:6]


@capturing
def test_writelines_and_stderr_follow_the_same_rule(
    streams: tuple[StringIO, StringIO],
) -> None:
    _, err = streams
    with credentials.protected_output():
        sys.stderr.writelines([NOTIFICATION[:20], NOTIFICATION[20:], "\n"])
    assert err.getvalue() == "[redacted]\n"


@capturing
def test_the_longest_key_wins_when_one_contains_the_other(
    streams: tuple[StringIO, StringIO], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(credentials.NOTIFICATION_API_KEY_ENV, OVERLAP)
    out, _ = streams
    with credentials.protected_output():
        for char in f"{OVERLAP}\n":
            sys.stdout.write(char)
    assert out.getvalue() == "[redacted]\n"


@capturing
def test_held_back_text_never_crosses_from_one_thread_to_another(
    streams: tuple[StringIO, StringIO],
) -> None:
    out, _ = streams
    held, other_done, resume = threading.Event(), threading.Event(), threading.Event()

    def holder() -> None:
        with credentials.protected_output():
            sys.stdout.write("A:" + EDR[:8])
            held.set()
            other_done.wait(5)
            resume.set()

    def other() -> None:
        held.wait(5)
        with credentials.protected_output():
            sys.stdout.write("B:visible\n")
        assert EDR[:8] not in out.getvalue(), "another thread's fragment stays held"
        other_done.set()

    threads = [threading.Thread(target=holder), threading.Thread(target=other)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert resume.is_set()
    assert out.getvalue().startswith("A:B:visible\n")


@capturing
def test_without_configured_keys_output_passes_through_whole(
    streams: tuple[StringIO, StringIO], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(credentials.EDR_API_KEY_ENV)
    monkeypatch.delenv(credentials.NOTIFICATION_API_KEY_ENV)
    out, _ = streams
    with credentials.protected_output():
        sys.stdout.write("plain ")
        assert out.getvalue() == "plain "
