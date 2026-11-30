# coding: utf-8
"""envmodules
   ==========

   A modular port of the Environment Modules Python ``init`` script
"""

import os
import shlex
import subprocess
import shutil
import payu.errors as errors

# Python 2.6 subprocess.check_output support
if not hasattr(subprocess, 'check_output'):
    from backports import check_output
    subprocess.check_output = check_output

DEFAULT_BASEPATH = '/opt/Modules'
DEFAULT_VERSION = 'v4.3.0'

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
Since payu 1.4.1, payu no longer automatically loads OpenMPI.
Please add the appropriate OpenMPI module to your config, for example:
  modules:
    load:
      - openmpi/<version>
 You can use `module avail openmpi` to check available versions."""

def setup(basepath=DEFAULT_BASEPATH, verbose=True):
    """Set the environment modules used by the Environment Module system."""

    module_version = os.environ.get('MODULE_VERSION', DEFAULT_VERSION)

    moduleshome = os.environ.get('MODULESHOME', None)

    if moduleshome is None:
        moduleshome = os.path.join(basepath, module_version)

    # Abort if MODULESHOME does not exist
    if not os.path.isdir(moduleshome):
        print('payu: warning: MODULESHOME does not exist; disabling '
              'environment modules.')
        try:
            del(os.environ['MODULESHOME'])
        except KeyError:
            pass
        return
    else:
        if verbose:
            print('payu: Found modules in {}'.format(moduleshome))

    os.environ['MODULE_VERSION'] = module_version
    os.environ['MODULE_VERSION_STACK'] = module_version
    os.environ['MODULESHOME'] = moduleshome

    if 'MODULEPATH' not in os.environ:
        module_initpath = os.path.join(moduleshome, 'init', '.modulespath')
        with open(module_initpath) as initpaths:
            modpaths = [
                line.partition('#')[0].strip()
                for line in initpaths.readlines() if not line.startswith('#')
            ]

        os.environ['MODULEPATH'] = ':'.join(modpaths)

    os.environ['LOADEDMODULES'] = os.environ.get('LOADEDMODULES', '')

    # Environment modules with certain characters will cause corruption
    # when MPI jobs get launched on other nodes (possibly a PBS issue).
    #
    # Bash processes obscure the issue at NCI, since it occurs in an
    # environment module function, and bash moves those to the end of
    # the environment variable list.
    #
    # NCI's mpirun wrapper is a bash script, and therefore "fixes" by doing
    # the shuffle and limiting the damage to other bash functions, but some
    # wrappers (e.g. OpenMPI 2.1.x) may not be present.  So we manually patch
    # the problematic variable here.  But a more general solution would be nice
    # someday.

    if 'BASH_FUNC_module()' in os.environ:
        bash_func_module = os.environ['BASH_FUNC_module()']
        os.environ['BASH_FUNC_module()'] = bash_func_module.replace('\n', ';')

def check_moduleshome_exist(command):
    """Check if MODULESHOME exists in os.environ."""
    if 'MODULESHOME' not in os.environ:
        print('payu: warning: No Environment Modules found; skipping {0} call.'
                ''.format(command))
        return False
    return True

def module(command, *args):
    """Run the modulecmd tool and use its Python-formatted output to set the
    environment variables."""

    if not check_moduleshome_exist(command):
        return

    modulecmd = ('{0}/bin/modulecmd'.format(os.environ['MODULESHOME']))

    cmd = '{0} python {1} {2}'.format(modulecmd, command, ' '.join(args))

    envs, _ = subprocess.Popen(shlex.split(cmd),
                               stdout=subprocess.PIPE).communicate()
    exec(envs)


def check_for_mpirun(user_added_paths):
    """Check if mpirun is available in the PATH."""
    # collect all mpirun paths from the user added PATH and $PATH itself
    search_paths = os.pathsep.join([*user_added_paths, os.environ.get('PATH', '')])

    # Use shutil.which to find the first mpirun in the search paths
    mpi_path = shutil.which('mpirun', path=search_paths)

    # If mpirun paths are all None, raise error
    if mpi_path is None:
        raise errors.PayuConfigError(MPI_NOT_FOUND_HELP)

    print(f'payu: Found mpirun executable at {mpi_path}.')

def cmd_to_load_module(modulepaths=None, module=None):
    """Return a string of commands required to load a module from the specified paths.
    If no modulepaths or module is specified, the command will only purge all modules."""
    cmds = ["module purge"]
    if modulepaths:
        cmds.append("module use " + " ".join(shlex.quote(p) for p in modulepaths))
    if module:
        cmds.append(f"module load {shlex.quote(module)}")
    return ' && '.join(cmds)

def get_modules_and_paths(cmd):
    """Run cmd in a shell subprocess and return (loaded modules, PATH entries) afterwards."""
    # Prepare a command to load the module and print the PATH variable
    cmd = (# Test without the init/bash but only the cmd, because we don't like moduleshome anymore
        f"{cmd} >/dev/null && "
        "printf '%s\\0%s' \"$LOADEDMODULES\" \"$PATH\""
    )

    result = subprocess.check_output(["/bin/bash", "-l", "-c", cmd], text=True)
    modules_str, path_str = result.split("\0", 1)

    return set(modules_str.strip().split(os.pathsep)) if modules_str else set(), set(path_str.strip().split(os.pathsep))

def modules_and_paths_added_by_user_module(user_modulepaths, user_module):
    """Get what paths and modules are added to the environment if a user module is loaded.
    Both are compared against a baseline environment after a module purge."""
    # Generate the command to purge and load the module
    purge_cmd = cmd_to_load_module()
    load_cmd = cmd_to_load_module(modulepaths=user_modulepaths, module=user_module)

    # Compare the PATH
    modules_before, path_before = get_modules_and_paths(purge_cmd)
    modules_after, path_after = get_modules_and_paths(load_cmd)

    return modules_after - modules_before, path_after - path_before

def check_user_modulepaths(user_modules, user_modulepaths):
    """ Check user-defined modules and filepaths.
    Return (paths, modules) that loading the user modules would add to the
    environment, worked out in subshells without loading them in this process.
    Returns two empty sets if Environment Modules isn't available."""
    if 'MODULESHOME' not in os.environ:
        print(
            'payu: warning: No Environment Modules found; ' +
            'skipping running module use/load commands for any module ' +
            'directories/modulefiles defined in config.yaml')
        return set(), set()
        
    # Check user-defined module paths exist
    for modulepath in user_modulepaths:
        if not os.path.isdir(modulepath):
            raise ValueError(
                f"Module directory is not found: {modulepath}" +
                "\n Check paths listed under `modules: use:` in config.yaml")

    for modulefile in user_modules:
        # Skip checking the auto-added 'openmpi' modulefile
        if modulefile == 'openmpi':
            continue
        # Check modulefile exists and is unique or has an exact match
        # Pass modulepaths so the check uses the correct search paths
        check_modulefile(modulefile, modulepaths=user_modulepaths)

    # Get what is added to PATH if user modules are loaded, without actually loading them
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
        raise ValueError(
            f"There are multiple modules available for {modulefile}:\n" +
            f"{output}\n{MULTIPLE_MODULES_HELP}")
    elif len(modules_avail) == 0:
        raise ValueError(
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
    modulecmd = f"{os.environ['MODULESHOME']}/bin/modulecmd bash"
    
    # Build the full bash command
    bash_commands = []
    
    if modulepaths:
        # Properly evaluate the module use command output before running the main command
        paths = " ".join(shlex.quote(p) for p in modulepaths)
        bash_commands.append(f'eval "$({modulecmd} use {paths})"')
    
    bash_commands.append(f"{modulecmd} {subcommand} {' '.join(args)}")
    
    # Run in bash shell to properly evaluate module commands
    return subprocess.run(
        ['/bin/bash', '-c', ' && '.join(bash_commands)],
        text=True,
        capture_output=True
    )