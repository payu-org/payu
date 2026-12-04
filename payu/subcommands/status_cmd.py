# coding: utf-8
from contextlib import redirect_stdout
import os
from pathlib import Path
import warnings
import json

from payu.metadata import MetadataWarning
from payu.laboratory import Laboratory
from payu.experiment import Experiment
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
    args.show_failed, args.filter_types
]

def runcmd(lab_path, config_path, json_output,
           update_jobs, all_runs, run_number, show_expt_paths=False,
           show_failed=False, filter_types=None):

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

    if show_failed:
        data = filter_failed_jobs(data, filter_types)

    if json_output:
        print(json.dumps(data, indent=4))
    elif show_failed:
        display_failed_jobs(data, control_path)
    else:
        display_job_info(data, archive_path)

runscript = runcmd
