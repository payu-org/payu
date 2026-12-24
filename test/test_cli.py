import subprocess

import pytest
import shlex
import sys
from unittest.mock import MagicMock, patch
import warnings
import logging

import payu
import payu.cli
import payu.errors as errors

verbose = True
ORIGINAL_WARNING = warnings.formatwarning

USER_TEMPLATE = "/path/to/my_template.sh"

def test_parse_no_args(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["payu"])

    payu.cli.parse()
    assert "usage: payu [-h] [--version]" in capsys.readouterr().out

@pytest.fixture
def parser():
    return payu.cli.generate_parser()

def parse_args(parser, cmd):
    arguments = shlex.split(cmd.format(cmd=cmd))
    args = vars(parser.parse_args(arguments[1:]))
    run_cmd = args.pop("run_cmd")
    stacktrace = args.pop("stacktrace")
    log_level = args.pop("log_level")
    return run_cmd, args


def test_set_env_vars_preserves_zero_init_run(monkeypatch):
    monkeypatch.setattr(payu.cli, "is_conda", lambda: True)
    env_vars = payu.cli.set_env_vars(init_run=0)
    assert env_vars["PAYU_CURRENT_RUN"] == 0


def test_set_env_vars_rejects_negative_init_run(monkeypatch):
    monkeypatch.setattr(payu.cli, "is_conda", lambda: True)
    with pytest.raises(errors.PayuRuntimeError, match="Run number is negative"):
        payu.cli.set_env_vars(init_run=-1)


def test_parse(parser):

    arguments = shlex.split("payu -h")

    with pytest.raises(SystemExit) as parse_error:
        parse_args(parser, "payu -h")


def test_parse_list(parser):

    run_cmd, args = parse_args(parser, 'payu list')

    assert run_cmd.__module__ == 'payu.subcommands.list_cmd'
    assert len(args) == 0


