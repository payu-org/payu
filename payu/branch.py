"""Experiment branch support for payu's branch, clone and checkout commands

This may generate new experiment ID, updates, sets any
specified configuration in config.yaml and updates work/archive symlinks

:copyright: Copyright 2011 Marshall Ward, see AUTHORS for details.
:license: Apache License, Version 2.0, see LICENSE for details.
"""

import os
import warnings
from pathlib import Path
from typing import Optional
import shutil
import urllib
import logging

from ruamel.yaml import YAML, CommentedMap, constructor
import git

from payu.fsops import read_config, DEFAULT_CONFIG_FNAME, list_sorted_archive_dirs
from payu.laboratory import Laboratory
from payu.experiment import Experiment
from payu.metadata import UUID_FIELD, METADATA_FILENAME
from payu.git_utils import GitRepository, git_clone
import payu.errors as errors


# Setup logger
logger = logging.getLogger(__name__)

LAB_WRITE_ACCESS_ERROR = """
Failed to initialise laboratory directories. Skipping creating metadata,
setting up restart configuration, and archive/work symlinks.

To fix, first modify/remove the config.yaml options that determine laboratory
path. Then either run 'payu setup' or rerun checkout command with the current
git branch, e.g. `payu checkout -r  <RESTART_PATH> <CURRENT_BRANCH>`
"""

NO_CONFIG_FOUND_MESSAGE = """No configuration file found on this branch.
Skipping adding new metadata file and creating archive/work symlinks.

To find a branch that has a config file, you can:
    - Display local branches by running:
        payu branch
    - Or display remote branches by running:
        payu branch --remote

To checkout an existing branch, run:
    payu checkout BRANCH_NAME
Where BRANCH_NAME is the name of the branch"""

DEFAULT_PARENT_STRING = "BASE"

SCRIPT_TEMPLATE_TRACKING_MESSAGE = """Payu recommends tracking the custom job script template in Git.
Please add your template to the control directory and commit it."""

def check_restart(restart_path: Path) -> Path:
    """Checks if restart path exists and whether the archive already
    has pre-existing restarts. Returns a resolved restart path

    Parameters
    ----------
    restart_path: Path
        Absolute, or relative, restart path to start experiment from

    Returns
    ----------
    Optional[Path]
        Absolute restart path if a valid path, otherwise raise an error
    """

    # Check for valid path
    if not restart_path.exists():
        raise errors.PayuFileNotFoundError(f"Given restart path {restart_path} does not exist. "
                                           f"Skip setting 'restart' in config file.")

    # Resolve to absolute path
    restart_path = restart_path.resolve()
    return restart_path

def check_existing_restart_in_archive(archive_path: Path, restart_path: Path) -> None:
    """ Check for pre-existing restarts in archive 
    e.g., payu checkout -r restart existing_branch should trigger this warning"""
    if archive_path and archive_path.exists():
        if len(list_sorted_archive_dirs(archive_path, dir_type="restart")) > 0:
            warnings.warn((
                f"Pre-existing restarts found in archive: {archive_path}. "
                f"Payu will ignore 'restart: {restart_path}' in the config file."))
    return


def add_new_key_to_config(key: str, value: Path, config_path: Path) -> None:
    """Add a new key to the config file,
    e.g., add a restart path - which is used to start a run if there isn't a pre-existing restart in archive,
    or, add a shortpath - which overrides the default shortpath (e.g., /scratch/$PROJECT) for the laboratory
    """

    # Default ruamel yaml preserves comments and multiline strings
    try:
        yaml = YAML()
        config = yaml.load(config_path)
    except constructor.DuplicateKeyError as e:
        # PyYaml which is used to read config allows duplicate keys
        # These will get removed when the configuration file is modified
        warnings.warn(
            "Removing any subsequent duplicate keys from config.yaml"
        )
        yaml = YAML()
        yaml.allow_duplicate_keys = True
        config = yaml.load(config_path)

    # Add in restart path
    config[key] = str(value)

    # Write modified lines back to config
    yaml.dump(config, config_path)
    print(f"Added '{key}: {value}' to configuration file:",
          config_path.name)


def get_control_path(config_path: Path) -> Path:
    """Given the config path, return the control path"""
    # Note: Control path is set in read_config
    config = read_config(config_path)
    return Path(config.get('control_path'))


