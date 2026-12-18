from payu.schedulers.pbs import PBS
from payu.schedulers.slurm import Slurm

from payu.schedulers.scheduler import Scheduler

index = {
    'pbs': PBS,
    'slurm': Slurm,
}

job_id_var_names = {
    'pbs': 'PBS_JOBID',
    'slurm': 'SLURM_JOB_ID',
}

DEFAULT_SCHEDULER_CONFIG = 'pbs'
