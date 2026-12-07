""" Functions to support PBS based schedulers

:copyright: Copyright 2011 Marshall Ward, see AUTHORS for details.
:license: Apache License, Version 2.0, see LICENSE for details.
"""

# Standard library
import math
import os
from pathlib import Path
import re
import sys
from pint import UnitRegistry
import subprocess
from typing import Any, Dict, Optional
import warnings
from collections import Counter
import grp

import json
from tenacity import retry, stop_after_attempt, retry_if_exception_type
from datetime import datetime, timedelta
from filelock import SoftFileLease, Timeout
import hpcpy
import hpcpy.templates as ht

from payu.fsops import check_exe_path, atomic_write_file
from payu.manifest import Manifest
from payu.schedulers.scheduler import Scheduler
import payu.errors as errors

PBSNODE_TIMEOUT = 60
LOCK_TIMEOUT = 5
LOCK_LIFETIME = 8

SCRIPT_TEMPLATE = ht.PAYU_SIMPLE # pylint: disable=no-member

ureg = UnitRegistry()

def get_pbsnodes_cache_path() -> Path:
    """Get the path of pbsnodes.json cache file, 
    If not set, then use default cache path."""

    env_path = os.environ.get("PAYU_PBSNODES_CACHE")
    if env_path:
        return Path(env_path)
    else:
        cache_dir = os.environ.get('XDG_CACHE_HOME', Path.home() / ".cache")
        return Path(cache_dir) / "pbs" / "pbsnodes.json"

def check_pbsnode_file(pbsnodes_json_path):
    """ Check if pbsnodes.json file is recent (< 7 days) and rerun pbsnodes if not. """
    expire_day = 7
    refresh_cache_file = True
    
    # Check if pbsnodes.json exists
    if pbsnodes_json_path.exists():
        try:
            # Check if the file is recent (modified within the last 7 days)
            with pbsnodes_json_path.open() as f:
                pbsnodes_json = json.load(f)
        
            try:
                # Convert timestamp to float
                raw_timestamp = float(pbsnodes_json.get("timestamp"))
            except (ValueError, TypeError):
                # Convert None, empty string or invalid string to 0
                raw_timestamp = 0

            timestamp = datetime.fromtimestamp(raw_timestamp)

            if (datetime.now() - timestamp) < timedelta(days=expire_day):
                refresh_cache_file = False

        except json.JSONDecodeError:
            # Cache file is invalid, pass as it will be refreshed below
            pass

    # If the cached file is not recent or doesn't exist, rerun pbsnodes and cache the result
    if refresh_cache_file:   
        new_pbsnodes_json = _run_pbsnodes_json(timeout=PBSNODE_TIMEOUT)

        pbsnodes_json_path.parent.mkdir(parents=True, exist_ok=True)
        lock = SoftFileLease(
                str(pbsnodes_json_path) + ".lock", 
                lease_duration=LOCK_LIFETIME, 
                timeout=LOCK_TIMEOUT
                )
        try:
            with lock:
                atomic_write_file(pbsnodes_json_path, new_pbsnodes_json)
        except Timeout:
            warnings.warn(f"Could not acquire lock to write pbsnodes cache file {pbsnodes_json_path}.\n"
             f"Cache into {pbsnodes_json_path}.tmp instead.")
            atomic_write_file(pbsnodes_json_path.with_suffix(".tmp"), new_pbsnodes_json)
        

def read_pbsnode_file() -> Dict[str, Any]:
    """ Read pbsnodes.json file and return the parsed JSON data. """ 
    pbsnodes_json_path = get_pbsnodes_cache_path()
    check_pbsnode_file(pbsnodes_json_path)
    try:
        with pbsnodes_json_path.open() as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        raise errors.PayuRuntimeError(
            f"Failed to decode JSON from {pbsnodes_json_path} after timestamp checking."
        ) from e
        

def _run_pbsnodes_json(timeout: int) -> Dict[str, Any]:
    """Run pbsnodes -a -F json and return parsed Json output."""
    cmd = ["pbsnodes", "-a", "-F", "json"]
    try:
        pbsnodes_output = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as e:
        raise errors.PayuRuntimeError(
            f"Unable to collect pbs node info: command timed out after {timeout} seconds"
        ) from e

    try:
        return json.loads(pbsnodes_output.stdout)
    except json.JSONDecodeError as e:
        error_msg = (pbsnodes_output.stdout or "")
        raise errors.PayuRuntimeError(
            f"Failed to decode JSON output from pbsnodes command: {' '.join(cmd)}"
            f"\n Output: {error_msg}"
        ) from e


