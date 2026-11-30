"""Functions to support Slurm scheduling.

:copyright: Copyright 2011 Marshall Ward, see AUTHORS for details.
:license: Apache License, Version 2.0, see LICENSE for details.
"""

# Standard library
import os
import sys

from payu.fsops import check_exe_path
from payu.schedulers.scheduler import Scheduler


class Slurm(Scheduler):
    name = "slurm"

    def submit(self, slurm_script, slurm_config, slurm_vars=None, python_exe=None, dry_run=False):
        """Prepare a correct SLURM command string"""

        if python_exe is None:
            python_exe = sys.executable

        if slurm_vars is None:
            slurm_vars = {}

        payu_path = slurm_vars.get('PAYU_PATH', os.path.dirname(sys.argv[0]))
        slurm_script = check_exe_path(payu_path, slurm_script)

        slurm_flags = []
        slurm_flags.append('--time={}'.format(slurm_config.get('walltime')))
        slurm_flags.append('--ntasks={}'.format(slurm_config.get('ncpus')))

        # Flags which need to be addressed
        slurm_flags.append('--qos=debug')
        slurm_flags.append('--cluster=c4')

        # Read configured module from config file
        modules = slurm_config.get('modules', {})
        module_cmds = ['module purge']
        for path in modules.get('use', []):
            module_cmds.append(f'module use {path}')
        for mod in modules.get('load', []):
            module_cmds.append(f'module load {mod}')

        # Load modules in slurm script
        run_cmd = '{python} {script}'.format(python=python_exe, script=slurm_script)
        if module_cmds:
            run_cmd = "bash -l -c '{}'".format(' && '.join(module_cmds + [run_cmd]))

        # Construct job submission command
        cmd = 'sbatch {flags} --wrap="{run_cmd}"'.format(
            flags=' '.join(slurm_flags),
            run_cmd=run_cmd
        )

        return cmd
