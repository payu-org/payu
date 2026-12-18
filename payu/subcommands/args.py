# coding: utf-8
from payu.fsops import str_to_bool

# Model type selection
model = {
    'flags': ('--model', '-m'),
    'parameters': {
        'action':   'store',
        'dest':     'model_type',
        'default':  None,
        'help':     'Model type'
    }
}


# Configuration file
config = {
    'flags': ('--config', '-c'),
    'parameters': {
        'action':   'store',
        'dest':     'config_path',
        'default':  None,
        'help':     'Configuration file path',
    }
}


# Initial run counter
initial = {
    'flags': ('--initial', '-i'),
    'parameters': {
        'action':   'store',
        'dest':     'init_run',
        'default':  None,
        'help':     'Starting run counter',
    }
}


# Number of runs.
nruns = {
    'flags': ('--nruns', '-n'),
    'parameters': {
        'action':   'store',
        'dest':     'n_runs',
        'default':  None,
        'help':     'Number of successive experiments to run',
    }
}


# Laboratory path
laboratory = {
    'flags': ('--laboratory', '--lab', '-l'),
    'parameters': {
        'action':   'store',
        'dest':     'lab_path',
        'default':  None,
        'help':     'The laboratory, this will over-ride the \
                     value given in config.yaml',
    }
}

# payu directory paths
show_expt_paths = {
    'flags': ('--paths',),
    'parameters': {
        'action':   'store_true',
        'dest':     'show_expt_paths',
        'help':     'Show current experiment uuid and name, along with control, lab, work, archive, and sync paths.'
    }
}


# Show failed jobs
show_failed_jobs = {
    'flags': ('--failed',),
    'parameters': {
        'action':   'store_true',
        'dest':     'show_failed_jobs',
        'help':     'Display failed jobs as a table in the payu status output'
    }
}

# Start the wizard of submitting commands to rerun failed jobs
rerun = {
    'flags': ('--rerun-failed',),
    'parameters': {
        'action':   'store_true',
        'dest':     'rerun',
        'help':     'Start a wizard to submit commands to rerun failed jobs'
    }
}

assume_yes = {
    'flags': ('--yes',),
    'parameters': {
        'action':   'store_true',
        'dest':     'assume_yes',
        'help':     'Automatically submit all commands to rerun failed jobs without prompting for confirmation'
    }
}



# Show specific types of failed jobs
job_types = {
    'flags': ('--type',),
    'parameters': {
        'action':   'extend',
        'dest':     'job_types',
        'nargs':    '+',
        'choices':  ['run', 'collate', 'postscript', 'sync', 'catalog'],
        'help':     'Show failed jobs of the selected types, e.g., `payu status --type run sync`',
    }
}

hard_sweep = {
    'flags': ('--hard',),
    'parameters': {
        'action':   'store_true',
        'dest':     'hard_sweep',
        'help':     'Delete archived output',
    }
}

# Explicitly set output_path
dir_path = {
    'flags': ('--directory', '--dir', '-d'),
    'parameters': {
        'action':   'store',
        'dest':     'dir_path',
        'default':  None,
        'help':     'The output directory, this will over-ride the \
                     directory determined from current run number',
    }
}

# Specify a reproducible run
reproduce = {
    'flags': ['--reproduce', '--repro', '-r'],
    'parameters': {
        'action':   'store',
        'dest':     'reproduce',
        'nargs':     '?',    # Accepts `-r`, `-r True`, or `-r False`
        'const':    True,    # When only `-r` is provided, set reproduce to True (boolean)
        'default':  None,    # When `-r` is not provided, set reproduce to None
        'type': str_to_bool,
        'help': 'Set up for a reproducible run, overriding any manifest reproduce section in config.yaml.',
    }
}

# Force run to proceed despite existing directories
force = {
    'flags': ('--force', '-f'),
    'parameters': {
        'action':   'store_true',
        'dest':     'force',
        'default':  False,
        'help':     'Force run to proceed, overwriting existing directories',
    }
}

# Force restarts to be pruned despite changes to configuration
force_prune_restarts = {
    'flags': ('--force-prune-restarts', '-F'),
    'parameters': {
        'action':   'store_true',
        'dest':     'force_prune_restarts',
        'default':  False,
        'help':     'Force outdated restart directories to be pruned during \
                    archive, ignoring changes made to configuration.',
    }
}

# Flag for syncing all restarts
sync_restarts = {
    'flags': {'--sync-restarts'},
    'parameters': {
        'action':   'store_true',
        'dest':     'sync_restarts',
        'default':  False,
        'help':     'Sync all restarts in archive to remote directory.',
    }
}

# Flag for ignoring the latest outputs during syncing
sync_ignore_last = {
    'flags': {'--sync-ignore-last'},
    'parameters': {
        'action':   'store_true',
        'dest':     'sync_ignore_last',
        'default':  False,
        'help':     'Ignore the latest outputs and restarts in archive during \
                     syncing.',
    }
}

# Clone Repository
repository = {
    'flags': [],
    'parameters': {
        'dest': 'repository',
        'help': 'The repository to clone from. This can be either a local \
                 path or git url',
        'default': None
    }
}

# Clone to directory
local_directory = {
    'flags': [],
    'parameters': {
        'dest': 'local_directory',
        'help': 'The directory to clone into',
        'default': None
    }
}

# Clone uuid flag
keep_uuid = {
    'flags': ('-k', '--keep-uuid'),
    'parameters': {
        'action':   'store_true',
        'default':  False,
        'dest': 'keep_uuid',
        'help': 'If an experiment uuid exists, leave it unchanged'
    }
}

