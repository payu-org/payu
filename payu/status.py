"""
Methods used by the `payu status` command to display the status of
payu runs by inspecting the job files generated for telemetry,
scheduler stdout/stderr logs, and querying the scheduler
"""
from pathlib import Path
import re
from typing import Any, Optional
import warnings
from datetime import datetime
import json
import logging

from payu.schedulers import Scheduler
from payu.telemetry import (
    read_job_file,
    update_job_file,
    remove_job_file
)
from payu.fsops import resolve_file_path_with_symlink

logger = logging.getLogger(__name__)

LEGACY_JOB_TYPES = ["collate"]
ACTIVE_JOB_TYPES = ["run", "postarchive", "postscript", "sync", "catalog"]
SUPPORTED_JOB_TYPES = ACTIVE_JOB_TYPES + LEGACY_JOB_TYPES

LABEL_WIDTH = 18
LINE_WIDTH = 40

RERUN_HELP = (
    "To see the commands for rerunning failed jobs, use:\n"
    "    payu status --rerun-failed"
)

def find_file_match(pattern: str, path: Path) -> Optional[Path]:
    """Find a file matching the pattern in the given path"""
    files = list(path.glob(pattern))
    if not files:
        return None
    if len(files) > 1:
        warnings.warn(
            f"Multiple files found for pattern {pattern} in path {path}: "
            f"{files}."
        )
    return files[0]


def get_scheduler_log(
            pattern: str,
            control_path: Path,
            archive_path: Path,
        ) -> Optional[Path]:
    """Given a glob pattern, find the scheduler log file either in
    the control path or in the archive's pbs_logs path"""
    file = find_file_match(pattern, control_path)
    if file is None:
        file = find_file_match(pattern, archive_path / "pbs_logs")
    return file


def find_scheduler_logs(
            job_id: str,
            control_path: Path,
            archive_path: Path,
            type: str = "pbs",
        ) -> tuple[Optional[Path], Optional[Path]]:
    """Find the stdout and stderr log files for the scheduler job ID"""
    if not job_id:
        # No job ID - payu job could have run locally
        return None, None

    # TODO: Support non-default stderr and stdout file names
    if type == "pbs":
        # For PBS, the log files are named .o<jobid> and .e<jobid>
        job_id = job_id.split(".")[0]  # Remove any suffix
        stdout_pattern = f"*.o{job_id}"
        stderr_pattern = f"*.e{job_id}"
    elif type == "slurm":
        # For Slurm, the default log files are named slurm-<jobid>.out
        stdout_pattern = f"slurm-{job_id}.out"
        stderr_pattern = f"slurm-{job_id}.err"
    else:
        warnings.warn(f"Unsupported scheduler type: {type}")
        return None, None

    # Find the stdout and stderr log files
    stdout_path = get_scheduler_log(stdout_pattern, control_path, archive_path)
    stderr_path = get_scheduler_log(stderr_pattern, control_path, archive_path)
    return stdout_path, stderr_path


def get_job_file_list(
            archive_path: Path,
            run_number: Optional[int] = None,
            all_runs: Optional[bool] = False,
            type: str = "run",
            latest_num_only: Optional[bool] = False
        ) -> list[Path]:
    """
    Generate a list of run job files for the specified run number, all runs,
    or the latest run. 
    If latest_num_only is True, return the latest run number instead of the list of files.

    Filtering the files here, reduces the number of files to read and parse
    later on
    """
    payu_jobs = archive_path / "payu_jobs"
    if not payu_jobs.exists():
        return []

    if run_number is not None:
        return list(payu_jobs.glob(f"{run_number}/{type}/*.json"))

    if all_runs:
        return list(payu_jobs.glob(f"*/{type}/*.json"))

    # Latest run
    run_dirs = [
        d for d in payu_jobs.iterdir() if d.is_dir() and d.name.isdigit()
    ]
    if not run_dirs:
        return []
    latest_run = max(run_dirs, key=lambda d: int(d.name))

    # If latest_num_only is True, return the latest run number instead of the list of files
    if latest_num_only:
        return int(latest_run.name)

    return list(latest_run.glob(f"{type}/*.json"))