def check_config_path(config_path: Optional[Path] = None) -> Optional[Path]:
    """Checks if configuration file exists"""
    if config_path is None:
        config_path = Path(DEFAULT_CONFIG_FNAME)
        config_path.resolve()

    if not config_path.exists() or not config_path.is_file():
        print(NO_CONFIG_FOUND_MESSAGE)
        raise errors.PayuFileNotFoundError(f"Configuration file {config_path} not found")

    return config_path


def checkout_branch(branch_name: str,
                    is_new_branch: bool = False,
                    is_new_experiment: bool = False,
                    keep_uuid: bool = False,
                    start_point: Optional[str] = None,
                    restart_path: Optional[Path] = None,
                    config_path: Optional[Path] = None,
                    control_path: Optional[Path] = None,
                    model_type: Optional[str] = None,
                    lab_path: Optional[Path] = None,
                    short_path: Optional[Path] = None,
                    parent_experiment: Optional[str] = None) -> None:
    """Checkout branch, setup metadata and add symlinks

    Parameters
    ----------
    branch_name : str
        Name of branch to checkout/create
    is_new_branch: bool, default False
        Create new branch and mark as new experiment
    is_new_experiment: bool, default False
        Create new uuid for this experiment
    keep_uuid: bool, default False
        Keep UUID unchanged, if it exists - this overrides is_new_experiment
        if there is a pre-existing UUID
    start_point: Optional[str]
        Branch name or commit hash to start new branch from
    restart_path: Optional[Path]
        Restart path to start experiment from
    config_path: Optional[Path]
        Path to configuration file - config.yaml
    control_path: Optional[Path]
        Path to control directory - defaults to current working directory
    model_type: Optional[str]
        Type of model - used for creating a Laboratory
    lab_path: Optional[Path]
        Path to laboratory directory
    parent_experiment: Optional[str]
        Parent experiment UUID to add to generated metadata
    """
    if control_path is None:
        control_path = get_control_path(config_path)
    
    # Checkout branch
    repo = GitRepository(control_path, catch_error=True)
    if repo.repo is None:
        raise errors.PayuBranchError("Invalid repository, could not checkout branch.")
    # If is_new_branch is True, parent_hash records the hash of the parent commit,
    # otherwise parent_hash is None
    parent_hash = repo.checkout_branch(branch_name, is_new_branch, start_point)

     # If parent_experiment is set to DEFAULT_PARENT_STRING, set to start_point's experiment UUID
    if parent_experiment == DEFAULT_PARENT_STRING:
        print("Setting parent experiment to start point's experiment UUID")
        # Read experiment UUID from metadata on start point's branch
        start_branch = repo.get_branch()
        metadata = get_branch_metadata(start_branch)
        uuid = metadata.get(UUID_FIELD, None)
        
        if uuid is None:
            raise errors.PayuBranchError(
                "No UUID in metadata file. Cannot set parent experiment to current experiment."
            )

        parent_experiment = uuid

    # Build a dictionary to store information about parent experiment
    parent_info = {'parent_experiment': parent_experiment, 'parent_hash': parent_hash}

    # Check config file exists on checked out branch
    config_path = check_config_path(config_path)

    # Add shortpath to config if specified
    if short_path:
        add_new_key_to_config('shortpath', short_path, config_path=config_path)

    # Initialise Lab
    lab = Laboratory(model_type, config_path, lab_path)
    try:
        lab.initialize()
    except PermissionError:
        print(LAB_WRITE_ACCESS_ERROR)
        raise

    # Setup metadata
    is_new_experiment = is_new_experiment or is_new_branch

    # Gets valid prior restart path
    prior_restart_path = None
    if restart_path:
        # Check if restart path exists and resolve to an absolute path
        prior_restart_path = check_restart(restart_path=restart_path)
    if prior_restart_path:
        add_new_key_to_config('restart', prior_restart_path, config_path=config_path)

    # Get model start time and Create/update and commit metadata file
    expt = Experiment(lab, 
                set_template_values=True,
                is_new_experiment=is_new_experiment, 
                keep_uuid=keep_uuid, 
                parent_info=parent_info)

    # Switch/Remove/Add archive and work symlinks
    experiment = expt.metadata.experiment_name
    switch_symlink(Path(lab.archive_path), control_path, experiment, 'archive')
    switch_symlink(Path(lab.work_path), control_path, experiment, 'work')

    if prior_restart_path:
        # Check for pre-existing restarts in archive and warn user if restart:in config will be ignored
        check_existing_restart_in_archive(expt.metadata.archive_path, prior_restart_path)

