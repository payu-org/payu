# coding: utf-8
"""envmodules
   ==========

   A modular port of the Environment Modules Python ``init`` script
"""

import os
import shlex
import subprocess
import shutil
import warnings
import payu.errors as errors


MODULE_NOT_FOUND_HELP = """ To fix module not being found:
- Check module name and version in config.yaml (listed under `modules: load:`)
- If module is found in a module directory, ensure this path is listed in
config.yaml under `modules: use:`, or run `module use` command prior to running
payu commands.
"""

MULTIPLE_MODULES_HELP = """ To fix having multiple modules available:
- Add version to the module in config.yaml (under `modules: load:`)
- Modify module directories in config.yaml (under `modules: use:`)
- Or modify module directories in user environment by using module use/unuse
commands, e.g.:
    $ module use dir # Add dir to $MODULEPATH
    $ module unuse dir # Remove dir from $MODULEPATH
"""

MPI_NOT_FOUND_HELP = """'mpirun' command not found in PATH.
Since payu 1.5.0, payu no longer automatically loads OpenMPI.
Please add the appropriate OpenMPI module to your config, for example:
  modules:
    load:
      - openmpi/<version>
 You can use `module avail openmpi` to check available versions."""

def _quote_all(items):
    return " ".join(shlex.quote(i) for i in items)

def module_available():
    """Check whether the `module` command is available in a login shell."""
    result = subprocess.run(
        ['/bin/bash', '-c', 'type', 'module'],
        text=True,
        check=True
    )

    return result.returncode == 0


def check_for_mpirun(user_added_paths, mpi_runcmd):
    """Check if mpirun is available in the PATH."""
    # collect all mpirun paths from the user added PATH and $PATH itself
    search_paths = os.pathsep.join([*user_added_paths, os.environ.get('PATH', '')])

    # Use shutil.which to find the first mpirun in the search paths
    mpi_path = shutil.which(mpi_runcmd, path=search_paths)

    # If mpirun paths are all None, raise error
    if mpi_path is None:
        raise errors.PayuConfigError(MPI_NOT_FOUND_HELP)

    # Emit a warning if more than one mpirun path is found
    mpi_dir = os.path.dirname(mpi_path)
    remaining_paths = [p for p in search_paths.split(os.pathsep) if p != mpi_dir]
    another_mpi_path = shutil.which(mpi_runcmd, path=os.pathsep.join(remaining_paths))
    if another_mpi_path:
        warnings.warn(f"Multiple mpirun executable found, including {mpi_path} and {another_mpi_path}.\n"
                      f"Using the first found for MPI runs.")

    print(f'payu: Found mpirun executable at {mpi_path}.')


def get_modules_and_paths(cmd):
    """Run cmd in a shell subprocess and return (loaded modules, PATH entries) afterwards."""
    # Prepare a command to load the module and print the PATH variable
    cmd = (# Test without the init/bash but only the cmd, because we don't like moduleshome anymore
        f"{cmd} >/dev/null && "
        "printf '%s\\0%s' \"$LOADEDMODULES\" \"$PATH\""
    )

    result = subprocess.check_output(["/bin/bash", "-c", cmd], text=True)
    modules_str, path_str = result.split("\0", 1)

    return set(modules_str.strip().split(os.pathsep)) if modules_str else set(), set(path_str.strip().split(os.pathsep))


def modules_and_paths_added_by_user_module(user_modulepaths, user_module):
    """Get what paths and modules are added to the environment if a user module is loaded.
    Both are compared against a baseline environment after a module purge."""
    # Generate the command to purge and load the module
    load_cmd = ["module purge"]
    if user_modulepaths:
        load_cmd.append("module use " + _quote_all(user_modulepaths))
    if user_module:
        load_cmd.append(f"module load {_quote_all([user_module])}")

    # Compare the PATH
    modules_before, path_before = get_modules_and_paths("module purge")
    modules_after, path_after = get_modules_and_paths(' && '.join(load_cmd))

    return modules_after - modules_before, path_after - path_before