def display_wait_time(qtime, stime) -> Optional[str]:
    """Calculate the difference between the submit queue time and the start time/current time (if job is in queue)"""
    if qtime is None and stime is None:
        return None
    elif stime is None:
        start_time = datetime.now()
        label = "Current Queue Time"
    else:
        start_time = datetime.strptime(stime, "%a %b %d %H:%M:%S %Y")
        label = "Total Queue Time"

    submit_time = datetime.strptime(qtime, "%a %b %d %H:%M:%S %Y")
    wait_time = (start_time - submit_time).total_seconds()

    # Convert the queue time to a human-readable format
    wait_hr, rem = divmod(int(wait_time), 3600)
    wait_min, wait_sec = divmod(rem, 60)
    wait_time_str = f"{wait_hr}h {wait_min}m {wait_sec}s"
    
    if wait_time_str is not None:
        print(f"  {f'{label}:':<{18}} {wait_time_str}")
    return wait_time_str

def _sort_jobs_by_id_and_time(run_info_one_type):
    """Sort the run_info by job_id and start_time, if job_id is not available"""
    run_info_one_type.sort(key=lambda x: (
        # Sort by increasing job_id, and put these at the end
        x.get("job_id") or "",

        # Sort by increasing start time if no job_id (e.g., payu-run in login node)
        x.get("start_time") or "",
    ))

def _update_legacy_job_type(job_type):
    """Update legacy job types to the new job types"""
    if job_type == "collate":
        return "postarchive"
    return job_type

def build_job_info(
            archive_path: Path,
            control_path: Path,
            run_number: Optional[int] = None,
            all_runs: Optional[bool] = False,
            expt=None
        ) -> Optional[dict[str, Any]]:
    """
    Generate a dictionary of jobs information (exit status, stage),
    and mapping stdout and stderr files.

    This reads files for the specified run number, all runs,
    or the latest run.

    Expected output format:
    {
        "experiment_uuid": "uuid-string",
        "runs": {
            "3(run_number)": {
                "run": [
                    {...} //previous run jobs
                    {"job_id": "12345", ...}
                ],
                "postarchive": [
                    {...} //previous postarchive (collate) jobs
                    {"job_id": "12346", ...}
                ]
            }
        }
    }
    """
    status_data: dict[str, Any] = {}
    runs: dict[int, dict[str, list]] = {}
    for job_type in SUPPORTED_JOB_TYPES:
        job_files = get_job_file_list(archive_path, run_number, all_runs, type=job_type)
        # If no job files found for this type, skip to the next type
        if not job_files:
            continue

        for job_file in job_files:
            data = read_job_file(job_file)

            if "experiment_uuid" in data.get("experiment_metadata", {}):
                uuid = data["experiment_metadata"]["experiment_uuid"]
                status_data["experiment_uuid"] = uuid

            stdout, stderr = find_scheduler_logs(
                job_id=data.get("scheduler_job_id"),
                control_path=control_path,
                archive_path=archive_path,
                type=data.get("scheduler_type")
            )

            if job_type == "postscript" and "running" in data["stage"]:
                data = update_postscript_job_file(data, expt.scheduler, job_file, stdout, stderr)

            run_info = {
                "job_id": data.get("scheduler_job_id"),
                "stage": data.get("stage"),
                "exit_status": data.get(f"payu_{job_type}_status"),
                "stdout_file": str(stdout) if stdout else None,
                "stderr_file": str(stderr) if stderr else None,
                "job_file": str(job_file),
                "start_time": data.get("timings", {}).get("payu_start_time"),
                "depends_on": data.get("depends_on"),
            }

            if job_type == "run":
                run_info.update({
                    "run_id": data.get("payu_run_id"),
                    "model_exit_status": data.get("payu_model_run_status"),
                    "model_finish_time": data.get("model_finish_time"),
                    "payu_n_runs": data.get("payu_n_runs", 1),
                })

            run_num = int(data["payu_current_run"])

            # Update legacy job_type before building runs dictionary ("collate" -> "postarchive")
            updated_job_type = _update_legacy_job_type(job_type)

            runs.setdefault(run_num, {})
            runs[run_num].setdefault(updated_job_type, []).append(run_info)

    # If no job file found for any type, return {}
    if not runs:
        return {}
        
    status_data = _sort_run_jobs(runs, status_data, all_runs, expt)
    status_data = _add_current_model_time(status_data, expt)

    return status_data

def _sort_run_jobs(runs, status_data, all_runs, expt):
    """Sort runs and their jobs by run number and internal jobs. Filter to only the lates run if not all_runs."""
    # Sort runs by run number
    status_data["runs"] = dict(
        sorted(runs.items(), key=lambda item: int(item[0]))
    )
    # Sort internal jobs by start time
    for _, run_jobs in status_data["runs"].items():
        for job_type in run_jobs.keys():
            _sort_jobs_by_id_and_time(run_jobs[job_type])

            if not all_runs:
                # Use latest run/postarchive job
                run_jobs[job_type] = [run_jobs[job_type][-1]]

    return status_data

