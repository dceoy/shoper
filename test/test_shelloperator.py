"""Behavioral tests for ShellOperator."""

import subprocess  # ruff: ignore[suspicious-subprocess-import]
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from shoper import ShellOperator


@pytest.fixture
def shell_op() -> ShellOperator:
    return ShellOperator(quiet=True, print_command=False)


def test_default_fields() -> None:
    shell_op = ShellOperator()

    assert shell_op.log_txt is None
    assert not shell_op.quiet
    assert not shell_op.clear_log_txt
    assert shell_op.logger.name == "shoper.shelloperator"
    assert shell_op.print_command
    assert shell_op.executable == "/bin/bash"


@pytest.mark.parametrize("clear_log_txt", [False, True])
def test_clear_log_txt(tmp_path: Path, clear_log_txt: bool) -> None:
    log_txt = tmp_path / "log.txt"
    log_txt.write_text("old")

    ShellOperator(log_txt=log_txt, clear_log_txt=clear_log_txt)

    assert log_txt.exists() is not clear_log_txt


@pytest.mark.parametrize("log_type", [str, Path])
@pytest.mark.parametrize("asynchronous", [False, True])
def test_log_txt_content(
    tmp_path: Path,
    log_type: type[str | Path],
    asynchronous: bool,
) -> None:
    log_txt = tmp_path / "log.txt"
    shell_op = ShellOperator(
        log_txt=log_type(log_txt),
        quiet=True,
        print_command=False,
    )

    for word in ("first", "second"):
        shell_op.run(f"echo {word}", prompt="$ ", asynchronous=asynchronous)
        shell_op.wait()

    assert log_txt.read_text() == "$ echo first\nfirst\n\n$ echo second\nsecond\n"


@pytest.mark.parametrize(
    ("asynchronous", "quiet", "has_log", "expected"),
    [
        (False, False, False, ("out\n", "err\n")),
        (False, False, True, ("out\nerr\n", "")),
        (False, True, False, ("", "")),
        (False, True, True, ("", "")),
        (True, False, False, ("", "")),
        (True, False, True, ("", "")),
        (True, True, False, ("", "")),
        (True, True, True, ("", "")),
    ],
)
def test_output_destination(
    tmp_path: Path,
    capfd: pytest.CaptureFixture[str],
    asynchronous: bool,
    quiet: bool,
    has_log: bool,
    expected: tuple[str, str],
) -> None:
    log_txt = tmp_path / "log.txt"
    command = "echo out; sleep 0.2; echo err >&2"
    shell_op = ShellOperator(
        log_txt=log_txt if has_log else None,
        quiet=quiet,
        print_command=False,
    )

    shell_op.run(command, prompt="$ ", asynchronous=asynchronous)
    shell_op.wait()

    assert capfd.readouterr() == expected
    if has_log:
        assert log_txt.read_text() == f"$ {command}\nout\nerr\n"


def test_invalid_utf8_log_prevents_execution(tmp_path: Path) -> None:
    log_txt = tmp_path / "log.txt"
    log_txt.write_bytes(b"\xff\n")

    with pytest.raises(UnicodeDecodeError):
        ShellOperator(log_txt=log_txt).run("touch result", cwd=tmp_path)

    assert not (tmp_path / "result").exists()


@pytest.mark.parametrize("print_command", [False, True])
def test_print_command(
    capfd: pytest.CaptureFixture[str],
    print_command: bool,
) -> None:
    ShellOperator(quiet=True, print_command=print_command).run("true", prompt="$ ")

    assert capfd.readouterr().out == ("$ true\n" if print_command else "")


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("has_cwd", [False, True])
def test_cwd_and_default_prompt(
    tmp_path: Path,
    has_cwd: bool,
    asynchronous: bool,
) -> None:
    log_txt = tmp_path / "log.txt"
    shell_op = ShellOperator(log_txt=log_txt, quiet=True, print_command=False)

    shell_op.run("pwd", cwd=tmp_path if has_cwd else None, asynchronous=asynchronous)
    shell_op.wait()

    cwd = tmp_path if has_cwd else Path.cwd()
    assert log_txt.read_text() == f"[{cwd}] $ pwd\n{cwd}\n"


@pytest.mark.parametrize("executable", ["/bin/bash", "/bin/sh"])
def test_executable(tmp_path: Path, executable: str) -> None:
    ShellOperator(quiet=True, print_command=False, executable=executable).run(
        "echo $0 > result",
        cwd=tmp_path,
    )

    assert (tmp_path / "result").read_text() == f"{executable}\n"


