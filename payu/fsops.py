"""payu.experiment
   ===============

   Basic file system operations for Payu

   :copyright: Copyright 2011 Marshall Ward, see AUTHORS for details.
   :license: Apache License, Version 2.0, see LICENSE for details.
"""

# Standard library
import errno
import os
from pathlib import Path
import re
import shutil
import sys
import shlex
import subprocess
from typing import Union, List, Any
import tempfile
import json
import stat
import warnings

# Extensions
from pint import UnitRegistry
from ruamel.yaml import YAML
from ruamel.yaml.constructor import DuplicateKeyError

# Local imports
import payu.errors as errors
ureg = UnitRegistry()

DEFAULT_CONFIG_FNAME = 'config.yaml'

# Lustre target paths for symbolic paths cannot be 60 characters (yes, really)
# Delete this once this bug in Lustre is fixed
CHECK_LUSTRE_PATH_LEN = True

# File extensions to script interpreters
EXTENSION_TO_INTERPRETER = {'.py': sys.executable,
                            '.sh': '/bin/bash',
                            '.csh': '/bin/tcsh'}

duplicate_key_warning = """
    ---------------------------
    Duplicate key found in config file.
    Payu will keep the first value for this key.
    --------------------------- """

# Entry point for postarchive job resources
POSTARCHIVE_JOB_KEYS = ('walltime', 'mem', 'ncpus', 'queue', 'jobname')

def movetree(src, dst, symlinks=False):
    """
    Code based on shutil copytree, but non-recursive
    as uses move for contents of src directory
    """
    names = os.listdir(src)
    os.makedirs(dst)
    for name in names:
        srcname = os.path.join(src, name)
        dstname = os.path.join(dst, name)
        if symlinks and os.path.islink(srcname):
            linkto = os.readlink(srcname)
            os.symlink(linkto, dstname)
        else:
            shutil.move(srcname, dstname)

    shutil.rmtree(src)


def _migrate_collate_config(config):
    """Move legacy collate options into config['postarchive'] hpc resources section and config['postarchive']['mom'] section.
    """
    postarchive = config.get('postarchive') or {}

    collate = config.pop('collate', None)
    
    if isinstance(collate, bool):
        collate = {'enable': collate}
    collate = dict(collate or {})

    # Older format: top-level collate_<option> keys
    prefixed_keys = [key for key in config if key.startswith('collate_')]
    for key in prefixed_keys:
        collate[key.removeprefix('collate_')] = config.pop(key)

    # Return if there is no legacy collate configuration.
    if collate == {} and not prefixed_keys:
        return postarchive

    warnings.warn(
        "The collate options in config.yaml are deprecated. "
        "Use the 'postarchive' section instead."
    )

    if prefixed_keys:
        warnings.warn("The following collate-prefixed keys are deprecated: {}.".format(
                ", ".join(prefixed_keys)))
        warnings.warn("Instead, use the 'postarchive' section with a 'mom' subdirectory "
                "and remove the 'collate_' prefix from the corresponding subkeys. "
                "Configure HPC resources in the 'postarchive' section.")

    mom = postarchive.get('mom', {})
    for key, value in collate.items():
        # For HPC resource keys, move to top-level postarchive section
        # For collate-specific options, move to postarchive.mom section
        section = postarchive if key in POSTARCHIVE_JOB_KEYS else mom

        # Skip migrating if entry already exists
        if key in section:
            warnings.warn(f"Skip migrating collate option '{key}' because it already exists in the postarchive section.")
            continue

        section[key] = value

    postarchive['mom'] = mom

    return postarchive

def is_postarchive_enabled(config):
    """Determine whether postarchive is enabled and should be submitting a HPC job."""
    postarchive = config.get('postarchive', {})

    # If postarchive.enable is explicitly set, use that value
    if 'enable' in postarchive:
        return bool(postarchive['enable'])

    # Extract the model config subdirectory and exclude the HPC resource keys
    model_sections = {key: value for key, value in postarchive.items() if isinstance(value, dict)}

    # If there are no model sections in postarchive, don't submit a postarchive job
    if not model_sections:
        return False

    # If any model section is configured, submit a postarchive job
    # By default, if a user configure a model section, they mean to enable its postarchive step
    if any(section.get('enable', True) for section in model_sections.values()):
        return True

    return False
    