def _add_current_model_time(status_data, expt):
    """Add the current model time to the latest run's run_info if the stage is model-run"""
    # Get the current model time for run jobs
    latest_run_num = max(status_data["runs"].keys())
    latest_run_info = status_data["runs"][latest_run_num]["run"][-1]
    if latest_run_info.get("stage") == "model-run":
        try:
            cur_expt_time = expt.get_model_cur_expt_time()
            if cur_expt_time is not None:
                latest_run_info["cur_expt_time"] = cur_expt_time.isoformat()
            else:
                logger.debug("Cannot parse current experiment time: expected cftime.datetime but got None.")
        except (FileNotFoundError, IndexError, OSError, json.JSONDecodeError, ValueError, NotImplementedError) as e:
            logger.debug(f"Cannot parse current experiment time: {e}")
        except Exception as e:
            logger.warning(f"Unexpected error while parsing current experiment time: {e}")

    return status_data


def update_all_job_files(
            status_data: dict[str, Any],
            scheduler: Scheduler
        ) -> None:
    """
    Update job files in the queried job information.
    Removes queued jobs that have exited or been deleted before running.
    Updates the job file with the exit status if the job has exited.

    As this job queries the scheduler for running jobs, it is recommended to
    not run this method too frequently. NCI may consider repeated queries
    to the scheduler in quick succession as an attack. This is also why
    this method only queries the scheduler once for all jobs

    TODO: Parse the stdout files to get the exit status - this will
    require specific scheduler methods.
    """
    # Get all jobs status and exit codes from the scheduler
    all_jobs = scheduler.get_all_job_info()
    if all_jobs is None:
        warnings.warn("Failed to get job information from the scheduler")
        return

    # Flatten the dict of status_data to get each job types and each data
    all_type_and_data = (
        (job_type, data)
        for jobs in status_data.get("runs", {}).values()
        for job_type, data_list in jobs.items()
        for data in data_list
    )

    for job_type, data in all_type_and_data:
        job_id = data.get("job_id")
        if job_id is None or job_id == "":
            # No job ID, nothing to update
            continue

        # Get the stage and job file from the file data
        stage = data["stage"]
        job_file = Path(data["job_file"])
        run_status = data.get("exit_status")

        # Get job info from the scheduler data
        job_info = all_jobs.get(job_id)
        if job_info:
            job_info_dict = job_info.get("Jobs", {}).get(job_id, {})
            exit_status = job_info_dict.get("Exit_status")
            job_state = job_info_dict.get("job_state")
        else:
            exit_status = None
            job_state = None

        if exit_status and "queued" in stage:
            # Job has exited, but is still marked as queued in the job file
            remove_job_file(file_path=job_file)

        elif job_state == "F" and "queued" in stage:
            # Job is killed or deleted but still exists in the job file
            remove_job_file(file_path=job_file)

        elif job_info:
            # Job is found in the scheduler, update the job file with the latest info
            update_data={
                    "scheduler_job_info": job_info
                }

            if exit_status is not None and run_status is None:
                # Update the job file with the exit status if it has exited
                update_data[f"payu_{job_type}_status"] = exit_status

            update_job_file(
                file_path=job_file,
                data=update_data
            )
                
        else:
            # Job not found in scheduler
            if stage == "queued":
                remove_job_file(file_path=job_file)

            elif run_status is None:
                # Run status isn't set, so job must have exited earlier
                update_job_file(
                    file_path=job_file,
                    data={f"payu_{job_type}_status": 1}
                )
            
def print_line(label: str, key: Any, data: dict[str, Any], is_status: bool = False, description: str = "") -> None:
    """Print a line with label and value from the data, if it is defined. 
    If is_status is True, print the status string (Success/Failed) as well."""
    value = data.get(key)
    
    if value is not None and value != "":
        if is_status:
            status_str = "Success" if value == 0 else "Failed"
            print(f"  {f'{label}:':<{LABEL_WIDTH}} {value} ({status_str})")
        elif description:
            print(f"  {f'{label}:':<{LABEL_WIDTH}} {value}\n  {'':>{LABEL_WIDTH}}  ({description})")
        else:
            print(f"  {f'{label}:':<{LABEL_WIDTH}} {value}")


def display_log_job_files(run_info: dict[str, Any]) -> None:
    """Display the log and job files block inside the payu status output"""
    print_line("Output Log", "stdout_file", run_info)
    print_line("Error Log", "stderr_file", run_info)
    print_line("Job File", "job_file", run_info)
   