def switch_symlink(lab_dir_path: Path, control_path: Path,
                   experiment_name: str, sym_dir: str) -> None:
    """Helper function for removing and switching work and archive
    symlinks in control directory"""
    dir_path = lab_dir_path / experiment_name
    sym_path = control_path / sym_dir

    # Remove symlink if it already exists
    if sym_path.is_symlink():
        previous_path = sym_path.resolve()
        sym_path.unlink()
        print(f"Removed {sym_dir} symlink to {previous_path}")

    # Create symlink, if experiment directory exists in laboratory
    if dir_path.exists():
        sym_path.symlink_to(dir_path)
        print(f"Added {sym_dir} symlink to {dir_path}")

def validate_repo_url(repository: str) -> None:
    """Validate the repository URL or path.

    Parameters:
        repository: str
            Git URL or path to Git repository to validate
    """
    split_url = urllib.parse.urlsplit(repository)
    if split_url.netloc != 'github.com':
        return # Not a GitHub URL, skip validation

    # Check if the URL is /<org>/<repo> format
    path = split_url.path
    parts = path.strip("/").split("/")
    if len(parts) != 2:
        raise errors.PayuBranchError(
            f"Malformed GitHub repository URL: {repository}.\n"
            "Expected one of the following formats:\n"
            "   https://github.com/<org>/<repo>,\n"
            "   https://github.com/<org>/<repo>/tree/<branch> (clone wizard only).\n"
            "Please check the URL and try again."
        )


def clone(repository: str,
          directory: Path,
          branch: Optional[str] = None,
          start_point: Optional[str] = None,
          new_branch_name: Optional[str] = None,
          keep_uuid: bool = False,
          model_type: Optional[str] = None,
          config_path: Optional[Path] = None,
          lab_path: Optional[Path] = None,
          restart_path: Optional[Path] = None,
          parent_experiment: Optional[str] = None,
          short_path: Optional[Path] = None) -> None:
    """Clone an experiment control repository.

    Parameters:
        repository: str
            Git URL or path to Git repository to clone
        directory: Path
            The control directory where the repository will be cloned
        branch: Optional[str]
            Name of branch to checkout during the git clone
        start_point: Optional[str]
            Branch-name/commit/tag to start new branch from
        new_branch_name: Optional[str]
            Name of new branch to create and checkout
        keep_uuid: bool, default False
            Keep UUID unchanged, if it exists
        config_path: Optional[Path]
            Path to configuration file - config.yaml
        control_path: Optional[Path]
            Path to control directory - defaults to current working directory
        model_type: Optional[str]
            Type of model - used for creating a Laboratory
        lab_path: Optional[Path]
            Path to laboratory directory
        restart_path: Optional[Path]
            Restart path to start experiment from
        parent_experiment: Optional[str]
            Parent experiment UUID to add to generated metadata
        short_path: Optional[Path]
            Add user-specified shortpath in config, e.g., /scratch/specified-$PROJECT

    Returns: None

    Note: branch, if defined, can be set to avoid initially checking out the
    default branch during git clone - this is useful for repositories where
    the default branch is not a payu configuration.
    """
    # Resolve directory to an absolute path
    control_path = directory.resolve()

    if control_path.exists():
        raise errors.PayuBranchError(
            f"Directory path `{control_path}` already exists. "
            "Clone to a different path, or cd into the existing directory "
            "and use `payu checkout` if it is the same git repository"
        )

    # Check -b is set when -s/--start-point is set
    if start_point is not None and new_branch_name is None:
        raise errors.PayuBranchError(
            "Starting from a specific commit or tag requires a new branch "
            "name to be specified. Use the --new-branch/-b flag in payu clone "
            "to create a new git branch.\n"
            "For more infomation on payu clone, run `payu clone --help`"
        )

    # git clone the repository
    validate_repo_url(repository)
    repo = git_clone(repository, control_path, branch)

    if restart_path:
        # Check path exists and resolve to an absolute path
        restart_path = check_restart(restart_path)

    owd = os.getcwd()
    try:
        # cd into cloned directory
        os.chdir(control_path)

        # Use checkout wrapper
        if new_branch_name is not None:
            # Create and checkout new branch
            checkout_branch(is_new_branch=True,
                            keep_uuid=keep_uuid,
                            branch_name=new_branch_name,
                            restart_path=restart_path,
                            config_path=config_path,
                            control_path=control_path,
                            model_type=model_type,
                            lab_path=lab_path,
                            short_path=short_path,
                            parent_experiment=parent_experiment,
                            start_point=start_point)
        else:
            # Checkout branch
            if branch is None:
                branch = repo.get_branch_name()

            checkout_branch(branch_name=branch,
                            config_path=config_path,
                            keep_uuid=keep_uuid,
                            restart_path=restart_path,
                            control_path=control_path,
                            model_type=model_type,
                            lab_path=lab_path,
                            short_path=short_path,
                            is_new_experiment=True,
                            parent_experiment=parent_experiment)
    

    except (errors.PayuBranchError, errors.PayuFileNotFoundError) as e:
        # Remove directory if incomplete checkout
        shutil.rmtree(control_path, ignore_errors=True)
        msg = (
            f"Incomplete checkout. Checkout error: {e}\n"
            "Please try one of the following:\n"
            "    Choose a source branch with a valid payu configuration file, \n"
            "    Use --branch/-B to checkout an existing branch, \n"
            "    Modify or remove the new branch flag: --new-branch/-b, \n"
            "For more information on payu clone, please run `payu clone --help`"
        )
        raise errors.PayuBranchError(msg)
    finally:
        # Change back to original working directory
        os.chdir(owd)

    print(f"To change directory to control directory run:\n  cd {directory}")


