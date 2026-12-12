"""payu.experiment ===============

   Interface to an individual experiment managed by payu

   :copyright: Copyright 2011 Marshall Ward, see AUTHORS for details.
   :license: Apache License, Version 2.0, see LICENSE for details.
"""

from __future__ import print_function

# Standard Library
import datetime
from functools import wraps
import os
import resource
import sys
import shlex
import shutil
import subprocess as sp
import sysconfig
import time
from pathlib import Path
import warnings
import pwd
import logging

# Extensions
from ruamel.yaml import YAML
from packaging import version
import hpcpy

client = hpcpy.client.pbs.PBSClient()

# Local
import payu
from payu import envmod
from payu.fsops import make_symlink, read_config, movetree
from payu.fsops import list_sorted_archive_dirs
from payu.fsops import run_script_command
from payu.fsops import get_size, str_to_bool
from payu.schedulers import index as scheduler_index, DEFAULT_SCHEDULER_CONFIG
from payu.models import index as model_index
from payu.runlog import Runlog
from payu.manifest import Manifest
from payu.calendar import parse_date_offset
from payu.sync import SyncToRemoteArchive, DATASTORE_NAME
from payu.metadata import Metadata
import payu.telemetry as telemetry
from payu.git_utils import get_git_repository
import payu.errors as errors


# Setup logger
logger = logging.getLogger(__name__)

logger = logging.getLogger(__name__)

# Environment module support on vayu
core_modules = ['python', 'payu']

# Default payu parameters
default_restart_freq = 5

def timeit(time_name):
    """Decorator to time a function and store the elapsed time in seconds
    to the timings dictionary in the class"""
    def decorator(func):
        @wraps(func)
        def wrapper(self, *args, **kwargs):
            start_time = time.perf_counter()
            result = func(self, *args, **kwargs)
            elapsed_time = time.perf_counter() - start_time
            self.timings[time_name] = elapsed_time
            return result
        return wrapper
    return decorator