def display_job_info(data: dict[str, Any], archive_path: Path) -> None:
    """
    Display the job information in a human-readable way
    """
    runs = data.get("runs", {})
    if not runs:
        print("No run information available.")
        return    

    for run_number, jobs in runs.items():
        print("=" * LINE_WIDTH)
        print(f"Run: {run_number}")

        # Loop through the job types (run, collate/postarchive, postscript, sync) for the current run
        for job_type, job_list in jobs.items():
            # Display internal job(s) for each type
            for job_info in job_list:
                print(f"  {'-' * 13} {job_type.capitalize()} Info {'-' * 13}")
                print_line("Job ID", "job_id", job_info)
                print_line("Run ID", "run_id", job_info)
                print_line("Job Dependencies", "depends_on", job_info)
                print_line("Stage", "stage", job_info)

                # Read out qtime and stime from the job file and display queue time
                job_file = job_info.get("job_file")
                job_id = job_info.get("job_id")
                all_job_info = read_job_file(Path(job_file))
                qt_info = all_job_info.get("scheduler_job_info", {}).get("Jobs", {}).get(job_id, {})
                display_wait_time(qt_info.get("qtime", None), qt_info.get("stime", None))

                if job_type == "run":
                    print_line("Current Expt Time", "cur_expt_time", job_info)
                    print_line("Model Finish Time", "model_finish_time", job_info)
                    print_line("Model Exit Code", "model_exit_status", job_info, is_status=True)
                
                # Display exit status, run log and job file paths
                print_line("Exit Status", "exit_status", job_info, is_status=True)
                display_log_job_files(job_info)

    print("=" * LINE_WIDTH)

    # Display the number of remaining runs to be submitted
    display_remaining_runs(archive_path, runs)


def display_remaining_runs(archive_path: Path, 
                        runs: dict[int, dict[str, list]]) -> None:
    """
    Display the number of remaining runs to be submitted.
    This is determined by checking the payu_n_runs value in the latest run job file.
    """
    # Get the latest run number, could be [] if archive not found
    latest_run_num = get_job_file_list(archive_path, latest_num_only=True)
    if isinstance(latest_run_num, int):

        # Read the run_info of the last run
        latest_run_info = runs.get(latest_run_num, {}).get("run", [])
        if latest_run_info:
            latest_run_info = latest_run_info[-1]

            # If the exit status is ready and is non-zero,
            # Don't display the remaining runs
            exit_status = latest_run_info.get("exit_status")
            if exit_status is not None and exit_status != 0:
                return

            # Fetch remaining runs (payu_n_runs - 1)
            remaining_run_ct = int(latest_run_info.get("payu_n_runs", 1)) - 1
            
            if remaining_run_ct > 0:
                print(f"Remaining runs to be submitted: {remaining_run_ct}")
                print("=" * LINE_WIDTH)


def collect_expt_paths(expt):
    """Find the experiment paths (control, lab, work, archive, sync) and return them in a dictionary"""
    expt_paths = {}
    try:
        expt_paths = {
            "experiment_uuid": expt.metadata.uuid,
            "experiment_name": expt.name,
            "control_path": expt.control_path,
            "lab_path": expt.lab.basepath,
            "work_path": expt.work_path,
            "archive_path": expt.archive_path
        }

        sync_path = expt.get_sync_destination()
        expt_paths["sync_path"] = sync_path if sync_path is not None else "Unconfigured"

    except Exception as e:
        warnings.warn(f"Failed to collect experiment paths: {e}")
    return expt_paths

def display_expt_paths(expt_paths):
    """Display the experiment paths in a human-readable way"""
    if not expt_paths:
        print("No experiment paths available.")
        return

    print("=" * LINE_WIDTH)
    print("Experiment Paths:")
    print_line("Experiment UUID", "experiment_uuid", expt_paths)
    print_line("Experiment Name", "experiment_name", expt_paths)
    print_line("Control Directory", "control_path", expt_paths, description = "Where model configuration is stored")
    print_line("Laboratory Path", "lab_path", expt_paths, description = "Where model's laboratory is stored")
    print_line("Work Directory", "work_path", expt_paths, description = "Temporary directory for experiment runs")
    print_line("Archive Directory", "archive_path", expt_paths, description = "Where all experiment outputs are stored")
    print_line("Sync Destination", "sync_path", expt_paths, description = "Remote directory to sync outputs to")
    print("=" * LINE_WIDTH)


