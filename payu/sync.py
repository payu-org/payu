"""Experiment post-processing - syncing archive to a remote directory

:copyright: Copyright 2011 Marshall Ward, see AUTHORS for details.
:license: Apache License, Version 2.0, see LICENSE for details.
"""

# Standard
import warnings
import glob
import os
import shutil
import subprocess
from ruamel.yaml import YAML
from pathlib import Path


# Local
from payu.fsops import list_sorted_archive_dirs
from payu.metadata import METADATA_FILENAME, UUID_FIELD
import payu.errors as errors

# Default datastore basename used by access_nri_intake.experiment.use_datastore
DATASTORE_NAME = 'experiment_datastore'

DEST_NOT_CONFIGURED_MSG ="""
There's is no configured `base_path` or `path` to sync output to.
In config.yaml, set either the `base_path` or `path`:
    sync:
        # With `base_path`, the name of the experiment will be automatically appended
        # Note that the experiment name will be the same as the payu archive directory
        base_path: BASE_PATH/TO/REMOTE/ARCHIVE
        
        # OR, set `path` to an absolute path. Ensure the path is unique to avoid overwriting existing output!
        path: PATH/TO/REMOTE/ARCHIVE/EXPT-NAME
"""

class SourcePath():
    """Helper class for building rsync commands - stores attributes
    of source paths to sync.
    Note: Protected paths are paths that shouldn't be removed
    locally if still running an experiment - i.e last output or last
    permanently archived and subsequent restarts
    """
    def __init__(self, path, protected=False, is_log_file=False):
        self.protected = protected
        self.path = path
        self.is_log_file = is_log_file

def filter_previous_runs(all_dir, prefix):
    """Given a list of directories of all runs (e.g., ['output001', 'output002']), 
    filter to only include dir that is less than or equal to current run."""
    if all_dir == []:
        return []

    current_run = os.environ.get('PAYU_CURRENT_RUN')
    if current_run is None:
        warnings.warn("PAYU_CURRENT_RUN environment variable not set. "
              "Syncing all runs in archive.")
        return all_dir

    for i in range(len(all_dir)-1, -1, -1):
        suffix = all_dir[i].removeprefix(prefix)

        # Only include suffix that is less than or equal to the current run
        if int(suffix) <= int(current_run):
            return all_dir[0:i+1]

    # Return empty list if no directories are <= current run
    return []