def get_user_groups() -> list:
    """Get the list of all groups the current user is in."""
    try:
        # get what groups the current user is in
        return [grp.getgrgid(gid).gr_name for gid in os.getgroups()]
    except Exception as e:
        # If the group doesn't exist, return False
        raise errors.PayuRuntimeError(f"Error checking group membership for current user: {e}")
    
def check_storage_access(storages: set, user_groups: list):
    """Check if the user has access to all storage paths, and raise error if not."""
    denied_storages = []
    for storage in storages:
        _, project = storage.split(os.path.sep)
        if project not in user_groups:
            denied_storages.append(storage)
    if len(denied_storages) > 0:
        raise errors.PayuRuntimeError(f"User is not a member of the following required storage projects: {', '.join(denied_storages)}.")


# TODO: This is a stub acting as a minimal port to a Scheduler class.
class PBS(Scheduler):
    name = "pbs"

    # Define walltime maps in (cpus, hours) for different queues
    WALLTIME_MAPS = {
        "normal": [
            (672, 48),
            (1440, 24),
            (2976, 10),
            (20736, 5),
        ],
        "express": [
            (480, 24),
            (3168, 5),
        ],
        "normalsr": [
            (1040, 48),
            (2080, 24),
            (4160, 10),
            (10400, 5),
        ],
        "expresssr": [
            (1040, 24),
            (2080, 5),
        ],
        "normalbw": [
            (336, 48),
            (840, 24),
            (1736, 10),
            (10080, 5),
        ],
        "expressbw": [
            (280, 24),
            (1848, 5),
        ],
        "normalsl": [
            (288, 48),
            (608, 24),
            (1984, 10),
            (3200, 5),
        ],
    }

    # Map payu queue names to pbsnode topology tags
    QUEUE_MAPS = {
        "normal":   "cpu-clx",
        "normalsr": "cpu-spr",
        "normalbw": "cpu-bdw",
        "normalsl": "cpu-skl",
        "express":   "cpu-clx",
        "expresssr": "cpu-spr",
        "expressbw": "cpu-bdw",
    }

    @classmethod
    def get_queue_walltime_hours(cls, queue: str, ncpus) -> int:
        """
        Get the queue walltime (in hours) for a given queue.
        """
        limits = cls.WALLTIME_MAPS.get(queue)
        if not limits:
            raise ValueError(f"Unknown queue: {queue}")

        # Check maximum cpu limit
        max_cpus = limits[-1][0]
        if ncpus > max_cpus:
            raise ValueError(
                f"Requested CPUs ({ncpus}) exceed maximum "
                f"for queue '{queue}' ({max_cpus})"
            )

        for cpu_limit, hours in limits:
            if ncpus <= cpu_limit:
                return hours

    @staticmethod
    def parse_walltime(walltime: int | str) -> float:
        # For time like inputs, yaml has auto-parsed correct time format (non-zero-padded formats) to int values
        # such as 1:30:00, 1:00, rather than 01:30:00 or 01:00
        # yaml also parse unquoted numeric values such as 05 as int(5)
        if isinstance(walltime, int):
            return walltime / 3600

        # for zero-padded formats
        s = walltime.strip()

        # covers numeric string like "05"
        if s.isdigit():
            return int(s) / 3600

        parts = s.split(":")

        if len(parts) == 2:
            # covers 01:00 format
            m, s = map(int, parts)
            h = 0
        elif len(parts) == 3:
            # covers 01:30:00 format
            h, m, s = map(int, parts)
        else:
            raise ValueError(f"Invalid walltime format: {walltime!r}")
        return (h*3600 + m*60 + s) / 3600

    @classmethod
    def validate_walltime_with_queue_limits(cls, walltime: int | str, queue: str, ncpus: int):
        requested_hours = cls.parse_walltime(walltime)
        limit = cls.get_queue_walltime_hours(queue, ncpus)
        if limit is not None and requested_hours > limit:
            raise errors.PayuConfigError(
                f"Requested walltime of {requested_hours} hours exceeds "
                f"the limit of {limit} hours for queue '{queue}' with "
                f"{ncpus} CPUs."
            )

    @staticmethod
    def mem_string_to_gb(size_str: str):
        """
        Convert size string to gigabytes.
        Input size is expressed as:
            integer[suffix]
        where suffix can be one of "b", "kb", "mb", "gb", "tb", "pb",
        """
        size_str = size_str.lower()
        suffixes = {
            "kb": ureg.kibibyte,
            "mb": ureg.mebibyte,
            "gb": ureg.gibibyte,
            "tb": ureg.tebibyte,
            "pb": ureg.pebibyte,
            "b": ureg.byte,
        }

        for suffix, unit in suffixes.items():
            if size_str.endswith(suffix):
                # Remove the suffix and convert to float
                size_str = size_str[: -len(suffix)]
                return (float(size_str) * unit).to(ureg.gibibyte).magnitude

        # If no suffix is found, assume it's in bytes
        warnings.warn(
            f"Memory string '{size_str}' has no unit suffix, assuming bytes.\n "
            "It is recommended to specify units explicitly (e.g. '100GB')."
        )
        return (float(size_str) * ureg.byte).to(ureg.gibibyte).magnitude
    
    @staticmethod
    def _mem_convert_kb_to_gb(mem_kb: str) -> int:
        s = str(mem_kb).strip().lower()
        if not s.endswith("kb"):
            raise ValueError(f"Memory string '{mem_kb}' is not in kb format")
        return int(s.replace("kb", "")) // (1024 * 1024)

    @classmethod
    def get_queue_node_shape(cls, queue: str) -> tuple[int, int]:
        """
        Get the node shape (cpu count and memory) for a given queue.
        """
        tag = cls.QUEUE_MAPS.get(queue)
        # collect all node information from pbsnodes
        data = read_pbsnode_file()

        ncpus, mem = [], []
        for node in data["nodes"].values():
            ra = node["resources_available"]
            if tag not in ra.get("topology", ""):
                continue
            ncpus.append(int(ra["ncpus"]))
            mem.append(cls._mem_convert_kb_to_gb(ra["mem"]))

        if not ncpus or not mem:
            raise ValueError(f"No nodes matched queue '{queue}' (tag '{tag}')")

        return Counter(ncpus).most_common(1)[0][0], Counter(mem).most_common(1)[0][0]

    @classmethod
    def validate_memory_with_queue_limits(cls, pbs_mem: str, queue: str, n_cpus: int):
        """
        Validate the requested memory against the queue limits.
        ----
        Parameters:
        pbs_mem: requested memory string from the config.
        queue: the queue name
        n_cpus: the number of CPUs requested.
        """
        try:
            req_mem_gb = cls.mem_string_to_gb(pbs_mem)
        except ValueError:
            raise ValueError(f"Memory string '{pbs_mem}' has invalid format, must end with PB, TB, GB, MB, KB, B, or no unit.")
        
        # Get the node shape for the queue
        cpu_per_node, mem_per_node = cls.get_queue_node_shape(queue)
        
        # Calculate the requested memory per node, node number is rounded up
        req_mem_per_node = req_mem_gb / math.ceil(n_cpus / cpu_per_node)

        if req_mem_per_node > mem_per_node:
            raise errors.PayuConfigError(
                f"You have requested more memory of {pbs_mem} (i.e., {req_mem_per_node:.2f}GB per node) "
                f"than the limit of {mem_per_node:.2f}GB per node for queue '{queue}'."
            )

    def submit(self, pbs_script, pbs_config, pbs_vars=None, python_exe=None, 
               dry_run=False, depends_on=None, postscript=False,
               archive_path=None, current_run=None, job_type=None):
        """Prepare a correct PBS command string"""
        # Initialisation
        if pbs_vars is None:
            pbs_vars = {}

        # Configure where rendered job script is written to,
        # Use the archive path if exists, otherwise use home directory
        if archive_path is not None:
            job_script_dir = Path(archive_path) / "job_scripts"
        else:
            job_script_dir = Path.home() / ".job_scripts"
            warnings.warn(
                f"Archive path is not set, using default job script directory: {job_script_dir}."
            )

        if current_run is not None:
            job_script_dir = job_script_dir / f"{current_run}" / f"{job_type}"

        # Initialise the PBSClient object
        client = hpcpy.client.pbs.PBSClient(job_script_dir = job_script_dir)

        if postscript:
            # Directly submit the postscript, no configuring the environment variables
            job_or_cmd = client.submit(job_script = f"{pbs_script}",
                            directives = ["-N payu_postscript"],
                            variables = pbs_vars,
                            dry_run = dry_run,
                            depends_on = depends_on,
                            )
    
            return job_or_cmd

        if python_exe is None:
            python_exe = sys.executable

        pbs_flags = []

        pbs_project = pbs_config.get('project', os.environ['PROJECT'])
        user_groups = get_user_groups()
        if pbs_project in user_groups:
            pbs_flags.append('-P {project}'.format(project=pbs_project))
        else:
            raise errors.PayuRuntimeError(f"User is not a member of the project '{pbs_project}' specified in config:project.")

        # Add PBS resource flags to the qsub command
        pbs_resources = ['walltime', 'ncpus', 'mem', 'jobfs']
        for res_key in pbs_resources:
            res_flags = []
            res_val = pbs_config.get(res_key)
            if res_val:
                res_flags.append(
                    '{key}={val}'.format(key=res_key, val=res_val)
                )
            if res_flags:
                pbs_flags.append('-l {res}'.format(res=','.join(res_flags)))

        # Add PBS jobname to qsub command
        # TODO: Need to pass lab.config_path somehow...
        pbs_jobname = pbs_config.get('jobname', os.path.basename(os.getcwd()))
        if pbs_jobname:
            # PBSPro has a 15-character jobname limit
            pbs_flags.append('-N {name}'.format(name=pbs_jobname[:15]))

        # Add PBS priority to qsub command
        pbs_priority = pbs_config.get('priority')
        if pbs_priority:
            pbs_flags.append('-p {priority}'.format(priority=pbs_priority))

        pbs_flags.append('-l wd')

        pbs_join = pbs_config.get('join', 'n')
        if pbs_join not in ('oe', 'eo', 'n'):
            raise errors.PayuRuntimeError(
                'Unknown qsub IO stream join setting.')
        else:
            pbs_flags.append('-j {join}'.format(join=pbs_join))

        # Check for storage mounts and add them to the qsub command
        storages = set()
        storage_config = pbs_config.get('storage', {})
        mounts = set(['/scratch', '/g/data'])
        for mount in storage_config:
            mounts.add(mount)
            for project in storage_config[mount]:
                storages.add(make_mount_string(encode_mount(mount), project))

        # Append any additional qsub flags here
        pbs_flags_extend = pbs_config.get('qsub_flags')
        if pbs_flags_extend:
            pbs_flags.append(pbs_flags_extend)

        payu_path = pbs_vars.pop('PAYU_PATH', os.path.dirname(sys.argv[0]))
        pbs_script = check_exe_path(payu_path, pbs_script)
        ctrl_path = pbs_config.get('control_path')

        # Check for storage paths that might need to be mounted in the
        # python and script paths
        extra_search_paths = [python_exe, payu_path, pbs_script, ctrl_path]

        laboratory_path = pbs_config.get('laboratory', None)
        if laboratory_path is not None:
            extra_search_paths.append(laboratory_path)
        short_path = pbs_config.get('shortpath', None)
        if short_path is not None:
            extra_search_paths.append(short_path)
    
        # Check for module use paths in config and add to search paths
        module_use_paths = pbs_config.get('modules', {}).get('use', [])
        module_names = pbs_config.get('modules', {}).get('load', None)
        extra_search_paths.extend(module_use_paths)

        # Check for sync path in config and add to search paths
        sync_config = pbs_config.get('sync', {})
        remote_sync_directory = sync_config.get('path', None) or sync_config.get('base_path', None)
        if remote_sync_directory is not None:
            extra_search_paths.append(remote_sync_directory)
        storages.update(find_mounts(extra_search_paths, mounts))
        storages.update(find_mounts(get_manifest_paths(), mounts))

        # Check for custom container launcher script environment variable
        launcher_script = os.environ.get('ENV_LAUNCHER_SCRIPT_PATH')
        if (
            launcher_script
            and Path(launcher_script).is_file()
            and os.access(launcher_script, os.X_OK)
        ):
            # Prepend the container launcher script to the python command
            # so the python executable is accessible in the container
            python_exe = f'{launcher_script} {python_exe}'

            # Add the container launcher script path to storage flags
            storages.update(find_mounts(launcher_script, mounts))

        # Check if user has access to all storages paths, and raise error if not
        check_storage_access(storages, user_groups)

        # Read PAYU_JOB_SCRIPT_TEMPLATE from pbs_vars if is provided by user
        job_script_template = pbs_vars.get('PAYU_JOB_SCRIPT_TEMPLATE', SCRIPT_TEMPLATE)  

        # Submit with HPCpy PBSClient
        job_or_cmd = client.submit(
                      directives = pbs_flags,
                      dry_run = dry_run,
                      queue = pbs_config.get('queue', 'normal'),
                      storage = list(storages) if storages else None,
                      variables = pbs_vars,
                      depends_on = depends_on,
                      # Override the job script template if specified in environment variable
                      job_script = job_script_template,
                      render = True,
                      python_exe = python_exe,
                      executable = pbs_script,
                      module_purge = True,
                      module_use = module_use_paths,
                      modules = ['pbs'] + (module_names if module_names else []),
                      )

        return job_or_cmd

    def resolve_script_template(self, pbs_vars, pbs_config):
        cli_template = pbs_vars.get('PAYU_JOB_SCRIPT_TEMPLATE', None)
        if cli_template is not None:
            return cli_template
        
        config_template = pbs_config.get('script_template', None)
        if config_template is not None:
            return os.path.abspath(os.path.expanduser(config_template))
        
        return SCRIPT_TEMPLATE

    def get_job_id(self, short: bool = True) -> Optional[str]:
        """Get PBS job ID

        Parameters
        ----------
        short: bool, default True
            Return shortened form of the job ID

        Returns
        ----------
        Optional[str]
            Job id if defined, None otherwise
        """

        jobid = os.environ.get('PBS_JOBID', '')

        if short:
            # Strip off '.rman2'
            jobid = jobid.split('.')[0]

        return jobid

    def get_job_info(self, jobid=None) -> Optional[Dict[str, Any]]:
        """
        Get information about the job from the PBS server

        Returns
        ----------
        Optional[Dict[str, Any]]
            Dictionary of information extracted from qstat output
        """
        if not jobid:
            jobid = self.get_job_id()

        info = None

        if not jobid == '' and jobid is not None:
            info = get_job_info_json(jobid)

        return info


    def get_all_job_info(self) -> Optional[Dict[str, Any]]:
        """
        Get information about all jobs from the PBS server

        Returns
        ----------
        Optional[Dict[str, Any]]
            Dictionary of information extracted from qstat output
        """
        info = get_job_info_json()
        if info is None:
            return None
        metadata = {k: v for k, v in info.items() if k != "Jobs"}  
        result = { 
            job_id: {**metadata, "Jobs": {job_id: job_info}}  
            for job_id, job_info in info.get("Jobs", {}).items()
        }  
        return result