def parse_exit_status_from_logs(stdout):
    """
    Attempt to parse the exit status from stdout/stderr logs.
    
    Returns:
        Exit status code (int) if found, None otherwise
    """
    if not stdout or not stdout.exists():
        logger.debug(f"Stdout file {stdout} does not exist, cannot parse exit status.")
        return None
    
    try:
        content = stdout.read_text()
        # Look for a line that is "Exit status: N"
        match = re.search(r"Exit Status:\s*(\d+)", content)
        if match:
            return int(match.group(1))
    except (IOError, ValueError, OSError) as e:
        logger.debug(f"Could not read exit status from stdout file {stdout}: {e}")
    
    return None


def update_postscript_job_file(data, scheduler, job_file, stdout, stderr):
    """Check if the postscript log file exists, update the stage to exited and update scheduler info.
    Otherwise, update to running of status is "R".
    
    When the job has aged out of the scheduler, attempt to parse the exit status
    from the log files as a fallback mechanism.
    
    Return the updated job file data
    """
    job_id = data.get("scheduler_job_id")
        
    # If both stdout and stderr exist, update the stage to exited
    if stdout and stderr and stdout.exists() and stderr.exists():
        data["stage"] = "exited"

        exit_status = None
        if job_id and scheduler:
            # Update the scheduler info by querying the scheduler
            try:
                scheduler_info = scheduler.get_job_info(job_id)
            except Exception as e:
                # This job may never be executed
                logger.debug(f"Failed to query job info for job {job_id} from scheduler: {e}")
                scheduler_info = None
    
            if scheduler_info:
                # Job still in scheduler - get exit status from scheduler
                data["scheduler_job_info"] = scheduler_info
                exit_status = scheduler_info.get("Jobs", {}).get(job_id, {}).get("Exit_status")
            else:
                # Job has aged out - try to parse from logs
                logger.debug(f"Job {job_id} not found in scheduler, attempting to parse exit status from logs")
                exit_status = parse_exit_status_from_logs(stdout)
        
        if exit_status is not None:
            data["payu_postscript_status"] = exit_status

        update_job_file(job_file, data)

    # If stdout and stderr are not ready, check if job_state is running (happens when user called payu status --update)
    elif data.get("scheduler_job_info", {}).get("Jobs", {}).get(job_id, {}).get("job_state", None) == "R":
        data["stage"] = "running"
        update_job_file(job_file, data)
        
    return data


def filter_failed_jobs(data: dict[str, Any], job_types: list[str] | None = None) -> dict[str, Any]:
    """
    Filter the job information to only include the failed jobs. 
    If a job type is specified, filter by that type. Otherwise, include all job types.
    """
    runs = data.get("runs", {})
    if not runs:
        return data  # No runs to filter

    # If no job_types specified, default to show all job types
    if job_types is None:
        job_types = SUPPORTED_JOB_TYPES

    filtered_runs = {}

    for run_number, jobs in runs.items():
        for job_type, job_list in jobs.items():
            if job_type not in job_types:
                continue

            # Only check whether the latest job failed
            job_info = job_list[-1]
            exit_status = job_info.get("exit_status")
            if exit_status is not None and exit_status != 0:
                filtered_runs.setdefault(run_number, {}).setdefault(job_type, []).append(job_info)

    data["runs"] = filtered_runs
    return data


def display_failed_jobs(data: dict[str, Any], control_path: Path) -> None:
    """Display a table of failed jobs and their error log paths, after resolving to the archive symlink.
    Example output:
    ========================================
    Run   | Job type     | Error log
    ----------------------------------------
    1     | Collate      | archive/pbs_logs/1deg_jra55_ry_c.o185393047
    ----------------------------------------
    7     | Run          | archive/pbs_logs/1deg_jra55_ryf.o186418353
    ----------------------------------------
    8     | Run          | 1deg_jra55_ryf.o186839911
    8     | Postscript   | payu_postscript.o186840331
    ========================================"""

    runs = data.get("runs", {})
    if not runs:
        print("No failed jobs found.")
        return

    separator = "=" * LINE_WIDTH
    run_num_width = 5
    type_width = 12
    
    print(separator)
    print(f"{'Run':<{run_num_width}} | {'Job type':<{type_width}} | {'Error log'}")

    for run_number, jobs in runs.items():
        print("-" * LINE_WIDTH)

        for job_type, job_list in jobs.items():
            for job_info in job_list:
                # shorten the log path if symlink is related
                stdout_file = job_info.get("stdout_file")
                if stdout_file is None:
                    log_path = "No stdout file"
                else:
                    log_path = resolve_file_path_with_symlink(Path(stdout_file), control_path)

                print(
                    f"{str(run_number):<{run_num_width}} | "
                    f"{job_type:<{type_width}} | "
                    f"{log_path}"
                )   

    print(separator)
    print(RERUN_HELP)