# Confirm use a new uuid flag
is_new_experiment = {
    'flags': ('--new-uuid',),
    'parameters': {
        'action':   'store_true',
        'default':  False,
        'dest': 'is_new_experiment',
        'help': 'Generate a new uuid and archive directory for this experiment.'
    }
}

# Clone branch
clone_branch = {
    'flags': ('--branch', '-B'),
    'parameters': {
        'action':   'store',
        'dest':     'branch',
        'default':  None,
        'help': 'Clone and checkout this branch'
    }
}

# Clone branch
clone_start_point = {
    'flags': ('--start-point', '-s'),
    'parameters': {
        'action':   'store',
        'dest': 'start_point',
        'default':  None,
        'help': 'New branch will start from this commit or tag'
    }
}

# Clone create branch
new_branch_name = {
    'flags': ('--new-branch', '-b'),
    'parameters': {
        'action':   'store',
        'dest':  'new_branch_name',
        'default': None,
        'help': 'The name of the git branch to create and checkout'
    }
}

# Parent experiment UUID
parent_experiment = {
    'flags': ('--parent-experiment', '-p'),
    'parameters': {
        'action':   'store',
        'dest':  'parent_experiment',
        'default': None,
        'help': 'The parent experiment UUID to add to generated metadata'
    }
}

# Branch name
branch_name = {
    'flags': [],
    'parameters': {
        'dest': 'branch_name',
        'help': 'The name of the git branch to create/checkout'
    }
}

# Branch start point
start_point = {
    'flags': [],
    'parameters': {
        'nargs': '?',
        'dest': 'start_point',
        'help': 'The new branch head will point to this commit'
    }
}


# Branch starting restart
restart_path = {
    'flags': ('--restart', '-r'),
    'parameters': {
        'dest': 'restart_path',
        'action': 'store',
        'help': 'The restart path from which to start the model run'
    }
}

# Shortpath for laboratory
short_path = {
    'flags': ('--shortpath',),
    'parameters': {
        'dest': 'short_path',
        'action': 'store',
        'help': 'The shortpath for the laboratory, e.g., /scratch/$PROJECT'
    }
}

# Checkout new branch flag
new_branch = {
    'flags': ['-b'],
    'parameters': {
        'dest': 'new_branch',
        'action': 'store_true',
        'default':  False,
        'help': 'Create new branch'
    }
}

# List branches verbose flag
verbose = {
    'flags': ['--verbose', '-v'],
    'parameters': {
        'dest': 'verbose',
        'action': 'store_true',
        'default':  False,
        'help': 'Display all contents of metadata file'
    }
}

# List remote branches flag
remote = {
    'flags': ['--remote', '-r'],
    'parameters': {
        'dest': 'remote',
        'action': 'store_true',
        'default':  False,
        'help': 'Display metadata of branches in remote directory'
    }
}


# Disable metadata + UUID generation
metadata_off = {
    'flags': ['--metadata-off', '-M'],
    'parameters': {
        'dest': 'metadata_off',
        'action': 'store_true',
        'default': False,
        'help': 'Disable experiment metadata and UUID generation and commits'
    }
}

# Json output option
json_output = {
    'flags': ['--json'],
    'parameters': {
        'dest': 'json_output',
        'action': 'store_true',
        'default': False,
        'help': 'Output the results in JSON format'
    }
}

# Update jobs option
update_jobs = {
    'flags': ['--update'],
    'parameters': {
        'dest': 'update_jobs',
        'action': 'store_true',
        'default': False,
        'help': 'Update the job files with the latest data from the scheduler'
    }
}

# Display all runs option
all_runs = {
    'flags': ['--all'],
    'parameters': {
        'dest': 'all_runs',
        'action': 'store_true',
        'default': False,
        'help': 'Display information about all runs, not just the latest run'
    }
}

# Display specific run number
run_number = {
    'flags': ['-n'],
    'parameters': {
        'dest': 'run_number',
        'action': 'store',
        'help': 'Display information about a specific run number'
    }
}

# Display stacktrace option
stacktrace = {
    'flags': ['--stacktrace'],
    'parameters': {
        'dest': 'stacktrace',
        'action': 'store_true',
        'default': False,
        'help': 'Display full stack traces of errors and warnings'
    }
}

# Log level option
log_level = {
    # Note the flag name is log-level (dash) but the dest name is log_level (underscore).
    'flags': ['--log-level'], 
    'parameters': {
        'dest': 'log_level',
        'action': 'store',
        'default': None,
        'choices': ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'],
        'help': 'Set the logging level (choices: DEBUG, INFO, WARNING, ERROR, CRITICAL)'
    }
}

dry_run = {
    'flags': ['--dry-run'],
    'parameters': {
        'dest': 'dry_run',
        'action': 'store_true',
        'default': False,
        'help': 'Print out the submission command without executing it'
    }
}


runlog_off = {
    'flags': ['--runlog-off'],
    'parameters': {
        'dest': 'runlog_off',
        'action': 'store_true',
        'default': False,
        'help': 'Disable runlog tracking for this experiment'
    }
}

repeat = {
    'flags': ['--repeat'],
    'parameters': {
        'dest': 'repeat',
        'action': 'store_true',
        'default': False,
        'help': 'Remove any archived restart files and repeat the initial run upon resubmission'
    }
}

script_template = {
    'flags': ['--script-template', '-t'],
    'parameters': {
        'dest': 'script_template',
        'action': 'store',
        'default': None,
        'help': 'Specify a job script template to use for this run and subsequent postprocessing jobs.'
    }
}