def read_config(config_fname=None):
    """Parse input configuration file and return a config dict."""

    if not config_fname:
        config_fname = DEFAULT_CONFIG_FNAME

    try:
        with open(config_fname, 'r') as config_file:

            try:
                # Attempt to load config with duplicate key checking first
                yaml = YAML(typ='safe')
                yaml.allow_duplicate_keys = False
                config = yaml.load(config_file)

            except DuplicateKeyError as e:
                # Warn the user about duplicated keys,
                # Second attempt to load config with duplicated key allowed.
                warnings.warn("Details: " + str(e) + duplicate_key_warning, UserWarning)
                yaml = YAML(typ='safe')
                config_file.seek(0)
                yaml.allow_duplicate_keys = True
                config = yaml.load(config_file)
                

        # NOTE: A YAML file with no content returns `None`
        if config is None:
            config = {}
    except IOError as exc:
        if exc.errno == errno.ENOENT:
            warnings.warn(f'Configuration file {config_fname} not found!')
            config = {}
        else:
            raise

    config['postarchive'] = _migrate_collate_config(config)

    # Transform legacy archive config options
    archive_config = config.pop('archive', {})
    if type(archive_config) is bool:
        archive_config = {'enable': archive_config}
    config['archive'] = archive_config

    # Transform legacy modules config options
    modules_config = config.pop('modules', {})
    if type(modules_config) is list:
        modules_config = {'load': modules_config}
    config['modules'] = modules_config

    # Transform legacy mpi modulepath and mpu module version
    mpi_config = config.get('mpi', {})
    mpi_modulepath = mpi_config.pop('modulepath', None)
    mpi_version = mpi_config.pop('module', None)
    if mpi_modulepath:
        config["modules"].setdefault("use", []).extend(mpi_modulepath)
    if mpi_version:
        config['modules'].setdefault('load', []).append(mpi_version)

    # Transform submodels dict (keyed by name) into list format
    submodels_config = config.get('submodels')
    if isinstance(submodels_config, dict):
        submodels = []
        for submodel_name, submodel_config in submodels_config.items():
            if not isinstance(submodel_config, dict):
                raise errors.PayuConfigError(
                    f"Submodel '{submodel_name}' must be configured as a "
                    "mapping of options. For example:\n"
                    "submodels:\n"
                    "    atmosphere:\n"
                    "        model: um\n"
                    "        # other submodel configurations")
            if 'name' in submodel_config:
                raise errors.PayuConfigError(
                    f"Submodel '{submodel_name}' must not have a 'name' "
                    "field, as the name is given by the dictionary key")
            submodels.append({'name': submodel_name, **submodel_config})
        config['submodels'] = submodels

    # Local "control" path. Must be set here so it can be
    # scanned for storage points
    config["control_path"] = config.get('control',
                                        os.path.dirname(
                                            os.path.abspath(config_fname)))

    return config


def make_symlink(src_path, lnk_path):
    """Safely create a symbolic link to an input field."""

    # Check for Lustre 60-character symbolic link path bug
    if CHECK_LUSTRE_PATH_LEN:
        src_path = patch_lustre_path(src_path)
        lnk_path = patch_lustre_path(lnk_path)

    # os.symlink will happily make a symlink to a non-existent
    # file, but we don't want that behaviour
    # XXX: Do we want to be doing this?
    if not os.path.exists(src_path):
        return

    try:
        os.symlink(src_path, lnk_path)
    except EnvironmentError as exc:
        if exc.errno != errno.EEXIST:
            raise
        elif not os.path.islink(lnk_path):
            # Warn the user, but do not interrupt the job
            warnings.warn(f"Cannot create symbolic link to {src_path}; a file named "
                          f"{lnk_path} already exists.")
        else:
            # Overwrite any existing symbolic link
            if os.path.realpath(lnk_path) != src_path:
                os.remove(lnk_path)
                os.symlink(src_path, lnk_path)


def splitpath(path):
    """Recursively split a filepath into all directories and files."""

    head, tail = os.path.split(path)
    if tail == '':
        return head,
    elif head == '':
        return tail,
    else:
        return splitpath(head) + (tail,)


def patch_lustre_path(f_path):
    """Patch any 60-character pathnames, to avoid a current Lustre bug."""

    if CHECK_LUSTRE_PATH_LEN and len(f_path) == 60:
        if os.path.isabs(f_path):
            f_path = '/.' + f_path
        else:
            f_path = './' + f_path

    return f_path


def check_exe_path(payu_path, pbs_script):
    """Check a payu executable path is locateable """
    if not os.path.isabs(pbs_script):
        pbs_script = os.path.join(payu_path, pbs_script)

    if not os.path.isfile(pbs_script):
        raise errors.PayuRuntimeError(
            'Payu executable not found at {0}.'.format(pbs_script))

    return pbs_script


def is_conda():
    """Return True if python interpreter is in a conda environment"""

    return os.path.exists(os.path.join(sys.prefix, 'conda-meta'))


def list_sorted_archive_dirs(archive_path: Union[Path, str],
                      dir_type: str = "output") -> List[str]:
    """Return a sorted list of restart or output directories in archive"""
    naming_pattern = re.compile(fr"^{dir_type}[0-9][0-9][0-9]+$")

    if isinstance(archive_path, str):
        archive_path = Path(archive_path)

    dirs = []
    for path in archive_path.iterdir():
        real_path = path.resolve()
        if real_path.is_dir() and naming_pattern.match(path.name):
            dirs.append(path.name)

    dirs.sort(key=lambda d: int(d.removeprefix(dir_type)))
    return dirs


def atomic_write_file(
            file_path: Path,
            data: dict[str, Any],
        ) -> None:
    """Write the job information to a temporary file and
    replace the existing if it exists so the update is atomic"""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode='w', dir=file_path.parent, delete=False
    ) as temp_file:
        json.dump(data, temp_file, ensure_ascii=False, indent=4)
        temp_name = temp_file.name
    os.replace(temp_name, file_path)

    # Ensure status file has same permissions as parent directory
    os.chmod(file_path, stat.S_IMODE(file_path.parent.stat().st_mode))