def get_branch_metadata(branch: git.Head) -> Optional[CommentedMap]:
    """Return dictionary of branch metadata if it exists, None otherwise"""
    for blob in branch.commit.tree.blobs:
        if blob.name == METADATA_FILENAME:
            # Read file contents
            metadata_content = blob.data_stream.read().decode('utf-8')
            return YAML().load(metadata_content)


def contains_config(branch: git.Head) -> bool:
    """Checks if config file in defined in given branch"""
    contains_config = False
    for blob in branch.commit.tree.blobs:
        if blob.name == DEFAULT_CONFIG_FNAME:
            contains_config = True
    return contains_config


def print_branch_metadata(branch: git.Head, verbose: bool = False):
    """Display given Git branch UUID, or if config.yaml or metadata.yaml does
    not exist.

    Parameters:
        branch: git.Head
            Branch object to parse commit tree.
        verbose: bool, default False
            Display entire metadata files
        remote: bool, default False
            Display remote Git branches

    Returns: None
    """
    # Print branch info
    if not contains_config(branch):
        print(f"    No config file found")
        return

    metadata = get_branch_metadata(branch)

    if metadata is None:
        print("    No metadata file found")
        return

    if verbose:
        # Print all non-null metadata values
        for key, value in metadata.items():
            if value:
                print(f'    {key}: {value}')
    else:
        # Print uuid
        uuid = metadata.get(UUID_FIELD, None)
        if uuid is not None:
            print(f"    {UUID_FIELD}: {uuid}")
        else:
            print(f"    No UUID in metadata file")


def list_branches(config_path: Optional[Path] = None,
                  verbose: bool = False,
                  remote: bool = False):
    """Display local Git branches UUIDs.

    Parameters:
        verbose: bool, default False
            Display entire metadata files
        remote: bool, default False
            Display remote Git branches

    Returns: None"""
    control_path = get_control_path(config_path)
    git_repo = GitRepository(control_path)

    current_branch = git_repo.get_branch()
    print(f"* Current Branch: {current_branch.name}")
    print_branch_metadata(current_branch, verbose)

    if remote:
        branches = git_repo.remote_branches_dict()
        label = "Remote Branch"
    else:
        branches = git_repo.local_branches_dict()
        label = "Branch"

    for branch_name, branch in branches.items():
        if branch != current_branch:
            print(f"{label}: {branch_name}")
            print_branch_metadata(branch, verbose)


def check_script_template_tracked(script_template: Path, config_path: Path) -> None:
    """Print a message to the user about the script template being used.
    Print recommend tracking message if the script template is not tracked by Git.

    Parameters:
        script_template: Path
            Path to the script template being used
    """
    logger.info(f"Using custom job script template: {script_template}.")

    control_path = get_control_path(config_path)
    git_repo = GitRepository(control_path)
    if not git_repo.is_tracked(script_template):
        logger.info(SCRIPT_TEMPLATE_TRACKING_MESSAGE)