def _check_modulepaths_exist(modulepaths):
    for modulepath in modulepaths:
        if not os.path.isdir(modulepath):
            raise errors.PayuConfigError(
                f"Module directory is not found: {modulepath}"
                "\n Check paths listed under `modules: use:` in config.yaml")

        
def check_user_modulepaths(user_modules, user_modulepaths):
    """ Check user-defined modules and filepaths.
    Return (paths, modules) that loading the user modules would add to the
    environment, worked out in subshells without loading them in this process.
    Returns two empty sets if Environment Modules isn't available."""
    # Check user-defined module paths exist
    _check_modulepaths_exist(user_modulepaths)

    if not module_available():
        warnings.warn(
            'payu: warning: No Environment Modules found; ' +
            'skipping running module use/load commands for any module ' +
            'directories/modulefiles defined in config.yaml')
        return set(), set()

    for modulefile in user_modules:
        # Check modulefile exists and is unique or has an exact match.
        check_modulefile(modulefile, modulepaths=user_modulepaths)

    # Compare the environment with all user modules loaded together against
    # a baseline after a module purge, each worked out in a single subshell
    added_paths = set()
    added_modules = set()
    for module in user_modules:
        try:
            modules, paths = modules_and_paths_added_by_user_module(user_modulepaths, module)
            added_modules |= modules
            added_paths |= paths
        except Exception as e:
            print(f"Error occurred while attempting to determine added paths for {module}: {e}")
        
    return added_modules, added_paths


def check_modulefile(modulefile: str, modulepaths: list = None) -> None:
    """Given a modulefile, check if modulefile exists, and there is
    a unique modulefile available - e.g. if it's version is specified.
    
    Parameters
    ----------
    modulefile : str
        The modulefile to check
    modulepaths : list, optional
        List of module paths to search. If provided, these paths are used
        during the check without permanently modifying MODULEPATH.
    """

    output = run_module_cmd("avail --terse", modulefile, modulepaths=modulepaths).stderr

    # Extract out the modulefiles available - strip out lines like:
    # /apps/Modules/modulefiles:
    modules_avail = [line for line in output.strip().splitlines()
                     if not (line.startswith('/') and line.endswith(':'))]

    # Remove () from end of modulefiles if they exist, e.g. (default)
    modules_avail = [mod.rsplit('(', 1)[0] for mod in modules_avail]

    # Modules are used for finding model executable paths - so check
    # for unique module, or an exact match for the modulefile name
    if len(modules_avail) > 1 and modules_avail.count(modulefile) != 1:
        raise errors.PayuConfigError(
            f"There are multiple modules available for {modulefile}:\n" +
            f"{output}\n{MULTIPLE_MODULES_HELP}")
    elif len(modules_avail) == 0:
        raise errors.PayuConfigError(
            f"Module is not found: {modulefile}\n{MODULE_NOT_FOUND_HELP}"
        )


def run_module_cmd(subcommand, *args, modulepaths=None):
    """Wrapper around subprocess module command that captures output.
    
    Parameters
    ----------
    subcommand : str
        The module subcommand (e.g., 'avail', 'load')
    *args : str
        Arguments to pass to the subcommand
    modulepaths : list, optional
        List of module paths to prepend to MODULEPATH for this command only.
        Does not modify the environment permanently.
    
    Returns
    -------
    subprocess.CompletedProcess
        The result of running the module command
    """
    # Build the full bash command
    bash_commands = []
    
    if modulepaths:
        bash_commands.append(f"module use {_quote_all(modulepaths)}")
        bash_commands.append(f"module {subcommand} {_quote_all(args)}")
    
    # Run in bash shell to properly evaluate module commands
    return subprocess.run(
        ['/bin/bash', '-c', ' && '.join(bash_commands)],
        text=True,
        capture_output=True
    )