@retry(retry=retry_if_exception_type(subprocess.TimeoutExpired), 
       stop=stop_after_attempt(3), 
       retry_error_callback=lambda a: None)
def get_job_info_json(
            job_id: Optional[str] = None
        ) -> Optional[Dict[str, Any]]:
    """
    Get full job information in JSON format from qstat. 
    If job_id is provided, get info for that job; otherwise, get info for
    all jobs.
    The qstat command is retried up to three times if it times out.
    If all attempts time out, return None. 
    Invalid JSON and subprocess errors are not retried and are raised after a warning.
    """
    cmd = ["qstat", "-xf", "-F", "json"]
    if job_id:
        cmd.append(job_id)

    # Parse the JSON output
    try:
        qstat_output = subprocess.run(
            cmd, capture_output=True, text=True, check=True, timeout=5
        )
        return json.loads(qstat_output.stdout)

    except subprocess.TimeoutExpired:
        # Retry if timeout
        warnings.warn(
            f"qstat command timed out: {' '.join(cmd)}. Retrying..."
        )
        raise

    except subprocess.CalledProcessError as e:
        # If qstat fails (e.g., job not found), warn and raise the error
        raise RuntimeError(
            f"Failed to query the scheduler: {' '.join(cmd)}"
            f"\nReturn code: {e.returncode}"
            f"\nstdout: {e.stdout}"
            f"\nstderr: {e.stderr}"
        )
    
    except json.JSONDecodeError as e:
        raise RuntimeError(
            f"Failed to decode JSON output from qstat command: {' '.join(cmd)}"
            f"\n Error: {e}"
        )