@pytest.mark.parametrize("asynchronous", [False, True])
def test_popen_kwargs(
    tmp_path: Path,
    shell_op: ShellOperator,
    asynchronous: bool,
) -> None:
    shell_op.run(
        "echo $VALUE > result",
        cwd=tmp_path,
        asynchronous=asynchronous,
        env={"VALUE": "x"},
    )
    shell_op.wait()

    assert (tmp_path / "result").read_text() == "x\n"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ("echo a >> result", "a\n"),
        (["echo a >> result", "echo b >> result"], "a\nb\n"),
        (("echo a >> result", "echo b >> result"), "a\nb\n"),
        (None, ""),
    ],
)
def test_args_forms(
    tmp_path: Path,
    shell_op: ShellOperator,
    args: Any,  # ruff: ignore[any-type]
    expected: str,
) -> None:
    result = tmp_path / "result"
    result.touch()

    shell_op.run(args, cwd=tmp_path)

    assert result.read_text() == expected


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize(
    ("names", "as_list"),
    [
        (["a.sh"], False),
        (["a.sh"], True),
        (["a.sh", "b.sh"], True),
        (["with space; $HOME.sh"], False),
        (["with space; $HOME.sh", "b.sh"], True),
    ],
)
def test_path_args(
    tmp_path: Path,
    names: list[str],
    as_list: bool,
    asynchronous: bool,
) -> None:
    shell_op = ShellOperator(
        log_txt=tmp_path / "log.txt",
        quiet=True,
        print_command=False,
    )
    scripts = [tmp_path / name for name in names]
    for script in scripts:
        script.write_text('#!/bin/sh\ntouch "$0.done"\n')
        script.chmod(0o755)

    shell_op.run(scripts if as_list else scripts[0], asynchronous=asynchronous)
    shell_op.wait()

    assert all(Path(f"{script}.done").exists() for script in scripts)


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("as_list", [False, True])
@pytest.mark.parametrize(
    "directory",
    ["version=1.0", "-dash", "+plus", "~", "*g[a]?", "new\nline", "quo'te"],
)
def test_relative_path_args(
    tmp_path: Path,
    shell_op: ShellOperator,
    directory: str,
    as_list: bool,
    asynchronous: bool,
) -> None:
    script = Path(directory) / "build.sh"
    (tmp_path / directory).mkdir()
    (tmp_path / script).write_text("#!/bin/sh\necho ran >> result\n")
    (tmp_path / script).chmod(0o755)

    shell_op.run(
        [script, script] if as_list else script,
        cwd=tmp_path,
        asynchronous=asynchronous,
    )
    shell_op.wait()

    expected = "ran\nran\n" if as_list else "ran\n"
    assert (tmp_path / "result").read_text() == expected


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("name", ["build.sh", "version=1.0", "-dash", "if"])
def test_bare_path_args(
    tmp_path: Path,
    shell_op: ShellOperator,
    name: str,
    asynchronous: bool,
) -> None:
    script = tmp_path / name
    script.write_text("#!/bin/sh\necho ran >> result\n")
    script.chmod(0o755)

    shell_op.run(
        Path(name),
        cwd=tmp_path,
        asynchronous=asynchronous,
        env={"PATH": str(tmp_path)},
    )
    shell_op.wait()

    assert (tmp_path / "result").read_text() == "ran\n"


@pytest.mark.parametrize("input_exists", [False, True])
def test_input_files(
    tmp_path: Path,
    shell_op: ShellOperator,
    input_exists: bool,
) -> None:
    present = tmp_path / "present"
    present.touch()
    other = tmp_path / "other"
    if input_exists:
        other.touch()

    def run() -> None:
        shell_op.run(
            "touch result",
            input_files_or_dirs=[present, str(other)],
            cwd=tmp_path,
        )

    if input_exists:
        run()
    else:
        with pytest.raises(FileNotFoundError, match=f"^input not found: {other}$"):
            run()

    assert (tmp_path / "result").exists() is input_exists


@pytest.mark.parametrize(
    ("existing", "skip_if_exist", "executed"),
    [
        (["a", "b"], True, False),
        (["a", "b"], False, True),
        (["a"], True, True),
    ],
)
def test_skip_if_exist(
    tmp_path: Path,
    shell_op: ShellOperator,
    existing: list[str],
    skip_if_exist: bool,
    executed: bool,
) -> None:
    for name in existing:
        (tmp_path / name).touch()

    shell_op.run(
        "touch a b executed",
        output_files_or_dirs=[tmp_path / "a", str(tmp_path / "b")],
        cwd=tmp_path,
        skip_if_exist=skip_if_exist,
    )

    assert (tmp_path / "executed").exists() is executed


def test_skip_if_exist_by_default(tmp_path: Path, shell_op: ShellOperator) -> None:
    output = tmp_path / "output"
    output.touch()

    shell_op.run("touch executed", output_files_or_dirs=output, cwd=tmp_path)

    assert not (tmp_path / "executed").exists()


@pytest.mark.parametrize("is_dir", [False, True])
@pytest.mark.parametrize("remove_previous_outputs", [False, True])
def test_remove_previous_outputs(
    tmp_path: Path,
    shell_op: ShellOperator,
    remove_previous_outputs: bool,
    is_dir: bool,
) -> None:
    output = tmp_path / "output"
    if is_dir:
        output.mkdir()
        (output / "child").touch()
    else:
        output.touch()

    shell_op.run(
        "[ -e output ] && touch found; touch output",
        output_files_or_dirs=output,
        cwd=tmp_path,
        remove_previous_outputs=remove_previous_outputs,
        skip_if_exist=False,
    )

    assert (tmp_path / "found").exists() is not remove_previous_outputs