class SyncToRemoteArchive():
    """Class used for archiving experiment outputs to a remote directory"""

    def __init__(self, expt):
        self.expt = expt
        self.config = self.expt.config.get('sync', {})

        # Ignore the latest output/restart if flagged
        self.ignore_last = os.environ.get('PAYU_SYNC_IGNORE_LAST', False)

        # Use configured url to flag syncing to remote machine
        self.remote_url = self.config.get('url', None)
        self.remote_syncing = self.remote_url is not None

        self.source_paths = []

    def add_outputs_to_sync(self):
        """Add paths of outputs in archive to sync. The last output is
        protected"""
        all_outputs = list_sorted_archive_dirs(archive_path=self.expt.archive_path,
                                    dir_type='output')
        outputs = filter_previous_runs(all_outputs, prefix='output')
        outputs = [os.path.join(self.expt.archive_path, output)
                   for output in outputs]
        if len(outputs) > 0:
            last_output = outputs.pop()
            if not self.ignore_last:
                # Protect the last output
                self.source_paths.append(SourcePath(path=last_output,
                                                    protected=True))
        self.source_paths.extend([SourcePath(path) for path in outputs])

    def add_restarts_to_sync(self):
        """Add paths and protected paths of restarts in archive to sync.
        Last permanently-archived restart and subsequent restarts are
        protected (as local date-based restart pruning uses the last-saved
        restart as a checkpoint for a datetime)"""
        syncing_restarts = self.config.get('restarts', False)
        syncing_all_restarts = os.environ.get('PAYU_SYNC_RESTARTS', False)
        if not (syncing_all_restarts or syncing_restarts):
            return

        # Get sorted list of restarts in archive
        all_restarts = list_sorted_archive_dirs(archive_path=self.expt.archive_path,
                                     dir_type='restart')
        restarts = filter_previous_runs(all_restarts, prefix='restart')
        restarts = [os.path.join(self.expt.archive_path, restart)
                    for restart in restarts]
        if restarts == []:
            return

        # Find all restarts that will be 'permanently archived'
        pruned_restarts = self.expt.get_restarts_to_prune(
            ignore_intermediate_restarts=True)
        saved_restarts = [
            restart for restart in restarts
            if os.path.basename(restart) not in pruned_restarts
        ]

        # Sync only permanently saved restarts unless flagged to sync all
        to_sync = saved_restarts if not syncing_all_restarts else restarts

        # Protect last saved restart and any intermediate restarts
        if to_sync and saved_restarts:
            last_saved_index = to_sync.index(saved_restarts[-1])
            paths = to_sync[:last_saved_index]
            protected_paths = to_sync[last_saved_index:]
        else:
            protected_paths, paths = to_sync, []

        if self.ignore_last:
            # Remove the last restart from sync paths
            if protected_paths and protected_paths[-1] == restarts[-1]:
                protected_paths.pop()

        # Add to sync source paths
        self.source_paths.extend([SourcePath(path=path, protected=True)
                                  for path in protected_paths])
        self.source_paths.extend([SourcePath(path) for path in paths])

    def add_extra_source_paths(self):
        """Add additional paths to sync to remote archive"""
        paths = self.config.get('extra_paths', [])
        if isinstance(paths, str):
            paths = [paths]

        for path in paths:
            matching_paths = glob.glob(path)
            # First check if any matching paths exists
            if matching_paths:
                # Add extra paths to protected paths - so they can't be deleted
                self.source_paths.append(SourcePath(path=path, protected=True))
            else:
                warnings.warn(
                    f"No paths matching {path} found. "
                    "Failed to sync path to remote archive")

    def check_uuid(self):
        """Check if `metadata.yml` exists in the destination path.
        If yes, check if UUID is the same as current experiment UUID.
        If not the same, raise error."""
        metadata_path = Path(self.destination_path) / METADATA_FILENAME
        if metadata_path.exists():
            metadata = YAML().load(metadata_path)
            dest_uuid = metadata.get(UUID_FIELD, None)
            # Check if sync archive UUID {dest_uuid} matches 
            # the local payu archive UUID {self.expt.metadata.uuid}
            if dest_uuid is not None and dest_uuid != self.expt.metadata.uuid:
                raise errors.PayuRuntimeError(
                    "Mismatched experiment UUIDs in sync destination.\n"
                    f"UUID of experiment metadata in sync archive {self.destination_path}) "
                    f"does not match current experiment UUID. "
                    "Refusing to sync to avoid overwriting existing output."
                    )


    def set_destination_path(self, verbose=True):
        """set or create destination path to sync archive to"""
        # Check destination path
        dest_path = self.config.get('path', None)
        # If path does not exist, use base_path to sync
        # Full local destination directory is <base_path>/<expt_name>/
        if not dest_path:
            base_path = self.config.get('base_path', None)
            if base_path is not None and base_path != '':
                dest_path = os.path.join(base_path, self.expt.name, "")
            # When both path and base_path are not defined
            # flag it as false exists to raise error later
            else:
                if verbose:
                    print(DEST_NOT_CONFIGURED_MSG)
                raise errors.PayuConfigError("Sync path is not defined.")

        if not self.remote_syncing:
            # Create local destination directory if it does not exist
            os.makedirs(dest_path, exist_ok=True)
        else:
            # Syncing to remote machine
            remote_user = self.config.get('user', None)
            if remote_user is not None:
                dest_path = f'{remote_user}@{self.remote_url}:{dest_path}'
            else:
                dest_path = f'{self.remote_url}:{dest_path}'

        self.destination_path = dest_path
        if verbose:
            print(f"Syncing archive to: {self.destination_path}")
        self.check_uuid()

    def set_excludes_flags(self):
        """Add lists of patterns of filepaths to exclude from sync commands"""
        # Get any excludes
        exclude = self.config.get('exclude', [])
        if isinstance(exclude, str):
            exclude = [exclude]

        # Default to not exclude uncollated files or intake datastore
        exclude += [f"{DATASTORE_NAME}*", f".{DATASTORE_NAME}*"]

        exclude_uncollated = self.config.get('exclude_uncollated', False)
        if ( exclude_uncollated and "*.nc.*" not in exclude and 
            "--exclude *.nc.*" not in self.config.get('rsync_flags', []) ):
            exclude += ["*.nc.*"]

        excludes = ' '.join(['--exclude ' + pattern for pattern in exclude])

        self.excludes = excludes

    def build_cmd(self, source_path):
        """Given a source path to sync, return a rsync command"""
        cmd = self.base_rsync_cmd  
        if not source_path.protected:
            # No local delete option for protected paths
            cmd += f' {self.remove_files}'
        if not source_path.is_log_file:
            cmd += f' {self.excludes}'

        cmd += f' {source_path.path} {self.destination_path}'
        return cmd

    def run_cmd(self, source_path):
        """Given an source path, build and run rsync command"""
        cmd = self.build_cmd(source_path)
        print(f"Running command: {cmd}")
        try:
            subprocess.check_call(cmd, shell=True)
        except subprocess.CalledProcessError as e:
            warnings.warn(
                'Error rsyncing archive to remote directory.\n '
                f'Failed running command: {cmd}.\n'
                f'Error: {e}'
            )
            return

        if not source_path.protected and self.remove_local_dirs:
            # Only delete real directories; ignore symbolic links
            path = source_path.path
            if os.path.isdir(path) and not os.path.islink(path):
                print(f"Removing {path} from local archive")
                shutil.rmtree(path)

    def git_runlog(self):
        """Add git runlog to remote archive"""
        add_git_runlog = self.config.get("runlog", True)

        if add_git_runlog:
            # Currently runlog is only set up for local remote archive
            if self.remote_syncing:
                warnings.warn("Syncing the git runlog is not implemented "
                      "for syncing to a remote machine")
                return

            control_path = self.expt.control_path
            runlog_path = os.path.join(self.destination_path, "git-runlog")
            if not os.path.exists(runlog_path):
                # Create a bare repository, if it doesn't exist
                try:
                    print("Creating git-runlog bare repository clone"
                          f" at {runlog_path}")
                    cmd = f"git clone --bare {control_path} {runlog_path}"
                    subprocess.check_call(cmd, shell=True)
                except subprocess.CalledProcessError as e:
                    warnings.warn(
                        "Failed to create a bare repository. "
                        f"Error: {e}"
                    )
                    return
            else:
                # Update bare gitlog repo
                try:
                    print(f"Updating git-runlog at {runlog_path}")
                    cmd = f"git push {runlog_path}"
                    subprocess.check_call(cmd, shell=True, cwd=control_path)
                except subprocess.CalledProcessError as e:
                    warnings.warn(
                        "Failed to push git runlog to bare "
                        f"repository. Error: {e}"
                    )

    def run(self):
        """Build and run rsync cmds to remote remote archive """
        # Add outputs and restarts to source paths to sync
        self.add_outputs_to_sync()
        self.add_restarts_to_sync()

        # Add pbs, rendered job scripts and error logs to paths
        for log_type in ['error_logs', 'pbs_logs', 'job_scripts']:
            log_path = os.path.join(self.expt.archive_path, log_type)
            if os.path.isdir(log_path):
                self.source_paths.append(SourcePath(path=log_path,
                                                    is_log_file=True))
                
        # Add payu_jobs to protected paths
        job_file_path = os.path.join(self.expt.archive_path, 'payu_jobs')
        if os.path.isdir(job_file_path):
            self.source_paths.append(SourcePath(path=job_file_path,
                                                protected=True,
                                                is_log_file=True))

        # Add metadata path to protected paths, if it exists
        metadata_path = os.path.join(self.expt.archive_path, METADATA_FILENAME)
        if os.path.isfile(metadata_path):
            self.source_paths.append(SourcePath(path=metadata_path,
                                                protected=True))

        # Add any additional paths to protected paths
        self.add_extra_source_paths()

        # Set rsync command components
        self.set_destination_path()
        self.set_excludes_flags()

        # Set base rsync command
        default_flags = '-vrltoD --safe-links'
        rsync_flags = self.config.get('rsync_flags', default_flags)
        self.base_rsync_cmd = f'rsync {rsync_flags}'

        # Set remove local files/dirs options
        remove_files = self.config.get('remove_local_files', False)
        self.remove_files = '--remove-source-files' if remove_files else ''
        self.remove_local_dirs = self.config.get('remove_local_dirs', False)

        # Build and run all rsync commands
        for source_path in self.source_paths:
            self.run_cmd(source_path)

        # Add git runlog to remote archive
        self.git_runlog()