def test_parse_setup(parser):
    cmd = 'setup'
    run_cmd, args = parse_args(parser, f'payu {cmd}')

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') is None
    assert args.pop('config_path') is None
    assert args.pop('lab_path') is None
    assert args.pop('reproduce') is None
    assert args.pop('force') is False
    assert args.pop('metadata_off') is False
    assert args.pop('is_new_experiment') is False

    assert len(args) == 0

    # Test long options
    long_cmd = (
                    f"payu {cmd} "
                    "--model mom "
                    "--config path/to/config.yaml "
                    "--laboratory path/to/lab "
                    "--force "
                    "--reproduce "
                    "--metadata-off "
                    "--new-uuid"
                )

    run_cmd, args = parse_args(parser, long_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'
    assert args.pop('reproduce') is True
    assert args.pop('force') is True
    assert args.pop('metadata_off') is True
    assert args.pop('is_new_experiment') is True
    assert len(args) == 0

    # Test short options
    short_cmd = (
                    f"payu {cmd} "
                    "-m mom "
                    "-c path/to/config.yaml "
                    "-l path/to/lab "
                    "-f "
                    "-r "
                    "-M")

    run_cmd, args = parse_args(parser, short_cmd)
    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'
    assert args.pop('reproduce') is True
    assert args.pop('force') is True
    assert args.pop('metadata_off') is True
    assert args.pop('is_new_experiment') is False

    assert len(args) == 0


def test_parse_run(parser):

    cmd = 'run'

    run_cmd, args = parse_args(parser, f'payu {cmd}')

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') is None
    assert args.pop('config_path') is None
    assert args.pop('lab_path') is None
    assert args.pop('reproduce') is None
    assert args.pop('force') is False
    assert args.pop('init_run') is None
    assert args.pop('n_runs') is None
    assert args.pop('force_prune_restarts') is False
    assert args.pop('is_new_experiment') is False
    assert args.pop('dry_run') is False
    assert args.pop('runlog_off') is False
    assert args.pop('repeat') is False
    assert args.pop('script_template') is None

    assert len(args) == 0

    # Test long options
    long_cmd = (
            f"payu {cmd} "
            "--model mom "
            "--config path/to/config.yaml "
            "--laboratory path/to/lab "
            "--force "
            "--initial 99 "
            "--nruns 999 "
            "--reproduce "
            "--force-prune-restarts "
            "--new-uuid "
            "--dry-run "
            "--runlog-off "
            "--repeat "
            f"--script-template {USER_TEMPLATE} "
            )

    run_cmd, args = parse_args(parser, long_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'
    assert args.pop('reproduce') is True
    assert args.pop('force') is True
    assert args.pop('init_run') == '99'
    assert args.pop('n_runs') == '999'
    assert args.pop('force_prune_restarts') is True
    assert args.pop('is_new_experiment') is True
    assert args.pop('dry_run') is True
    assert args.pop('runlog_off') is True
    assert args.pop('repeat') is True
    assert args.pop('script_template') == USER_TEMPLATE
    assert len(args) == 0

    # Test short options
    short_cmd = (
                f"payu {cmd} "
                "-m mom "
                "-c path/to/config.yaml "
                "-l path/to/lab "
                "-f "
                "-i 99 "
                "-n 999 "
                "-r "
                "-F "
                f"-t {USER_TEMPLATE} "
            )
    run_cmd, args = parse_args(parser, short_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'
    assert args.pop('reproduce') is True
    assert args.pop('force') is True
    assert args.pop('init_run') == '99'
    assert args.pop('n_runs') == '999'
    assert args.pop('force_prune_restarts') is True
    assert args.pop('is_new_experiment') is False
    assert args.pop('dry_run') is False
    assert args.pop('runlog_off') is False
    assert args.pop('repeat') is False
    assert args.pop('script_template') == USER_TEMPLATE

    assert len(args) == 0

def test_parse_run_reproduce_arg(parser):
    """ Test that --reproduce argument can accept True or False values. """
    cmd = 'run'
    false_cmd = (
            f"payu {cmd} "
            "--reproduce "
            "False "
            )
    run_cmd, args = parse_args(parser, false_cmd)
    
    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('reproduce') == False

    true_cmd = (
                f"payu {cmd} "
                "--reproduce "
                "True "
                )
    run_cmd, args = parse_args(parser, true_cmd)
    
    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('reproduce') == True


def test_parse_sweep(parser):

    cmd = 'sweep'
    run_cmd, args = parse_args(parser, f'payu {cmd}')

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') is None
    assert args.pop('config_path') is None
    assert args.pop('lab_path') is None
    assert args.pop('hard_sweep') is False
    assert args.pop('metadata_off') is False

    assert len(args) == 0

    # Test long options
    long_cmd = (
        f"payu {cmd} "
        "--model mom "
        "--config path/to/config.yaml "
        "--laboratory path/to/lab "
        "--hard "
        "--metadata-off"
    )

    run_cmd, args = parse_args(parser, long_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'
    assert args.pop('hard_sweep') is True
    assert args.pop('metadata_off') is True

    assert len(args) == 0

    # Test short options
    short_cmd = (
        f"payu {cmd} "
        "-m mom "
        "-c path/to/config.yaml "
        "-l path/to/lab "
        "-M"
    )
    run_cmd, args = parse_args(parser, short_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'
    assert args.pop('hard_sweep') is False
    assert args.pop('metadata_off') is True

    assert len(args) == 0


def test_parse_collate(parser):

    cmd = 'collate'

    run_cmd, args = parse_args(parser, f'payu {cmd}')

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') is None
    assert args.pop('config_path') is None
    assert args.pop('lab_path') is None
    assert args.pop('init_run') is None
    assert args.pop('dir_path') is None
    assert args.pop('dry_run') is False
    assert args.pop('script_template') is None

    assert len(args) == 0

    # Test long options
    long_cmd = (
        f"payu {cmd} "
        "--model mom "
        "--config path/to/config.yaml "
        "--laboratory path/to/lab "
        "--initial 99 "
        "--directory path/to/files "
        "--dry-run "
        f"--script-template {USER_TEMPLATE} "
    )

    run_cmd, args = parse_args(parser, long_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'
    assert args.pop('init_run') == '99'
    assert args.pop('dir_path') == 'path/to/files'
    assert args.pop('dry_run') is True
    assert args.pop('script_template')  == USER_TEMPLATE

    assert len(args) == 0

    # Test short options
    short_cmd = (
        f"payu {cmd} "
        "-m mom "
        "-c path/to/config.yaml "
        "-l path/to/lab "
        "-i 99 "
        "-d path/to/files "
    )
    run_cmd, args = parse_args(parser, short_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'
    assert args.pop('init_run') == '99'
    assert args.pop('dir_path') == 'path/to/files'
    assert args.pop('dry_run') is False
    assert args.pop('script_template') is None

    assert len(args) == 0


def test_parse_postarchive(parser):

    cmd = 'postarchive'

    run_cmd, args = parse_args(parser, f'payu {cmd}')

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') is None
    assert args.pop('config_path') is None
    assert args.pop('lab_path') is None
    assert args.pop('init_run') is None
    assert args.pop('dir_path') is None
    assert args.pop('dry_run') is False
    assert args.pop('script_template') is None

    assert len(args) == 0

    # Test long options
    long_cmd = (
        f"payu {cmd} "
        "--model mom "
        "--config path/to/config.yaml "
        "--laboratory path/to/lab "
        "--initial 99 "
        "--directory path/to/files "
        "--dry-run "
        f"--script-template {USER_TEMPLATE} "
    )

    run_cmd, args = parse_args(parser, long_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'
    assert args.pop('init_run') == '99'
    assert args.pop('dir_path') == 'path/to/files'
    assert args.pop('dry_run') is True
    assert args.pop('script_template')  == USER_TEMPLATE

    assert len(args) == 0

    # Test short options
    short_cmd = (
        f"payu {cmd} "
        "-m mom "
        "-c path/to/config.yaml "
        "-l path/to/lab "
        "-i 99 "
        "-d path/to/files "
    )
    run_cmd, args = parse_args(parser, short_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'
    assert args.pop('init_run') == '99'
    assert args.pop('dir_path') == 'path/to/files'
    assert args.pop('dry_run') is False
    assert args.pop('script_template') is None

    assert len(args) == 0


def test_parse_init(parser):

    cmd = 'init'

    run_cmd, args = parse_args(parser, f'payu {cmd}')

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') is None
    assert args.pop('config_path') is None
    assert args.pop('lab_path') is None

    assert len(args) == 0

    # Test long options
    long_cmd = (
        f"payu {cmd} "
        "--model mom "
        "--config path/to/config.yaml "
        "--laboratory path/to/lab "
    )
    run_cmd, args = parse_args(parser, long_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'

    assert len(args) == 0

    # Test short options
    short_cmd = (
        f"payu {cmd} "
        "-m mom "
        "-c path/to/config.yaml "
        "-l path/to/lab "
    )
    run_cmd, args = parse_args(parser, short_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('model_type') == 'mom'
    assert args.pop('config_path') == 'path/to/config.yaml'
    assert args.pop('lab_path') == 'path/to/lab'

    assert len(args) == 0

def test_parse_clone(parser):
    cmd = 'clone'
    short_cmd = (
        f"payu {cmd} "
        "test_repo "
        "local_dir "
    )
    run_cmd, args = parse_args(parser, short_cmd)

    assert run_cmd.__module__ == 'payu.subcommands.{cmd}_cmd'.format(cmd=cmd)

    assert args.pop('repository') == 'test_repo'
    assert args.pop('local_directory') == 'local_dir'


@pytest.mark.parametrize(
    "stacktrace_flag, stacktrace_env, expected_stacktrace", 
    [   
        # Running `payu-cmd`` with no stacktrace flag
        (False, None, False),

        # Running `payu cmd` to submit PBS job with no stacktrace flag
        (False, False, False),

        # Running `payu-cmd`` with --stacktrace flag
        (True, None, True),
        (True, False, True),

        # Running `payu cmd` to submit PBS job with --stacktrace flag passed through environment variable
        (False, True, True),
    ]
)
def test_set_stacktrace_runscript(stacktrace_flag, stacktrace_env, expected_stacktrace, monkeypatch):
    """Test that set_stacktrace_runscript configure the stacktrace settings for the runscript."""
    monkeypatch.setattr(warnings, "formatwarning", ORIGINAL_WARNING)
    if stacktrace_env is None:
        monkeypatch.delenv("PAYU_STACKTRACE", raising=False)
    else:
        monkeypatch.setenv("PAYU_STACKTRACE", str(stacktrace_env))

    with pytest.warns(UserWarning) as caught:
        return_value = payu.cli.set_stacktrace_runscript(stacktrace_flag)
        warnings.warn("Test Warning")
        assert return_value == expected_stacktrace

    w = caught[0]
    formatted = warnings.formatwarning(
        w.message, w.category, w.filename, w.lineno, w.line
    )

    if expected_stacktrace:
        assert "Test Warning" in formatted
        assert "UserWarning" in formatted
        assert str(w.filename) in formatted
        assert str(w.lineno) in formatted
    else:
        assert formatted == "Test Warning"


@pytest.mark.parametrize(
    "log_level_arg, log_level_env, expected_log_level",
    [
        # Running `payu-cmd` with no log level flag 
        (None, None, 'INFO'),

        # Running `payu cmd` with no log level flag 
        (None, None, 'INFO'),

        # Running `payu-cmd` with --log-level=DEBUG flag
        ('DEBUG', None, 'DEBUG'),

        # Running `payu cmd` with --log-level=DEBUG flag passed through environment variable
        (None, 'DEBUG', 'DEBUG'),

        # Confirm that CLI > Environment variable for log level
        ('DEBUG', 'INFO', 'DEBUG'),
    ]
)
def test_set_logger_runscript(log_level_arg, log_level_env, expected_log_level, monkeypatch):
    """Test that set_logger_runscript configure the logging settings for the runscript."""
    if log_level_env is None:
        monkeypatch.delenv("PAYU_LOG_LEVEL", raising=False)
    else:
        monkeypatch.setenv("PAYU_LOG_LEVEL", log_level_env)
    payu.cli.set_logger_runscript(log_level_arg)
    logger = payu.cli.logging.getLogger()
    assert logging.getLevelName(logger.level) == expected_log_level
     

def test_parse_arg_count(capsys, monkeypatch):
    """Test that the parser correctly excludes --stacktrace when counting arguments."""
    # confirm print help is triggered when only --stacktrace is provided
    monkeypatch.setattr(sys, "argv", ["payu", "--stacktrace"])
    payu.cli.parse()
    output = capsys.readouterr().out
    assert "usage: payu" in output
    assert "[-h] [--version]" in output

    # confirm print help is not triggered when a subcommand is provided, even with --stacktrace
    monkeypatch.setattr(sys, "argv", ["payu", "list", "--stacktrace"])
    monkeypatch.setattr("payu.subcommands.list_cmd.runcmd", lambda *args, **kwargs: None)
    payu.cli.parse()
    output = capsys.readouterr().out
    assert "usage: payu" not in output
    assert "[-h] [--version]" not in output



def test__parse_runscript_error():
    """Test that the _parse_runscript raise an error when command is not found."""
    with pytest.raises(SystemExit, match="Unknown runscript command payu-invalid"):
        payu.cli._parse_runscript("invalid")

        
def test_submit_job_error_msg():
    """Test that informative error message is raised when job submission fails in suprocess (Slurm)."""
    # Set up a mock scheduler that returns a submission command
    mock_sched = MagicMock()
    mock_sched_type = MagicMock(return_value=mock_sched)
    mock_index = {'slurm': mock_sched_type}

    # Set up a failing subprocess.run
    mock_sched.submit.side_effect = subprocess.CalledProcessError(
        returncode=32, 
        cmd="sbatch submit_script.sh", 
        output=b"Submission failed", 
        stderr=b"Error details here")

    with patch("payu.cli.scheduler_index", mock_index):
        with pytest.raises(errors.PayuRuntimeError) as exc_info:
            payu.cli.submit_job(config={"scheduler": "slurm"}, script="submit_script.sh")
            assert "Error occurred while submitting job." in str(exc_info.value)
            assert "Exit code: 32" in str(exc_info.value)
            assert "STDOUT: Submission failed" in str(exc_info.value)
            assert "STDERR: Error details here" in str(exc_info.value)


def test_submit_job_error_msg_from_hpcpy():
    """ Test that error message is raised when HPCpy fails to submit a job (PBS). """
    # Set up a mock scheduler that returns a submission command
    mock_sched = MagicMock()
    mock_sched_type = MagicMock(return_value=mock_sched)
    mock_index = {'pbs': mock_sched_type}

    # Set up a failing HPCpy submission
    mock_sched.submit.side_effect = Exception("HPCpy submission failed")

    with patch("payu.cli.scheduler_index", mock_index):
        with pytest.raises(errors.PayuRuntimeError) as exc_info:
            payu.cli.submit_job(config={"scheduler": "pbs"}, script="submit_script.sh")
            assert "Error occurred while submitting a job to scheduler pbs" in str(exc_info.value)
            assert "Error: HPCpy submission failed" in str(exc_info.value)


@pytest.mark.parametrize(
        "job_info, in_hpc_node, scheduler, display_warning",
        [
            # Case 1: No failed jobs
            ({"runs": {}}, False, None, False),
            ({"runs": {}}, True, "pbs", False),
            ({"runs": {}}, True, "slurm", False),

            # Case 2: Failed jobs exist, but inside an HPC job
            ({"runs": {1: {"run": [{"exit_status": 1}]}}}, True, "pbs", False),
            ({"runs": {1: {"run": [{"exit_status": 1}]}}}, True, "slurm", False),
            # Case 3: Failed jobs exist, and outside an HPC job
            ({"runs": {1: {"run": [{"exit_status": 1}]}}}, False, None, True)

        ]
)
def test_warn_previous_failed_jobs(tmp_path, caplog, monkeypatch, 
                                   job_info, in_hpc_node, scheduler, display_warning):
    """Test that warn_previous_failed_jobs only shows a warning when 
    1. There is a failed job, and 
    2. The function is called outside of an HPC job."""
    caplog.set_level(logging.WARNING)

    expt=MagicMock()
    expt.archive_path = tmp_path / "archive"
    expt.control_path = tmp_path / "control"

    with patch("payu.cli.build_job_info") as mock_build_job_info:
        mock_build_job_info.return_value = job_info

        if scheduler == "pbs":
            monkeypatch.setenv("PBS_JOBID", "12345")
        elif scheduler == "slurm":
            monkeypatch.setenv("SLURM_JOB_ID", "12345")

        payu.cli.warn_previous_failed_jobs(expt, scheduler if in_hpc_node else 'pbs')
        if display_warning:
            assert "There are failed jobs in the previous run(s)." in caplog.text
        else:
            assert caplog.text == ""


def test_warn_previous_failed_jobs_handles_exception(caplog):
    """Test that warn_previous_failed_jobs handles exceptions gracefully."""
    caplog.set_level(logging.DEBUG)

    expt=MagicMock()

    with patch("payu.cli.build_job_info") as mock_build_job_info:
        mock_build_job_info.side_effect = Exception("Failed to build job info")

        payu.cli.warn_previous_failed_jobs(expt, 'pbs')
        assert "Unable to check for previous failed jobs: Failed to build job info" in caplog.text