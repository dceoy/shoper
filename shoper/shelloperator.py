"""Simple shell operator module for Python.

This module provides the ShellOperator class which wraps subprocess operations
with additional functionality for logging, error handling, and file management.
It supports both synchronous and asynchronous command execution with extensive
validation and configuration options.

For more information, visit: https://github.com/dceoy/shoper

Example:
    Basic usage:
        >>> from shoper.shelloperator import ShellOperator
        >>> shell_op = ShellOperator(log_txt="commands.log", quiet=True)
        >>> # shell_op.run("echo 'Hello'")
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import]
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from pprint import pformat
from typing import IO, TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)


@dataclass
class ShellOperator:
    """Simple shell operator for executing shell commands with advanced features.

    This class provides a robust interface for running shell commands with support
    for input/output file validation, asynchronous execution, logging, and error
    handling. It wraps subprocess operations with additional functionality for
    better control and monitoring of command execution.

    Attributes:
        log_txt: Optional path to log file for command output and execution history.
        quiet: If True, suppresses command output to stdout.
        clear_log_txt: If True, clears the log file on initialization.
        logger: Logger instance for debug and info messages.
        print_command: If True, prints commands before execution.
        executable: Shell executable to use for command execution (default: /bin/bash).

    Example:
        Basic usage:
            >>> shell_op = ShellOperator(log_txt="commands.log", quiet=True)
            >>> # shell_op.run("echo 'Hello World'")

        Asynchronous execution:
            >>> shell_op = ShellOperator(quiet=True)
            >>> # shell_op.run("sleep 1", asynchronous=True)
            >>> # shell_op.wait()  # Wait for completion
    """

    log_txt: str | Path | None = None
    quiet: bool = False
    clear_log_txt: bool = False
    logger: logging.Logger = logger
    print_command: bool = True
    executable: str = "/bin/bash"

    def __post_init__(self) -> None:
        """Normalize log_txt, set up async tracking, and clear the log if asked."""
        self.__log_txt: Path | None = (
            Path(self.log_txt) if isinstance(self.log_txt, str) else self.log_txt
        )
        self.__open_proc_list: list[dict[str, Any]] = []
        if self.clear_log_txt and self.__log_txt:
            self._remove_files_or_dirs(self.__log_txt)

    def _remove_files_or_dirs(
        self,
        paths: str | Path | list[str | Path] | None,
    ) -> None:
        """Remove existing files or directories, logging a warning for each."""
        for p in self._args2pathlist(paths):
            if p.is_dir():
                # Bearer waive (owner-accepted 2026-12-27): this is the
                # caller-trusted path API by design; paths are supplied by
                # the calling code and no interface-preserving fix exists
                # (https://github.com/dceoy/shoper/pull/94#issuecomment-8108757239).
                # bearer:disable python_lang_path_traversal
                shutil.rmtree(p)
                self.logger.warning("directory removed: %s", p)
            elif p.exists():
                p.unlink()
                self.logger.warning("file removed: %s", p)

    def run(
        self,
        args: str | list[str] | Path | list[Path],
        input_files_or_dirs: str | Path | list[str | Path] | None = None,
        output_files_or_dirs: str | Path | list[str | Path] | None = None,
        output_validator: Callable[[str], bool] | None = None,
        cwd: str | Path | None = None,
        prompt: str | None = None,
        asynchronous: bool = False,
        remove_if_failed: bool = True,
        remove_previous_outputs: bool = False,
        skip_if_exist: bool = True,
        **popen_kwargs: Any,  # ruff: ignore[any-type]
    ) -> None:
        """Execute shell commands with comprehensive validation and error handling.

        This is the main method for executing shell commands. It supports both
        synchronous and asynchronous execution with extensive validation of input
        and output files/directories. The method handles command chaining, output
        validation, and cleanup on failure.

        Args:
            args: Command line arguments to execute. Can be a single command string,
                list of command strings, Path object, or list of Path objects.
            input_files_or_dirs: Input files or directories that must exist before
                command execution. Commands are skipped if inputs don't exist.
            output_files_or_dirs: Expected output files or directories. Used for
                validation after command execution and cleanup on failure.
            output_validator: Optional callable that takes a file path string and
                returns True if the output is valid. Used for custom validation.
            cwd: Current working directory for command execution. Defaults to
                current directory if not specified.
            prompt: Custom prompt string for command logging. Defaults to
                "[{cwd}] $ " format.
            asynchronous: If True, runs commands asynchronously without waiting
                for completion. Use wait() method to wait for completion.
            remove_if_failed: If True, removes output files/directories when
                command execution fails or validation fails.
            remove_previous_outputs: If True, removes existing output files/directories
                before command execution.
            skip_if_exist: If True, skips command execution if all output
                files/directories already exist.
            **popen_kwargs: Additional keyword arguments passed to subprocess.Popen.

        Raises:
            FileNotFoundError: If required input files or directories are not found,
                or if expected output files are not created after command execution.
            subprocess.SubprocessError: If any command returns a non-zero exit status.

        Example:
            >>> shell_op = ShellOperator(quiet=True)
            >>> # Example: compile a C program
            >>> # shell_op.run(
            >>> #     "gcc -o program source.c",
            >>> #     input_files_or_dirs=["source.c"],
            >>> #     output_files_or_dirs=["program"],
            >>> #     remove_if_failed=True
            >>> # )

        Note:
            - Command strings are executed by the configured shell. Pass only
              trusted commands, and quote untrusted values before interpolation.
            - Commands are executed in the order provided
            - Input validation occurs before any command execution
            - Output validation occurs after all commands complete
            - Asynchronous commands are tracked and can be waited on with wait()
        """
        self.logger.debug("input_files_or_dirs: %s", input_files_or_dirs)
        input_found = {
            str(p): p.exists() for p in self._args2pathlist(input_files_or_dirs)
        }
        self.logger.debug("input_found: %s", input_found)
        self.logger.debug("output_files_or_dirs: %s", output_files_or_dirs)
        output_found = {
            str(p): p.exists() for p in self._args2pathlist(output_files_or_dirs)
        }
        self.logger.debug("output_found: %s", output_found)
        if input_files_or_dirs and not all(input_found.values()):
            raise FileNotFoundError(
                "input not found: "
                + ", ".join([p for p, b in input_found.items() if not b]),
            )
        elif output_files_or_dirs and all(output_found.values()) and skip_if_exist:
            self.logger.debug("args skipped: %s", args)
        else:
            if remove_previous_outputs:
                self._remove_files_or_dirs(output_files_or_dirs)
            prompt_str: str = (
                prompt if prompt is not None else f"[{cwd or Path.cwd()}] $ "
            )
            cwd_str: str | None = str(cwd) if cwd else None
            if asynchronous:
                self.__open_proc_list.append({
                    "output_files_or_dirs": output_files_or_dirs,
                    "output_validator": output_validator,
                    "remove_if_failed": remove_if_failed,
                    "procs": [
                        self._popen(a, prompt_str, cwd_str, **popen_kwargs)
                        for a in self._args2list(args)
                    ],
                })
            else:
                try:
                    procs = [
                        self._shell_c(
                            arg=a,
                            prompt=prompt_str,
                            cwd=cwd_str,
                            **popen_kwargs,
                        )
                        for a in self._args2list(args)
                    ]
                except subprocess.SubprocessError:
                    if output_files_or_dirs and remove_if_failed:
                        self._remove_files_or_dirs(output_files_or_dirs)
                    raise
                self._validate_results(
                    procs=procs,
                    output_files_or_dirs=output_files_or_dirs,
                    output_validator=output_validator,
                    remove_if_failed=remove_if_failed,
                )

    def wait(self) -> None:
        """Wait for all asynchronous processes to complete and validate results.

        This method blocks until all processes started with asynchronous=True
        have completed. It then validates the results of all processes, including
        checking return codes and validating output files if specified.

        The method processes all pending asynchronous operations in the order
        they were started, ensuring proper cleanup of file handles and validation
        of outputs according to the parameters specified in the original run() calls.


        Note:
            - This method must be called after running commands with asynchronous=True
            - Output validation is performed according to original run() parameters
            - The internal process list is cleared after all processes complete

        Example:
            >>> shell_op = ShellOperator(quiet=True)
            >>> # Example: run multiple async commands
            >>> # shell_op.run("sleep 1", asynchronous=True)
            >>> # shell_op.run("sleep 1", asynchronous=True)
            >>> # shell_op.wait()  # Wait for both commands to complete
        """
        if self.__open_proc_list:
            for d in self.__open_proc_list:
                for p in d["procs"]:
                    p.wait()
                self._validate_results(**d)
            self.__open_proc_list = []
        else:
            self.logger.debug("There is no process.")

    def _args2pathlist(self, args: Any) -> list[Path]:  # ruff: ignore[any-type]
        """Convert a path, a collection of paths, or None to a list.

        Returns:
            List of Path objects.
        """
        return [Path(str(a)) for a in self._args2list(args=args)]

    @staticmethod
    def _args2list(args: Any) -> list[Any]:  # ruff: ignore[any-type]
        """Convert a single str or Path, a collection, or None to a list.

        Returns:
            List of the given items.
        """
        if isinstance(args, (str, Path)):
            return [args]
        elif isinstance(args, list):
            return args  # type: ignore[reportUnknownVariableType]
        elif args is None:
            return []
        else:
            return list(args)

    def _log_command(self, arg: str, prompt: str) -> None:
        """Report the command line and append it to the log file if set."""
        self.logger.debug("%s <- `%s`", self.executable, arg)
        command_line = prompt + arg
        self.logger.info(command_line)
        if self.print_command:
            print(command_line, flush=True)  # ruff: ignore[print]
        if self.__log_txt:
            separator = os.linesep if self.__log_txt.exists() else ""
            with self.__log_txt.open(mode="a", encoding="utf-8") as f:
                f.write(separator + command_line + os.linesep)

    def _spawn(
        self,
        arg: str,
        output: IO[str] | int | None,
        cwd: str | None,
        **popen_kwargs: Any,  # ruff: ignore[any-type]
    ) -> subprocess.Popen[Any]:
        """Start a shell command with stdout and stderr sent to output.

        Returns:
            The started process.
        """
        # Intentional: ShellOperator executes caller-provided shell syntax.
        # ruff: ignore[subprocess-popen-with-shell-equals-true]
        # Bearer waive (owner-accepted 2026-12-27): this is the
        # caller-trusted shell API by design; commands are supplied by
        # the calling code and no interface-preserving fix exists
        # (https://github.com/dceoy/shoper/pull/94#issuecomment-8108757239).
        # bearer:disable python_lang_os_command_injection
        return subprocess.Popen(
            args=arg,
            executable=self.executable,
            stdout=output,
            stderr=output,
            # ruff: ignore[commented-out-code,line-too-long]
            # nosemgrep: python.lang.security.audit.subprocess-shell-true.subprocess-shell-true
            shell=True,
            cwd=cwd,
            **popen_kwargs,
        )

    def _popen(
        self,
        arg: str,
        prompt: str,
        cwd: str | None = None,
        quiet: bool = True,
        /,
        **popen_kwargs: Any,  # ruff: ignore[any-type]
    ) -> subprocess.Popen[Any]:
        """Start a command without waiting for it.

        Output goes to the log file if set, otherwise to /dev/null when quiet or
        to the inherited stdout/stderr when not.

        Returns:
            The started process.
        """
        self._log_command(arg=arg, prompt=prompt)
        if self.__log_txt:
            with self.__log_txt.open(mode="a", encoding="utf-8") as f:
                return self._spawn(arg=arg, output=f, cwd=cwd, **popen_kwargs)
        return self._spawn(
            arg=arg,
            output=subprocess.DEVNULL if quiet else None,
            cwd=cwd,
            **popen_kwargs,
        )

    def _shell_c(
        self,
        arg: str,
        prompt: str,
        cwd: str | None = None,
        **popen_kwargs: Any,  # ruff: ignore[any-type]
    ) -> subprocess.Popen[Any]:
        """Run a command to completion, streaming new log lines unless quiet.

        Returns:
            The finished process.
        """
        if self.quiet or not self.__log_txt:
            p = self._popen(arg, prompt, cwd, self.quiet, **popen_kwargs)
            p.wait()
            return p
        self._log_command(arg=arg, prompt=prompt)
        with (
            self.__log_txt.open(mode="a", encoding="utf-8") as fw,
            self.__log_txt.open(mode="r", encoding="utf-8") as fr,
        ):
            fr.read()
            p = self._spawn(arg=arg, output=fw, cwd=cwd, **popen_kwargs)
            while p.poll() is None:
                sys.stdout.write(fr.read())
                sys.stdout.flush()
                time.sleep(0.1)
            sys.stdout.write(fr.read())
            sys.stdout.flush()
        return p

    def _validate_results(
        self,
        procs: list[subprocess.Popen[Any]],
        output_files_or_dirs: str | Path | list[str | Path] | None = None,
        output_validator: Callable[[str], bool] | None = None,
        remove_if_failed: bool = True,
    ) -> None:
        """Raise if any process failed, then validate the outputs.

        Outputs are removed on failure when remove_if_failed is True.

        Raises:
            SubprocessError: If any process returned a non-zero exit status.
        """
        p_failed = [vars(p) for p in procs if p.returncode != 0]
        if p_failed:
            if output_files_or_dirs and remove_if_failed:
                self._remove_files_or_dirs(output_files_or_dirs)
            raise subprocess.SubprocessError(
                "Commands returned non-zero exit statuses:"
                + os.linesep
                + pformat(p_failed),
            )
        elif output_files_or_dirs:
            self._validate_outputs(
                files_or_dirs=output_files_or_dirs,
                func=output_validator,
                remove_if_failed=remove_if_failed,
            )

    def _validate_outputs(
        self,
        files_or_dirs: str | Path | list[str | Path],
        func: Callable[[str], bool] | None = None,
        remove_if_failed: bool = True,
    ) -> None:
        """Check that all outputs exist and pass func, if given.

        Raises:
            FileNotFoundError: If any output is missing.
            RuntimeError: If func returns False for any output.
        """
        f_all = {str(p) for p in self._args2list(files_or_dirs)}
        f_found = {p for p in f_all if Path(p).exists()}
        f_not_found = f_all.difference(f_found)
        if f_not_found:
            if remove_if_failed and f_found:
                self._remove_files_or_dirs(list(f_found))
            error_message = f"output not found: {f_not_found}"
            raise FileNotFoundError(error_message)
        elif func:
            f_validated = {p for p in f_found if func(p)}
            f_not_validated = f_found.difference(f_validated)
            if f_not_validated:
                if remove_if_failed:
                    self._remove_files_or_dirs(list(f_found))
                error_message = f"output not validated with {func}: {f_not_validated}"
                raise RuntimeError(error_message)
            else:
                self.logger.debug("output validated with %s: %s", func, f_validated)
        else:
            self.logger.debug("output validated: %s", f_found)
