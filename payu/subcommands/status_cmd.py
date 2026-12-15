# coding: utf-8
from contextlib import redirect_stdout
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import warnings
import json

import questionary

from payu.metadata import MetadataWarning
from payu.laboratory import Laboratory
from payu.experiment import Experiment
from payu.subcommands.prompts import (
    accessible_style,
    custom_qmark,
    qprint,
    safe_ask,
)
import payu.subcommands.args as args
from payu.status import (
    build_job_info,
    display_job_info,
    update_all_job_files,
    collect_expt_paths,
    display_expt_paths,
    filter_failed_jobs,
    display_failed_jobs,
)

title = 'status'
parameters = {'description': 'Display payu run information'}

arguments = [
    args.laboratory, args.config, args.json_output, args.update_jobs,
    args.all_runs, args.run_number, args.show_expt_paths,
    args.show_failed_jobs, args.job_types, args.rerun, args.assume_yes
]

def runcmd(lab_path, config_path, json_output,
           update_jobs, all_runs, run_number, show_expt_paths=False,
           show_failed_jobs=False, job_types=None, rerun=False,
           assume_yes=False):

    # Suppress output to os.devnull
    with open(os.devnull, 'w') as devnull, redirect_stdout(devnull):
        # Determine archive path
        lab = Laboratory(config_path=config_path, lab_path=lab_path)
        warnings.filterwarnings("error", category=MetadataWarning)
        
        expt = Experiment(lab, config_path=config_path)

        archive_path = Path(expt.archive_path)
        control_path = Path(expt.control_path)

    if show_expt_paths:
        expt_paths = collect_expt_paths(expt)
        if json_output:
            print(json.dumps(expt_paths, indent=4))
        else:
            display_expt_paths(expt_paths)
        return

    run_number = int(run_number) if run_number is not None else None

    if run_number is None and (show_failed_jobs or rerun):
        all_runs = True  # Show failed jobs across all runs unless a specific run number is provided

    data = build_job_info(
        control_path=control_path,
        archive_path=archive_path,
        run_number=run_number,
        all_runs=all_runs,
        expt=expt
    )
    if update_jobs:
        # Get the scheduler
        scheduler = expt.scheduler
        # Update the job files in data with the latest information
        # from the scheduler
        update_all_job_files(data, scheduler)
        # Rerun parsing job files to get the latest data
        data = build_job_info(
            archive_path=archive_path,
            control_path=control_path,
            run_number=run_number,
            all_runs=all_runs,
            expt=expt
        )

    # Filter out only failed job if --show-failed or --rerun-fails is specified
    if show_failed_jobs or rerun:
        data = filter_failed_jobs(data, job_types) 

    if rerun:
        rerun_failed_jobs(data, control_path, assume_yes)
        return

    if json_output:
        print(json.dumps(data, indent=4))
    elif show_failed_jobs:
        display_failed_jobs(data, control_path)
    else:
        display_job_info(data, archive_path)

runscript = runcmd


def build_rerun_commands(data) -> list[tuple[int, str, str]]:
    """Return a (run_number, job_type, command) for each failed job."""
    return [
        (
            run_number,
            job_type,
            shlex.join(["payu", job_type, "-i", str(run_number)]),
        )
        for run_number, jobs in data.get("runs", {}).items()
        for job_type in jobs
    ]


def rerun_failed_jobs(data, control_path=None, assume_yes=False) -> None:
    """Start a wizard to submit commands to rerun failed jobs.
    If assume_yes is True, submit all commands without prompting."""
    commands = build_rerun_commands(data)

    if not commands:
        print("No failed jobs found.")
        return

    if assume_yes:
        for _, _, command in commands:
            submit_command(command, control_path)
        return

    term_size = shutil.get_terminal_size((80, 20)) # default to 80x20 if unable to query terminal size
    dash_length = min(term_size.columns, 60)
    qprint("=" * dash_length)
    qprint("This wizard will guide you through rerunning failed jobs one by one.")
    qprint("Please enter your answer with [y] submit job, [n] skip, "
            "[e] edit command.")
    qprint("Press Ctrl+C to exit at any time.")
    qprint("=" * dash_length)

    stats = {"submitted": 0, "skipped": 0, "failed": 0,}
    for run_number, job_type, command in commands:
        answer = ask_for_action(job_type, run_number, command)

        if answer == "n":
            stats["skipped"] += 1
            continue

        if answer == "e":
            command = ask_for_updated_command(command)

        if submit_command(command, control_path):
            stats["submitted"] += 1
        else:
            stats["failed"] += 1

    qprint("=" * dash_length)
    qprint("Finished re-submitting failed jobs.")
    for action, count in stats.items():
        qprint(f"{action.capitalize()}: {count}")


def submit_command(command, control_path=None) -> bool:
    """Run a command in the control directory. Return True if it succeeded."""
    try:
        subprocess.run(
            shlex.split(command),
            cwd=control_path,
            text=True,
            capture_output=True,
            check=True,
        )

    except subprocess.CalledProcessError as e:
        print(f"--- Failed to execute '{command}' ---\nSubprocess exit code: {e.returncode}")
        if e.stderr:
            print(f"STDERR: {e.stderr}")
        if e.stdout:
            print(f"STDOUT: {e.stdout}")
        return False

    except OSError as e:
        print(f"--- Failed to execute '{command}' ---\nOS error: {e}")
        return False

    print(f"--- Successfully executed '{command}' ---")
    return True


def ask_for_action(job_type, run_number, command) -> str:
    """Ask the user for a yes/no/edit response and return the answer."""
    return safe_ask(questionary.text(
            f"Re-submit '{job_type}' job for run {run_number} [{command}] (y/n/e)?",
            qmark=custom_qmark,
            validate=lambda text: (
                text.strip().lower() in ("y", "n", "e")
                or "Please enter y, n or e."
            ),
            style=accessible_style,
        )).strip().lower()

def ask_for_updated_command(old_command) -> str:
    """Ask the user for an updated command and return it."""
    return safe_ask(questionary.text(
                    "Please enter the updated command:",
                    default=old_command,
                    validate=lambda text: (
                        bool(text.strip()) or "Command cannot be empty."
                    ),
                    style=accessible_style,
                    qmark = custom_qmark
                )).strip()