def reject_b(path: str) -> bool:
    return not path.endswith("b")


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("remove_if_failed", [False, True])
@pytest.mark.parametrize(
    ("command", "validator", "error", "message"),
    [
        (
            "touch a; exit 3",
            None,
            subprocess.SubprocessError,
            "Commands returned non-zero exit statuses:",
        ),
        ("touch a", None, FileNotFoundError, "output not found: "),
        (
            "touch a b",
            reject_b,
            RuntimeError,
            "output not validated with ",
        ),
    ],
)
def test_failure_cleanup(
    tmp_path: Path,
    shell_op: ShellOperator,
    command: str,
    validator: Callable[[str], bool] | None,
    error: type[Exception],
    message: str,
    remove_if_failed: bool,
    asynchronous: bool,
) -> None:
    def run_and_wait() -> None:
        shell_op.run(
            command,
            output_files_or_dirs=[tmp_path / "a", tmp_path / "b"],
            output_validator=validator,
            cwd=tmp_path,
            asynchronous=asynchronous,
            remove_if_failed=remove_if_failed,
        )
        shell_op.wait()

    with pytest.raises(error, match=f"^{message}"):
        run_and_wait()

    assert (tmp_path / "a").exists() is not remove_if_failed
    if validator is not None:
        assert (tmp_path / "b").exists() is not remove_if_failed


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("args", [["exit 3", "true"], ["true", "exit 3"]])
def test_failure_of_any_command(
    shell_op: ShellOperator,
    args: list[str],
    asynchronous: bool,
) -> None:
    def run_and_wait() -> None:
        shell_op.run(args, asynchronous=asynchronous)
        shell_op.wait()

    with pytest.raises(subprocess.SubprocessError, match="'returncode': 3"):
        run_and_wait()


def test_failure_cleanup_by_default(tmp_path: Path, shell_op: ShellOperator) -> None:
    output = tmp_path / "output"

    with pytest.raises(subprocess.SubprocessError):
        shell_op.run(
            "touch output created; exit 3",
            output_files_or_dirs=output,
            cwd=tmp_path,
        )

    assert (tmp_path / "created").exists()
    assert not output.exists()


@pytest.mark.parametrize("remove_if_failed", [False, True])
def test_spawn_failure_cleanup(
    tmp_path: Path,
    shell_op: ShellOperator,
    remove_if_failed: bool,
) -> None:
    output = tmp_path / "output"
    output.touch()

    def fail() -> None:
        raise RuntimeError

    with pytest.raises(subprocess.SubprocessError, match="preexec_fn"):
        shell_op.run(
            "true",
            output_files_or_dirs=output,
            remove_if_failed=remove_if_failed,
            skip_if_exist=False,
            preexec_fn=fail,
        )

    assert output.exists() is not remove_if_failed


def test_output_validator_receives_each_path(
    tmp_path: Path,
    shell_op: ShellOperator,
) -> None:
    outputs: list[str | Path] = [tmp_path / "a", tmp_path / "b"]
    validated: list[str] = []

    def validator(path: str) -> bool:
        validated.append(path)
        return True

    shell_op.run(
        "touch a b",
        output_files_or_dirs=outputs,
        output_validator=validator,
        cwd=tmp_path,
    )

    assert sorted(validated) == [str(p) for p in outputs]
    assert all(Path(p).exists() for p in outputs)


def test_asynchronous_run_defers_results_until_wait(
    tmp_path: Path,
    shell_op: ShellOperator,
) -> None:
    release = tmp_path / "release"
    output = tmp_path / "output"

    # The wait is bounded so that a regression fails the test instead of hanging it.
    shell_op.run(
        "for _ in {1..1000}; do [ -e release ] && break; sleep 0.01; done; "
        "[ -e release ] && echo done > output",
        output_files_or_dirs=output,
        cwd=tmp_path,
        asynchronous=True,
    )
    assert not output.exists()

    release.touch()
    shell_op.wait()
    assert output.read_text() == "done\n"

    output.unlink()
    shell_op.wait()


def test_wait_for_all_commands_in_one_run(
    tmp_path: Path,
    shell_op: ShellOperator,
) -> None:
    shell_op.run(["touch a", "touch b"], cwd=tmp_path, asynchronous=True)
    shell_op.wait()

    assert (tmp_path / "a").exists()
    assert (tmp_path / "b").exists()


def test_wait_for_all_runs(tmp_path: Path, shell_op: ShellOperator) -> None:
    outputs = [tmp_path / "a", tmp_path / "b"]
    validated: list[str] = []

    def validator(path: str) -> bool:
        validated.append(path)
        return True

    for output in outputs:
        shell_op.run(
            f"touch {output.name}",
            output_files_or_dirs=output,
            output_validator=validator,
            cwd=tmp_path,
            asynchronous=True,
        )
    shell_op.wait()

    assert validated == [str(p) for p in outputs]