def encode_mount(mount):
    """
    Turn a mount point point into the keyword used to specify storages,
    i.e. remove path separators
    """
    return re.sub(os.path.sep, '', mount)


def make_mount_string(mount, project):
    """
    Return mount and project string used to specify storages
    """
    return "{mount}/{project}".format(mount=mount, project=project)


def find_mounts(paths, mounts):
    """
    Search a path for a matching mount point and return a set of unique
    NCI compatible strings to add to the qsub command
    """
    if not isinstance(paths, list):
        paths = [paths, ]
    if not isinstance(mounts, set):
        mounts = set(mounts)

    storages = set()

    for p in paths:
        for m in mounts:
            if p.startswith(m):
                # Find the number of path elements in the mount string
                offset = len(m.split(os.path.sep))
                # Relevant project code is the next element of the path
                # after the mount point. DO NOT USE os.path.split as it
                # is not consistent with trailing slash
                proj = p.split(os.path.sep)[offset]
                storages.add(make_mount_string(encode_mount(m), proj))
                break

    return storages


def get_manifest_paths():
    """
    Return a list of paths from manifest files to use to check for
    storage paths
    """
    tmpmanifest = Manifest(config={}, reproduce=False)
    tmpmanifest.load_manifests()

    return tmpmanifest.get_all_previous_fullpaths()