def run_script_command(script_cmd: str, control_path: Path) -> None:
    """Run a user defined script or command.

    Parameters
    ----------
    script_cmd : string
        String of user-script command defined in configuration file
    control_path : Path
        The control directory of the experiment

    Raises
    ------
    PayuRuntimeError
        If there's was an error running the user-script
    """
    try:
        _run_script(script_cmd, control_path)
    except Exception as e:
        error_msg = (
            f"User defined script/command failed to run: {script_cmd}\n"
            f"Error: {e}"
        )

        raise errors.PayuRuntimeError(error_msg) from e


def needs_subprocess_shell(command: str) -> bool:
    """Check if command contains shell specific values. For example, file
    redirections, pipes or logical operators.

    Parameters
    ----------
    command: string
        String of command to run in subprocess call

    Returns
    -------
    bool
        Returns True if command requires a subprocess shell, False otherwise
    """
    shell_values = ['>', '<', '|', '&&', '$', '`']
    for value in shell_values:
        if value in command:
            return True
    return False


def env_with_python_path():
    """Return a copy of current environment variables with PATH
    modified to ensure the path to the python interpreter is the
    first entry (even if it was already in the PATH)."""
    # Get the directory of the current Python interpreter
    python_dir = os.path.dirname(sys.executable)

    # Copy current environment and PATH variable
    env = os.environ.copy()
    current_path = env.get("PATH", "")
    path_dirs = current_path.split(os.pathsep) if current_path else []

    # Remove the python dir if it already exists in PATH
    path_dirs = [p for p in path_dirs if p != python_dir]

    # Prepend the python dir to PATH
    env["PATH"] = os.pathsep.join([python_dir] + path_dirs)
    return env


def _run_script(script_cmd: str, control_path: Path) -> None:
    """Helper recursive function to attempt running a script command.

    Parameters
    ----------
    script_cmd : string
        The script command to attempt to run in subprocess call
    control_path: Path
        The control directory to use for resolving relative filepaths, if file
        is not found
    """
    # First try to interpret the argument as a full command
    try:
        if needs_subprocess_shell(script_cmd):
            subprocess.check_call(script_cmd, shell=True,
                                  env=env_with_python_path())
        else:
            subprocess.check_call(shlex.split(script_cmd),
                                  env=env_with_python_path())
        print(script_cmd)

    except FileNotFoundError:
        # Check if script is a file in the control directory
        cmd = control_path / script_cmd
        if cmd.is_file():
            _run_script(str(cmd), control_path)
        else:
            raise

    except PermissionError:
        # Guess the type of interpreter using the file extension
        _, file_ext = os.path.splitext(script_cmd)
        shell_name = EXTENSION_TO_INTERPRETER.get(file_ext, None)
        if shell_name:
            warnings.warn(
                f'Assuming that {os.path.basename(script_cmd)} '
                f'is a {os.path.basename(shell_name)} script based on the filename extension.')
            
            cmd = f'{shell_name} {script_cmd}'
            _run_script(cmd, control_path)
        else:
            raise


def get_size(work_path):
    """Return the total size of all files in the given path, in unit of GB."""
    total_size = 0
    for dirpath, _, filenames in os.walk(work_path):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            # skip if it is symbolic link
            if not os.path.islink(fp):
                total_size += os.path.getsize(fp)

    # Convert the total size from bytes to gigabytes
    return (int(total_size) * ureg.byte).to(ureg.gibibyte).magnitude

def str_to_bool(value):
    """Convert a boolean-like value to `bool`. Accepts a boolean directly, or a 
    case-insensitive string in: `{"true", "1", "false", "0"}`.
    """
    if isinstance(value, bool):
        return value
    if value.lower() in ('true', '1'):
        return True
    elif value.lower() in ('false', '0'):
        return False
    else:
        raise ValueError(f"Input is not acceptable. Please use 'True' or 'False' or '1' or '0'.")
    

def resolve_script_template(script_template, config):
    """ script_template can be provided in CLI > environment variable > config file."""
    if script_template:
        return script_template
    
    if os.environ.get('PAYU_JOB_SCRIPT_TEMPLATE', None):
        return os.environ.get('PAYU_JOB_SCRIPT_TEMPLATE', None)
    
    config_template = config.get('script_template', None)
    if config_template:
        return config_template

    return None

def resolve_file_path_with_symlink(file_path: Path, control_path: Path, symlink_name: str = "archive") -> str:
    """
    Show file_path relative to the control directory, going through the archive symlink
    when possible, e.g. archive/pbs_logs/double_gyre.o181113888.
    Falls back to the original absolute path if it isn't under the symlink target.
    """
    if file_path.is_relative_to(control_path):
        return str(file_path.relative_to(control_path))
    
    link = control_path / symlink_name
    if not link.is_symlink():
        return str(file_path)

    target = link.resolve()

    if file_path.is_relative_to(target):
        return str( symlink_name / file_path.relative_to(target))
    return str(file_path)