class Experiment(object):
    def __init__(self, lab, reproduce=None, force=False, metadata_off=False, config_path=None, 
                 is_new_experiment=False, keep_uuid=False, set_template_values=False, parent_info=None,
                 runlog_off=False, repeat=False):
        self.init_timings()
        self.lab = lab
        self.config_path = config_path
        # Check laboratory directories are writable
        self.lab.initialize()

        if not force:
            # check environment for force flag under PBS
            self.force = os.environ.get('PAYU_FORCE', False)
        else:
            self.force = force

        # Initialise experiment metadata - uuid and experiment name
        self.metadata = Metadata(Path(lab.archive_path), disabled=metadata_off, config_path=config_path)
        self.metadata.setup(is_new_experiment=is_new_experiment, keep_uuid=keep_uuid)

        self.modules = set()

        self.config = read_config(config_path)

        # Payu experiment type
        self.debug = self.config.get('debug', False)
        self.postscript = self.config.get('postscript')
        # repeat prioritise CLI flag > environment variable > config.yaml
        if not repeat:
            repeat = str_to_bool(os.environ.get('PAYU_REPEAT', False)) or self.config.get('repeat', False)
        self.repeat = repeat

        # Configuration
        self.expand_shell_vars = True

        # Model run time
        self.runtime = None
        if ('calendar' in self.config and
                'runtime' in self.config['calendar']):
            self.runtime = self.config['calendar']['runtime']

        # Stacksize
        # NOTE: Possible PBS issue in setting non-unlimited stacksizes
        stacksize = self.config.get('stacksize', 'unlimited')
        try:
            self.set_stacksize(stacksize)
        except ValueError as err:
            logger.warning('Failed to set stacksize to %s: %s', stacksize, err)

        # Initialize the submodels
        self.init_models()

        self.set_expt_pathnames()
        self.set_counters()

        for model in self.models:
            model.set_input_paths()

        self.set_output_paths()

        if parent_info is None:
            parent_info = {}

        # Add parent_branch_time and parent_hash to parent_info
        if not self.config.get('record_parent_branch_commit', True):
            print("'record_parent_branch_commit' is set to False in config. Skip adding parent branch commit to metadata.")
            parent_info['parent_hash'] = None
        parent_info['parent_branch_time'] = self._get_parent_branch_time()
        
        # Set up and write metadata file
        self.metadata.write_metadata(set_template_values=set_template_values,
                                restart_path=self.prior_restart_path,
                                parent_info=parent_info)

        if reproduce is None:
            # check environment for reproduce flag under PBS
            reproduce = os.environ.get('PAYU_REPRODUCE', None)
            reproduce = str_to_bool(reproduce) if reproduce else None

        # Initialize manifest
        self.manifest = Manifest(self.config.get('manifest', {}),
                                 reproduce=reproduce)

        # Miscellaneous configurations
        userscript_val = self.config.get('userscripts', {})
        self.userscripts = userscript_val if isinstance(userscript_val, dict) else {}

        init_script = self.userscripts.get('init')
        if init_script:
            self.run_userscript(init_script, 'init')

        # runlog_off prioritise CLI flag > environment variable > config.yaml (in runlog.py)
        if not runlog_off:
            runlog_off = os.environ.get('PAYU_RUNLOG_OFF', 'False').lower() == 'true'

        self.runlog = Runlog(self, runlog_off)

        #  This is a bit hacky
        default_payu_bin = os.path.dirname(sys.argv[0])
        payu_bin = os.environ.get('PAYU_PATH', default_payu_bin)

        self.payu_path = os.path.join(payu_bin, 'payu')

        self.run_id = None

        self.user_modules_paths = None

        # Initialize scheduler instance
        self.scheduler_name = self.config.get('scheduler',
                                              DEFAULT_SCHEDULER_CONFIG)
        self.scheduler = scheduler_index[self.scheduler_name]()
        self.job_file = None

    def _get_parent_branch_time(self):
        """Get the parent experiment model time based on the prior restart path, if available."""
        if self.prior_restart_path is None:
            print("No prior restart path provided. Skip adding parent branch time to metadata.")
            return None

        if self.config.get('record_parent_branch_time', True) is False:
            print("'record_parent_branch_time' is set to False in config. Skip adding parent branch time to metadata.")
            return None

        # Get model start time based on the given restart path
        parent_branch_time = None
        try:
            datetimes = self.model.get_restart_datetime(self.prior_restart_path)
            parent_branch_time = datetimes.strftime('%Y-%m-%dT%H:%M:%S')

        except Exception as e:
            warnings.warn(f"Failed to get parent branch time from restart path {self.prior_restart_path}: {e}")
            
        return parent_branch_time


    def get_job_file(self, type='run'):
        """ Get the job file for the payu job."""
        return telemetry.get_job_file_path(
            archive_path=Path(self.archive_path),
            run_number=self.counter,
            timings=self.timings,
            scheduler=self.scheduler,
            type=type,
        )

    def set_job_file(self):
        """Set the job file for the payu job"""
        self.job_file = self.get_job_file(type='run')


    def init_timings(self):
        """Initialize an timings dictionary with the current time."""
        self.timings = {
            "payu_start_time": datetime.datetime.now(),
        }

    def init_models(self):

        self.model_name = self.config.get('model')

        if not self.model_name:
            raise errors.PayuConfigError(f"No model specified in {self.config_path} \
                                          (missing 'model' field)")

        model_fields = ['model', 'exe', 'input', 'ncpus', 'npernode', 'build',
                        'mpthreads', 'exe_prefix', 'model_config']

        # XXX: Temporarily adding this to model config...
        model_fields += ['mask']

        # TODO: Rename this to self.submodels: issue #509
        self.models = []

        submodels = self.config.get('submodels', [])

        submodel_config = dict((f, self.config[f]) for f in model_fields
                               if f in self.config)
        submodel_config['name'] = self.model_name

        submodels.append(submodel_config)

        for m_config in submodels:
            ModelType = model_index[m_config['model']]
            self.models.append(ModelType(self, m_config['name'], m_config))

        # Load the top-level model
        if self.model_name:
            ModelType = model_index[self.model_name]
            model_config = dict((f, self.config[f]) for f in model_fields
                                if f in self.config)
            self.model = ModelType(self, self.model_name, model_config)
            self.model.top_level_model = True
        else:
            self.model = None

    def set_counters(self, keep_run_number=False):

        current_counter = os.environ.get('PAYU_CURRENT_RUN')
        self.counter = int(current_counter) if current_counter is not None else None

        self.n_runs = int(os.environ.get('PAYU_N_RUNS', 1))

        # Initialize counter if unset
        if self.counter is None:
            # Check for restart index
            max_restart_index = self.max_output_index(output_type="restart")
            if max_restart_index is not None:
                if keep_run_number:
                    self.counter = int(max_restart_index)
                else:
                    self.counter = 1 + max_restart_index
            else:
                # Now look for output directories,
                # as repeat runs do not generate restart files.
                max_output_index = self.max_output_index()
                if max_output_index is not None:
                    if keep_run_number:
                        self.counter = int(max_output_index)
                    else:
                        self.counter = 1 + max_output_index
                else:
                    self.counter = 0

    def max_output_index(self, output_type="output"):
        """Given a output directory type (output or restart),
        return the maximum index of output directories found"""
        try:
            output_dirs = list_sorted_archive_dirs(archive_path=self.archive_path,
                                            dir_type=output_type)
        except FileNotFoundError:
            # Archive path does not exist yet
            return None

        if output_dirs and len(output_dirs):
            return int(output_dirs[-1].lstrip(output_type))

    def set_stacksize(self, stacksize):

        if stacksize == 'unlimited':
            stacksize = resource.RLIM_INFINITY
        elif type(stacksize) is not int:
            raise errors.PayuConfigError(
                f"Invalid stacksize '{stacksize}' in config.yaml: "
                "must be an integer (in bytes) or 'unlimited'."
            )

        resource.setrlimit(resource.RLIMIT_STACK,
                           (stacksize, resource.RLIM_INFINITY))

    def setup_modules(self):
        """Setup modules and get paths added to $PATH by user-modules"""
        envmod.setup()

        # Get user modules info from config
        user_modulepaths = self.config.get('modules', {}).get('use', [])
        user_modules = self.config.get('modules', {}).get('load', [])

        # Run module use + load commands for user-defined modules, and
        # get a set of paths and loaded modules added by loading the modules
        loaded_mods, paths = envmod.setup_user_modules(user_modules,
                                                       user_modulepaths)
        self.user_modules_paths = paths
        self.loaded_user_modules = [] if loaded_mods is None else loaded_mods

    def load_modules(self):
        # Scheduler
        sched_modname = self.config.get('scheduler', 'pbs')
        self.modules.add(sched_modname)

        # MPI library
        mpi_config = self.config.get('mpi', {})

        # Assign MPI module paths
        mpi_modpath = mpi_config.get('modulepath', None)
        if mpi_modpath:
            envmod.module('use', mpi_modpath)

        mpi_modname = mpi_config.get('module', 'openmpi')
        self.modules.add(mpi_modname)

        # Unload non-essential modules
        loaded_mods = os.environ.get('LOADEDMODULES', '').split(':')

        for mod in loaded_mods:
            if len(mod) > 0:
                print('mod '+mod)
                mod_base = mod.split('/')[0]
                if (mod_base not in core_modules and
                        mod not in self.loaded_user_modules):
                    envmod.module('unload', mod)

        # Now load model-dependent modules
        for mod in self.modules:
            envmod.module('load', mod)

        c_ipm = self.config.get('ipm', False)
        if c_ipm:
            if isinstance(c_ipm, str):
                ipm_mod = os.path.join('ipm', c_ipm)
            else:
                ipm_mod = 'ipm/2.0.2'

            envmod.module('load', ipm_mod)
            os.environ['IPM_LOGDIR'] = self.work_path

        if self.config.get('mpiP', False):
            envmod.module('load', 'mpiP')

        if self.config.get('hpctoolkit', False):
            envmod.module('load', 'hpctoolkit')

        if self.debug:
            envmod.module('load', 'totalview')

    def set_expt_pathnames(self):

        # Local "control" path default used to be applied here,
        # but now done in read_config
        self.control_path = self.config.get('control_path')

        # Experiment name
        self.name = self.metadata.experiment_name

        # Experiment subdirectories
        self.archive_path = os.path.join(self.lab.archive_path, self.name)
        self.work_path = os.path.join(self.lab.work_path, self.name)

        # Symbolic link paths to output
        self.work_sym_path = os.path.join(self.control_path, 'work')
        self.archive_sym_path = os.path.join(self.control_path, 'archive')

        for model in self.models:
            model.set_model_pathnames()
            model.set_local_pathnames()

        # Stream output filenames
        # TODO: per-model output streams : issue #815
        self.stdout_fname = self.lab.model_type + '.out'
        self.stderr_fname = self.lab.model_type + '.err'

        self.env_fname = 'env.yaml'

        self.output_fnames = (self.stderr_fname,
                              self.stdout_fname,
                              self.env_fname)

    def set_output_paths(self):

        # Local archive paths

        # Check to see if we've provided a hard coded path -- valid for collate
        dir_path = os.environ.get('PAYU_DIR_PATH')
        if dir_path is not None:
            self.output_path = os.path.normpath(dir_path)
        else:
            output_dir = 'output{0:03}'.format(self.counter)
            self.output_path = os.path.join(self.archive_path, output_dir)

        prior_output_dir = 'output{0:03}'.format(self.counter - 1)
        prior_output_path = os.path.join(self.archive_path, prior_output_dir)
        if os.path.exists(prior_output_path):
            self.prior_output_path = prior_output_path
        else:
            self.prior_output_path = None

        # Local restart paths
        restart_dir = 'restart{0:03}'.format(self.counter)
        self.restart_path = os.path.join(self.archive_path, restart_dir)

        # Prior restart path
        # Check if there are any restart directories in archive
        no_restarts = self.max_output_index(output_type="restart") is None

        # If repeat is True, check for pre-existing restarts 
        if self.repeat and not no_restarts:
            raise errors.PayuConfigError(
                    f"Pre-existing restarts are found in the archive \'{self.archive_path}\'.\n"
                    "A repeat run is expected to start from the initial conditions.\n"
                    "Please remove all restart directories before a repeat run."
                )

        # Check if a user restart directory is avaiable
        user_restart_dir = self.config.get('restart')
        if (no_restarts or self.repeat) and user_restart_dir:
            if not os.path.isdir(user_restart_dir):
                raise errors.PayuConfigError(
                    f"No restart directory found at {user_restart_dir}. "
                    "Check 'restart:' field in config.yaml."
                )
            if self.counter > 0 and not self.repeat:
                warnings.warn(
                    "Starting run from restart directory (in config.yaml): "
                    f"{user_restart_dir}"
                )
            self.prior_restart_path = user_restart_dir
        else:
            prior_restart_dir = 'restart{0:03}'.format(self.counter - 1)
            prior_restart_path = os.path.join(self.archive_path,
                                              prior_restart_dir)
            if os.path.exists(prior_restart_path) and not self.repeat:
                self.prior_restart_path = prior_restart_path
            else:
                self.prior_restart_path = None
                if self.counter > 0 and not self.repeat:
                    warnings.warn(
                        "No prior restart directory found in archive "
                        "or specified in config.yaml"
                    )

        for model in self.models:
            model.set_model_output_paths()

    def check_payu_version(self):
        """Check current payu version is greater than minimum required
        payu version, if configured"""
        # TODO: Move this function to a setup file if setup is moved to
        # a separate file? : issue #508
        minimum_version_fieldname = "payu_minimum_version"
        if minimum_version_fieldname not in self.config:
            # Skip version check
            return

        minimum_version = str(self.config[minimum_version_fieldname])
        try:
            # Attempt to parse the version
            parsed_minimum_version = version.parse(minimum_version)
        except version.InvalidVersion:
            raise errors.PayuConfigError(
                "Invalid version in configuration file (config.yaml) for "
                f"'{minimum_version_fieldname}': {minimum_version}"
            )

        # Get the current version of the package
        current_version = payu.__version__

        # Compare versions
        if version.parse(current_version) < parsed_minimum_version:
            raise errors.PayuConfigError(
                f"Payu version {current_version} does not meet the configured "
                f"minimum version. A version >= {minimum_version} is "
                "required to run this configuration."
            )

    @timeit("payu_setup_duration_seconds")
    def setup(self):
        # Check version
        self.check_payu_version()

        # Error out if runlog is enabled and running from subdirectory of git root repository
        if self.runlog.enabled and get_git_repository(self.control_path, catch_error=True) is None:
            raise errors.PayuRuntimeError(
                "Runlog is enabled, but current directory is not a git repository.\n"
            )

        # Setup the payu run job file
        telemetry.setup_run_job_file(
            file_path=self.job_file,
            scheduler=self.scheduler,
            metadata=self.metadata,
            extra_info=self.setup_run_info(),
            timings=self.timings,
        )

        # Confirm that no output path already exists
        if os.path.exists(self.output_path):
            raise errors.PayuRuntimeError(f'output path already exists: {self.output_path}')

        # Confirm that no work path already exists
        if os.path.exists(self.work_path):
            if self.force:
                print('payu: work path already exists.\n'
                      '      Sweeping as --force option is True.')
                self.sweep()
            else:
                raise errors.PayuRuntimeError(
                    f'work path already exists: {self.work_path}.\n'
                    '`payu sweep` and then `payu run`')
            
        os.makedirs(self.work_path, exist_ok=True)

        os.makedirs(self.archive_path, exist_ok=True)
        make_symlink(self.archive_path, self.archive_sym_path)

        # Archive the payu config
        # TODO: This just copies the existing config.yaml file, but we should
        #       reconstruct a new file including default values : issue #344
        config_src = os.path.join(self.control_path, 'config.yaml')
        config_dst = os.path.join(self.work_path)
        shutil.copy(config_src, config_dst)

        # Stripe directory in Lustre
        # TODO: Make this more configurable : issue #816
        do_stripe = self.config.get('stripedio', False)
        if do_stripe:
            cmd = 'lfs setstripe -c 8 -s 8m {0}'.format(self.work_path)
            sp.check_call(shlex.split(cmd))

        make_symlink(self.work_path, self.work_sym_path)

        # Set up executable paths - first search through paths added by modules
        self.setup_modules()
        for model in self.models:
            model.setup_executable_paths()

        # Set up all file manifests
        self.manifest.setup()

        for model in self.models:
            model.setup()

        # Call the macro-model setup
        if len(self.models) > 1:
            self.model.setup()

        self.manifest.check_manifests()

        # Copy manifests to work directory so they archived on completion
        manifest_path = os.path.join(self.work_path, 'manifests')
        self.manifest.copy_manifests(manifest_path)

        setup_script = self.userscripts.get('setup')
        if setup_script:
            self.run_userscript(setup_script, 'setup')

        # Check restart pruning for valid configuration values and
        # warns user if more restarts than expected would be pruned
        if self.archiving():
            self.get_restarts_to_prune()

    @timeit("payu_run_duration_seconds")
    def run(self, *user_flags):
        self.load_modules()

        f_out = open(self.stdout_fname, 'w')
        f_err = open(self.stderr_fname, 'w')

        # Set MPI environment variables
        env = self.config.get('env')

        # Explicitly check for `None`, in case of an empty `env:` entry
        if env is None:
            env = {}

        for var in env:

            if env[var] is None:
                env_value = ''
            else:
                env_value = str(env[var])

            os.environ[var] = env_value

        mpi_config = self.config.get('mpi', {})
        mpi_runcmd = mpi_config.get('runcmd', 'mpirun')

        if self.config.get('scalasca', False):
            mpi_runcmd = ' '.join(['scalasca -analyze', mpi_runcmd])

        # MPI runtime flags
        mpi_flags = mpi_config.get('flags', [])
        if not mpi_flags:
            # DEPRECATED: confusing and a duplication of flags config
            if 'mpirun' in self.config:
                mpi_flags = self.config.get('mpirun')
                print('payu: warning: mpirun config option is deprecated.'
                      '  Use mpi: flags option instead')
            else:
                mpi_flags = []

        if not isinstance(mpi_flags, list):
            mpi_flags = [mpi_flags]

        if self.config.get('scalasca', False):
            mpi_flags = ['\"{0}\"'.format(f) for f in mpi_flags]

        # XXX: I think this may be broken
        if user_flags:
            mpi_flags.extend(list(user_flags))

        if self.debug:
            mpi_flags.append('--debug')

        mpi_progs = []
        for model in self.models:

            # Skip models without executables (e.g. couplers)
            if not model.exec_path_local:
                continue

            mpi_config = self.config.get('mpi', {})
            mpi_module = mpi_config.get('module', None)

            # Update MPI library module (if not explicitly set)
            if mpi_module is None and model.required_libs is not None:
                envmod.lib_update(
                    model.required_libs,
                    'libmpi.so'
                )

            model_prog = []

            wdir_arg = '-wdir'
            if self.config.get('scheduler') == 'slurm':
                # Option to set the working directory differs in slurm
                wdir_arg = '--chdir'
            model_prog.append(f'{wdir_arg} {model.work_path}')

            # Append any model-specific MPI flags
            model_flags = model.config.get('mpiflags', [])
            if not isinstance(model_flags, list):
                model_prog.append(model_flags)
            else:
                model_prog.extend(model_flags)

            model_ncpus = model.config.get('ncpus')
            if model_ncpus:
                if self.config.get('scheduler') == 'slurm':
                    model_prog.append('-n {0}'.format(model_ncpus))
                else:
                    # Default to preferred mpirun syntax
                    model_prog.append('-np {0}'.format(model_ncpus))

            model_npernode = model.config.get('npernode')
            if model_npernode:
                npernode_flag = ('-map-by ppr:{0}:node'
                                  ''.format(model_npernode))

                if self.config.get('scalasca', False):
                    npernode_flag = '\"{0}\"'.format(npernode_flag)
                model_prog.append(npernode_flag)

            if self.config.get('hpctoolkit', False):
                os.environ['HPCRUN_EVENT_LIST'] = 'WALLCLOCK@5000'
                model_prog.append('hpcrun')

            model_prog.append(model.exec_prefix)

            # Use the full path to symlinked exec_name in work as some
            # older MPI libraries complained executable was not in PATH
            model_prog.append(os.path.join(os.path.abspath(model.work_path), model.exec_name))

            if model.exec_postfix:
                model_prog.append(model.exec_postfix)

            mpi_progs.append(' '.join(model_prog))

        # List all loaded environment modules
        envmod.module("list")

        cmd = '{runcmd} {flags} {exes}'.format(
            runcmd=mpi_runcmd,
            flags=' '.join(mpi_flags),
            exes=' : '.join(mpi_progs)
        )

        # Expand shell variables inside flags
        if self.expand_shell_vars:
            cmd = os.path.expandvars(cmd)

        # TODO: Consider making this default : issue #817
        if self.config.get('coredump', False):
            enable_core_dump()


        self.runlog.create_manifest()
        if self.runlog.enabled:
            self.runlog.commit()
            # Record the run id into env.yaml as a variable
            os.environ['PAYU_RUN_ID'] = str(self.run_id)

        # Dump out environment
        yaml = YAML()
        yaml.default_flow_style = False
        with open(self.env_fname, 'w') as file:
            yaml.dump(dict(os.environ), file)

        # Update run info file
        telemetry.update_run_job_file(
            file_path=self.job_file,
            stage='model-run',
            manifests=self.manifest,
            extra_info=self.run_info(),
            timings=self.timings,
        )
        # NOTE: This may not be necessary, since env seems to be getting
        # correctly updated.  Need to look into this.
        print(cmd)
        runcmd_start_time = time.perf_counter()
        if env:
            proc = sp.Popen(shlex.split(cmd), stdout=f_out, stderr=f_err,
                            env=os.environ.copy())
            proc.wait()
            rc = proc.returncode
        else:
            rc = sp.call(shlex.split(cmd), stdout=f_out, stderr=f_err)
        f_out.close()
        f_err.close()

        self.run_job_status = rc
        runcmd_elapsed_time = time.perf_counter() - runcmd_start_time
        self.timings["payu_model_run_duration_seconds"] = runcmd_elapsed_time

        # Update telemetry file
        telemetry.update_run_job_file(
            file_path=self.job_file,
            extra_info=self.model_run_info(),
            timings=self.timings,
        )

        # Remove any empty output files (e.g. logs)
        for fname in os.listdir(self.work_path):
            fpath = os.path.join(self.work_path, fname)
            if os.path.getsize(fpath) == 0:
                os.remove(fpath)

        # NOTE: This does not appear to catch hanging jobs killed by PBS
        if rc != 0:
            # Backup logs for failed runs
            error_log_dir = os.path.join(self.archive_path, 'error_logs')
            os.makedirs(error_log_dir, exist_ok=True)

            # NOTE: This is only implemented for PBS scheduler
            job_id = self.scheduler.get_job_id(short=False)

            if job_id == '' or job_id is None:
                job_id = str(self.run_id)[:6]

            for fname in self.output_fnames:

                src = os.path.join(self.control_path, fname)

                stem, suffix = os.path.splitext(fname)
                dest = os.path.join(error_log_dir,
                                    ".".join((stem, job_id)) + suffix)

                print(src, dest)

                shutil.copyfile(src, dest)

            # Create the symlink to the logs if it does not exist
            make_symlink(self.archive_path, self.archive_sym_path)

            error_script = self.userscripts.get('error')
            if error_script:
                self.run_userscript(error_script, 'error')

            # Terminate payu
            raise errors.PayuRuntimeError(f'Model exited with error code {rc}')

        # Decrement run counter on successful run
        stop_file_path = os.path.join(self.control_path, 'stop_run')
        if os.path.isfile(stop_file_path):
            if os.stat(stop_file_path).st_size != 0:
                raise errors.PayuRuntimeError(
                    f"Stop file {stop_file_path} is not empty. ")

            os.remove(stop_file_path)
            print('payu: Stop file detected; terminating resubmission.')
            self.n_runs = 0
        else:
            self.n_runs -= 1

        # Move logs to archive (or delete if empty)
        for f in self.output_fnames:
            f_path = os.path.join(self.control_path, f)
            if os.path.getsize(f_path) == 0:
                os.remove(f_path)
            else:
                shutil.move(f_path, self.work_path)

        run_script = self.userscripts.get('run')
        if run_script:
            self.run_userscript(run_script, 'run')

    def setup_run_info(self):
        """Return a dictionary with initial run state information"""
        return {
            'payu_current_run': self.counter,
            'payu_n_runs':  self.n_runs,
            'payu_version': payu.__version__,
            'payu_path': os.path.dirname(self.payu_path),
            'payu_config': self.config,
            'user_id':  pwd.getpwuid(os.getuid()).pw_name,
            'payu_control_path': str(self.control_path),
            'payu_archive_path': str(self.archive_path),
        }

    def run_info(self):
        """Return a dictionary with run state information (pre model run)"""
        return {
            'payu_run_id': self.run_id,
        }

    def model_run_info(self):
        """Return a dictionary with run state information after model run"""
        return {
            'payu_model_run_status': self.run_job_status,
        }

    def get_model_restart_datetimes(self):
        """Return dictionary of current and previous restart datetimes
        for the model. Catches any exceptions raised"""
        restart_path = self.restart_path
        prior_restart_path = self.prior_restart_path
        datetimes = {}
        try:
            restart_dt = self.model.get_restart_datetime(restart_path)
            datetimes = {'model_finish_time': restart_dt}
            if prior_restart_path is not None:
                prior_restart_dt = self.model.get_restart_datetime(
                    prior_restart_path
                )
                datetimes['model_start_time'] = prior_restart_dt
        except Exception:
            # Ignore if model does not support parsing restart datetimes
            # or if there was error during file parsing
            pass
        return datetimes

    def get_model_cur_expt_time(self):
        return self.model.get_cur_expt_time()

    def archiving(self):
        """
        Determine whether to run archive step based on config.yaml settings.
        Default to True when archive settings are absent.
        """
        archive_config = self.config.get('archive', {})
        return archive_config.get('enable', True)

    @timeit("payu_archive_duration_seconds")
    def archive(self, force_prune_restarts=False):
        if not self.archiving():
            print('payu: not archiving due to config.yaml setting.')
            return

        # Update telemetry run info stage
        telemetry.update_run_job_file(
            file_path=self.job_file,
            stage='archive',
            timings=self.timings
        )
        # Check there is a work directory, otherwise fail
        if not os.path.exists(self.work_sym_path):
            raise errors.PayuFileNotFoundError('No work directory to archive.')

        os.makedirs(self.archive_path, exist_ok=True)
        make_symlink(self.archive_path, self.archive_sym_path)

        # Remove work symlink
        if os.path.islink(self.work_sym_path):
            os.remove(self.work_sym_path)

        os.makedirs(self.restart_path, exist_ok=True)

        for model in self.models:
            model.archive()

        # Postprocess the model suite
        if len(self.models) > 1:
            self.model.archive()

        # Double-check that the run path does not exist
        if os.path.exists(self.output_path):
            raise errors.PayuRuntimeError('output path already exists')

        movetree(self.work_path, self.output_path)

        # Collect model-specific restart metadata after archiving.
        restart_metadata = {}
        for model in self.models:
            restart_metadata.update(model.get_restart_metadata())

        # Remove any outdated restart files
        try:
            restarts_to_prune = self.get_restarts_to_prune(
                force=force_prune_restarts)
        except Exception as e:
            warnings.warn(f"Skipping pruning restarts due to error: {e}")
            restarts_to_prune = []

        for restart in restarts_to_prune:
            restart_path = os.path.join(self.archive_path, restart)
            # Only delete real directories; ignore symbolic restart links
            if (os.path.isdir(restart_path) and
                    not os.path.islink(restart_path)):
                shutil.rmtree(restart_path)

        # Write provenance information to restart directory
        model_restart_datetimes=self.get_model_restart_datetimes()
        self.metadata.write_restart_provenance(
            Path(self.restart_path), 
            self.run_id, 
            self.counter,
            model_restart_datetimes.get("model_finish_time", None),
            extra_restart_metadata=restart_metadata,
        )

        # Ensure dynamic library support for subsequent python calls
        ld_libpaths = os.environ.get('LD_LIBRARY_PATH', None)
        py_libpath = sysconfig.get_config_var('LIBDIR')
        if ld_libpaths is None:
            os.environ['LD_LIBRARY_PATH'] = py_libpath
        elif py_libpath not in ld_libpaths.split(':'):
            os.environ['LD_LIBRARY_PATH'] = f'{py_libpath}:{ld_libpaths}'

        # Run archive user script before collation job is submitted
        archive_script = self.userscripts.get('archive')
        if archive_script:
            self.run_userscript(archive_script, 'archive')
    
        # Record model restart datetimes and output volume in telemetry
        telemetry.update_run_job_file(
            file_path=self.job_file,
            model_restart_datetimes=model_restart_datetimes,
            output_volume_gb=get_size(self.output_path),
            restart_volume_gb=get_size(self.restart_path),
        )

        if self.config.get('hpctoolkit', False):
            cmd = '{python} {payu} profile -i {expt}'.format(
                python=sys.executable,
                payu=self.payu_path,
                expt=self.counter
            )
            sp.check_call(shlex.split(cmd))
    
    @timeit("payu_collate_duration_seconds")
    def collate(self):
        """ Run model collation and record the time taken in seconds to run collation"""
        # Update collate stage to running
        telemetry.update_job_file(
            file_path=self.get_job_file(type='collate'),
            data={"stage": "running"}
        )

        # Setup modules - load user-defined modules
        self.setup_modules()

        full_mapping_collate_dict = {}
        for model in self.models:
            mapping_collate_dict = model.collate()
            if mapping_collate_dict is not None:
                full_mapping_collate_dict.update(mapping_collate_dict)

        # Counters does not increase for collate runs
        # This is used to determine the job file path
        self.set_counters(keep_run_number=True)

        # Write the full_mapping_collate_dict to job file in
        # archive/payu_jobs/{latest_run_number}/collate/{job_id}-gadi-pbs.json
        telemetry.update_job_file(
            file_path=self.get_job_file(type='collate'),
            data={"collate_mapping": full_mapping_collate_dict}
        )

    def profile(self):
        for model in self.models:
            model.profile()

    def make_datastore(self):
        """Build an intake-esm datastore for the experiment output.
        The datastore is built in the sync destination if syncing is
        enabled, otherwise it is built in the archive directory."""
        self.datastore_path = self.archive_path

        # If syncing is enabled, use the sync destination path to build the datastore
        if self.config.get('sync', {}).get('enable', False):
            sync_path = self.get_sync_destination()

            if sync_path is not None:
                self.datastore_path = sync_path
                print(f"Sync is enabled. Building datastore in sync destination: {self.datastore_path}")
                # Remove any existing datastore in the archive to avoid duplication/confusion
                remove_datastore(self.archive_path)
            else:
                warnings.warn(
                    "Sync is enabled but the sync destination is unconfigured or is a remote path. "
                    "Datastore will be built in the local archive directory."
                )
                
        self.model.make_intake_datastore()
    

    @timeit("payu_sync_duration_seconds")
    def sync(self):
        # Update sync stage to running
        telemetry.update_job_file(
            file_path=self.get_job_file(type='sync'),
            data={"stage": "running"}
        )

        # RUN any user scripts before syncing archive
        envmod.setup()
        pre_sync_script = self.userscripts.get('sync')
        if pre_sync_script:
            self.run_userscript(pre_sync_script, 'sync')

        # Run rsync commmands
        SyncToRemoteArchive(self).run()

    def get_sync_destination(self):
        """Return the local sync destination path.
        Returns None when syncing is unconfigured or set as a remote destination.
        """
        try:
            syncer = SyncToRemoteArchive(self)
            syncer.set_destination_path(verbose=False)
            dest_path = syncer.destination_path

            if os.path.isdir(dest_path):
                return str(dest_path)

            # Destination is rsync remote path
            return None
        
        except (ValueError, errors.PayuConfigError):
            return None

    def resubmit(self):
        next_run = self.counter + 1
        cmd = '{python} {payu} run -i {start} -n {n}'.format(
            python=sys.executable,
            payu=self.payu_path,
            start=next_run,
            n=self.n_runs
        )
        cmd = shlex.split(cmd)
        sp.call(cmd)

    def set_userscript_env_vars(self):
        """Save information of output directories and current run to
        environment variables, so they can be accessed via user-scripts"""
        update_env_vars = {
                'PAYU_CURRENT_OUTPUT_DIR': self.output_path,
                'PAYU_CURRENT_RESTART_DIR': self.restart_path,
                'PAYU_ARCHIVE_DIR': self.archive_path,
                'PAYU_CURRENT_RUN': str(self.counter)
            }
        os.environ.update(update_env_vars)
        return update_env_vars

    def run_userscript(self, script_cmd: str, type: str):
        """Run a user defined script or subcommand at various stages of the
        payu submissions. Save the time taken in seconds to run the
        userscripts"""
        start_time = time.perf_counter()
        try:
            self.set_userscript_env_vars()
            run_script_command(script_cmd,
                               control_path=Path(self.control_path))
        finally:
            # Always record the time taken
            elapsed_time = time.perf_counter() - start_time
            self.timings[f"{type}_userscript_duration_seconds"] = elapsed_time

    def sweep(self, hard_sweep=False):

        default_job_name = os.path.basename(os.getcwd())
        short_job_name = str(self.config.get('jobname', default_job_name))[:15]

        # find all PBS log files including payu runs, collate runs, postscript runs, and sync runs
        log_filenames = [short_job_name + '.o', short_job_name + '.e']
        for postfix in ['_c.o', '_c.e', '_p.o', '_p.e', '_s.o', '_s.e', '_i.o', '_i.e']:
            log_filenames.append(short_job_name[:13] + postfix)
            
        if self.postscript:
            log_filenames.extend(['payu_postscript.o', 'payu_postscript.e'])

        logs = [
            f for f in os.listdir(os.curdir) if os.path.isfile(f) and (
                f.startswith(tuple(log_filenames))
            )
        ]

        pbs_log_path = os.path.join(self.archive_path, 'pbs_logs')
        legacy_pbs_log_path = os.path.join(self.control_path, 'pbs_logs')

        if os.path.isdir(legacy_pbs_log_path):
            if os.path.isdir(pbs_log_path):
                raise errors.PayuRuntimeError(
                    f"Cannot move legacy PBS logs from {legacy_pbs_log_path}: "
                    f"{pbs_log_path} already exists. Merge or remove one of "
                    "these directories and rerun."
                )
            print('payu: Moving pbs_logs to {0}'.format(pbs_log_path))
            shutil.move(legacy_pbs_log_path, pbs_log_path)
        else:
            os.makedirs(pbs_log_path, exist_ok=True)

        for f in logs:
            print('Moving log {0}'.format(f))
            shutil.move(f, os.path.join(pbs_log_path, f))

        if hard_sweep:
            if os.path.isdir(self.archive_path):
                print('Removing archive path {0}'.format(self.archive_path))
                cmd = 'rm -rf {0}'.format(self.archive_path)
                cmd = shlex.split(cmd)
                rc = sp.call(cmd)
                if rc != 0:     # if the command did 'not' succeed...
                    raise errors.PayuRuntimeError(      # stop with a payu error
                        f"Failed to remove archive path {self.archive_path} "
                        f"(rm exited with code {rc}).")

            if os.path.islink(self.archive_sym_path):
                print('Removing symlink {0}'.format(self.archive_sym_path))
                os.remove(self.archive_sym_path)

            # Remove UUID from metadata file
            self.metadata.wipe_uuid()

        # Remove stdout/err and yaml dumps
        for f in self.output_fnames:
            if os.path.isfile(f):
                os.remove(f)

        if os.path.isdir(self.work_path):
            print('Removing work path {0}'.format(self.work_path))
            cmd = 'rm -rf {0}'.format(self.work_path)
            cmd = shlex.split(cmd)
            rc = sp.call(cmd)
            if rc != 0:
                raise errors.PayuRuntimeError(
                    f"Failed to remove work path {self.work_path} "
                    f"(rm exited with code {rc})."
                )

        if os.path.islink(self.work_sym_path):
            print('Removing symlink {0}'.format(self.work_sym_path))
            os.remove(self.work_sym_path)

    def get_restarts_to_prune(self,
                              ignore_intermediate_restarts=False,
                              force=False):
        """Returns a list of restart directories that can be pruned"""
        # Check if archive path exists
        if not os.path.exists(self.archive_path):
            return []

        # Sorted list of restart directories in archive
        restarts = list_sorted_archive_dirs(archive_path=self.archive_path,
                                     dir_type='restart')
        restart_indices = {}
        for restart in restarts:
            restart_indices[restart] = int(restart.lstrip('restart'))

        # TODO: Previous logic was to prune all restarts if self.repeat
        # Should add a check if any restart exists before the run (issue 845)
        if self.repeat:
            return [os.path.join(self.archive_path, restart)
                    for restart in restarts]

        # Use restart_freq to decide what restarts to prune
        restarts_to_prune = []
        intermediate_restarts, previous_intermediate_restarts = [], []
        restart_freq = self.config.get('restart_freq', default_restart_freq)
        if isinstance(restart_freq, int):
            # Using integer frequency to prune restarts
            for restart, restart_index in restart_indices.items():
                if not restart_index % restart_freq == 0:
                    intermediate_restarts.append(restart)
                else:
                    # Add any intermediate restarts to restarts to prune
                    restarts_to_prune.extend(intermediate_restarts)
                    previous_intermediate_restarts = intermediate_restarts
                    intermediate_restarts = []
        else:
            # Using date-based frequency to prune restarts
            try:
                date_offset = parse_date_offset(restart_freq)
            except ValueError as e:
                raise errors.PayuConfigError(
                    f'Invalid configuration for restart_freq: {restart_freq}'
                ) from e

            next_dt = None
            for restart in restarts:
                # Use model-driver to parse restart directory for a datetime
                restart_path = os.path.join(self.archive_path, restart)
                try:
                    restart_dt = self.model.get_restart_datetime(restart_path)
                except NotImplementedError as e:
                    raise errors.PayuConfigError(
                        'Date-based restart pruning is not '
                        f'implemented for the {self.model.model_type} '
                        'model. To use integer based restart pruning, '
                        'set restart_freq to an integer value.'
                    ) from e
                except FileNotFoundError as e:
                    warnings.warn(
                        f'Ignoring {restart} from date-based '
                        f'restart pruning. Error: {e}')
                    continue
                except Exception:
                    logger.error(
                        'Error parsing restart directory %s for a datetime to prune restarts.',
                        restart)
                    raise

                if (next_dt is not None and restart_dt < next_dt):
                    intermediate_restarts.append(restart)
                else:
                    # Keep the earliest datetime and use last kept datetime
                    # as point of reference when adding the next time interval
                    next_dt = date_offset.add_to_datetime(restart_dt)

                    # Add intermediate restarts to restarts to prune
                    restarts_to_prune.extend(intermediate_restarts)
                    previous_intermediate_restarts = intermediate_restarts
                    intermediate_restarts = []

        if ignore_intermediate_restarts:
            # Return all restarts that'll eventually be pruned
            restarts_to_prune.extend(intermediate_restarts)
            return restarts_to_prune

        if not force:
            # check environment for --force-prune-restarts flag
            force = os.environ.get('PAYU_FORCE_PRUNE_RESTARTS', False)

        # Flag to check whether more restarts than expected will be deleted
        is_unexpected = restarts_to_prune != previous_intermediate_restarts

        # Restart_history override
        restart_history = self.config.get('restart_history', None)
        if restart_history is not None:
            if not isinstance(restart_history, int):
                raise errors.PayuConfigError("restart_history is not an "
                                 f"integer value: {restart_history}")

            if len(restarts) > 0:
                max_index = restart_indices[restarts[-1]]
                index_bound = max_index - restart_history

                # Keep restart_history latest restarts, in addition to the
                # permanently saved restarts defined by restart_freq
                restarts_to_prune.extend(intermediate_restarts)
                restarts_to_prune = [res for res in restarts_to_prune
                                     if restart_indices[res] <= index_bound]

                # Expect at most 1 restart to be pruned with restart_history
                is_unexpected = len(restarts_to_prune) > 1

        # Log out warning if more restarts than expected will be deleted
        if not force and is_unexpected:
            config_info = (f'restart pruning frequency of {restart_freq}')
            if restart_history:
                config_info += f' and restart history of {restart_history}'

            print(f'payu: warning: Current {config_info} would result in '
                  'following restarts being pruned: '
                  f'{" ".join(restarts_to_prune)}\n'
                  'If this is expected, use --force-prune-restarts flag at '
                  'next run or archive (if running archive manually), e.g.:\n'
                  '     payu run --force-prune-restarts, or\n'
                  '     payu archive --force-prune-restarts\n'
                  'Otherwise, no restarts will be pruned')

            # Return empty list to prevent restarts being pruned
            restarts_to_prune = []

        return restarts_to_prune


def enable_core_dump():
    # Newer Intel compilers support 'FOR_DUMP_CORE_FILE' while most support
    # 'decfort_dump_flag'.  Setting both for now, but there may be a more
    # platform-independent way to support this.

    # Enable Fortran core dump
    os.environ['FOR_DUMP_CORE_FILE'] = 'TRUE'
    os.environ['decfort_dump_flag'] = 'TRUE'

    # Allow unlimited core dump file sizes
    resource.setrlimit(resource.RLIMIT_CORE,
                       (resource.RLIM_INFINITY, resource.RLIM_INFINITY))

def remove_datastore(directory):
        """Remove any existing datastore files (json, csv and hash) from
        `directory`, if present."""
        directory = Path(directory)
        # Also matches the "<name>_invalid_assets_<timestamp>.csv" file
        # use_datastore() writes if some assets fail to parse.
        patterns = [f"{DATASTORE_NAME}*", f".{DATASTORE_NAME}*"]
        for pattern in patterns:
            for path in directory.glob(pattern):
                path.unlink()
