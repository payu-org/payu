=====
Usage
=====

This document outlines the basic procedure to setup and run an experiment with
payu.


Overview
========

The general layout of a payu-supported experiment consists of two directories:

* The *laboratory*, which contains the executable, input files, actively
  running experiments, and archived model output, and the

* The *control directory*, where the experiment is configured and run.

This separation allows us to run multiple self-resubmitting experiments
simultaneously that can share common executables and input data. It also 
allows the flexibility to have the relatively small control directories
in a location that is continuously backed up.

Using a git repository for the experiment
-----------------------------------------

It is recommended to use the git_ version control system for the payu 
*control directory*. This allows the experiment to be easily copied via 
cloning. There is inbuilt support in payu for an experiment runlog which 
uses git to track changes to configuration files between experiment runs. There are payu commands 
for creating and moving between git branches so multiple related experiments 
can be run from the same control directory.

Setting up the laboratory
=========================

Before running an experiment, you must first set up the *laboratory* for the
associated numerical model if it does not already exist.

First, check the list of supported models::

   payu list

This shows the keyword for each supported model.

Automatic setup
---------------

To initialise the model laboratory, type::

   payu init -m model

where ``model`` is the model name from ``payu list``. This will create the
laboratory directory tree.

Automatic compilation of models is no longer supported.

Manual setup
------------

If the automated approach does not work you will have to set up the laboratory 
manually.

1. Create a directory for the laboratory to reside. The default directory path
   is shown below:

   .. code:: sh

      mkdir -p /scratch/${PROJECT}/${USER}/${MODEL}

   where ``${MODEL}`` is from the list of supported models. For example, if
   your username is ``abc123`` and your default project is ``v45``, then the
   default laboratory directory for the MOM ocean model would be
   ``/scratch/v45/abc123/mom``.

2. Create subdirectories for the model binaries and input fields::

      cd /scratch/${PROJECT}/${USER}/${MODEL}
      mkdir bin input

Populate laboratory directories
-------------------------------

1. Compile a model and copy its executable into the ``bin`` directory in the laboratory::

      cp /path/to/exec bin/exec

   You will want to give the executable a unique name.

2. Create or gather any input data files into an subdirectory in the input directory in the 
   laboratory::

      mkdir input/my_data
      cp /path/to/data input/my_data/

   You will want a unique name for each input directory.


Clone experiment
----------------

Cloning is the best way to copy an experiment as it guarantees that only the 
required files are copied to a new control directory, and maintains a link 
to the original experiment through the shared git history. To clone the 
repository, you can use ``payu clone``. This is a wrapper around ``git clone`` 
which additionally creates or updates the metadata file which gets copied to 
the experiment archive directory (see :ref:`usage-metadata`).
For example::
    
      mkdir -p ${HOME}/${MODEL}
      cd ${HOME}/${MODEL}
      payu clone ${REPOSITORY} my_expt
      cd my_expt

Where ``${REPOSITORY}`` is the Git URL or path of the repository to clone from, 
for example, https://github.com/payu-org/mom-example.git. Branch names  
in the repository URL (e.g., https://github.com/payu-org/mom-example/tree/master) are 
supported, but only in interactive payu clone (see below). For non-interactive payu clone, 
the repository URL must use the base ``<org>/<repo>`` format.

To clone and checkout an existing git branch, use the ``-B/--branch`` flag and
specify the branch name::

      payu clone --branch ${EXISTING_BRANCH} ${REPOSITORY} my_expt

To create and checkout a new git branch use ``-b/--new-branch`` and specify a
new branch name::

      payu clone --new-branch ${NEW_BRANCH} ${REPOSITORY} my_expt

To create a new git branch starting from a tag or commit, use ``-s/--start-point``
flag::

      payu clone -b ${NEW_BRANCH} -s {COMMIT_HASH|TAG} ${REPOSITORY} my_expt

To see more configuration options for ``payu clone``, 
run:: 

      payu clone --help

As an alternative to creating and checking out branches with ``payu clone``, 
``payu checkout`` can be used instead (see :ref:`usage-metadata`). 

Payu clone interactive mode
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
An interactive mode is available to guide you through the cloning process. 
To start this, simply run::

      payu clone

Interactive mode will prompt for all required inputs. 
The workflow of the interactive mode is as follows:

.. image:: ../diagrams/payu_clone_flowchart.svg
   :align: center
   :alt: Flowchart of the payu clone interactive workflow
   :width: 300px

.. _Create-experiment:
Create experiment
-----------------

If a suitable experiment does not already exist it will have to be
created manually:

1. Return to the home directory and create a *control directory*::

      mkdir -p ${HOME}/${MODEL}/my_expt
      cd ${HOME}/${MODEL}/my_expt

   Although the example control directory here is in the user's home directory,
   they can be placed anywhere and there is no predefined location.

2. Populate the control directory. 

   Copy any input text files in the control directory::

      cp /path/to/configs ${HOME}/${MODEL}/my_expt

   Configure the experiment in a ``config.yaml`` file, such as the one shown
   below for MOM::

      # Scheduler settings
      queue: normal
      ncpus: 1
      walltime: 10:00
      jobname: bowl1

      # Model settings
      model: mom
      shortpath: /scratch/v45
      exe: fms_MOM_solo.x
      input: bowl1

      # Postprocessing
      collate:
          walltime: 10:00
          mem: 1GB

   See the :ref:`config` section for more details.


.. _git: https://git-scm.com
   

.. _running-experiment:
Running your experiment
=======================

Once the laboratory has been created and the experiment has been configured, as 
an optional step you can check that the paths have been correctly specified by 
running::

    payu  setup

This creates the temporary ``work`` directory and is done automatically when
the model is run. If there any errors in the configuration, such as incorrect 
or missing paths, these can be fixed. ``payu`` will not run the model if there 
is an existing ``work`` directory, so this must be removed (see :ref:`Cleaning up`).

The ``setup`` command will also generate manifest files in the ``manifest``
directory. The manifest files track the executable, input and restart files used
in each run. When running at NCI the manifest file must be present as it is
scanned for storage points in order to correctly specify the argument to the
```-l storage=``` option when submitting a PBS job.

It is possible to create an experiment configuration such that the input
and executable manifests are correct if the experiment is run on the same
system. In such a case the ``manifest`` options need to be set correctly
to always reuse those manifests and it should be possible to run the 
experiment immediately.

Once you are satisfied the configuration is correct, and there is no existing
```work``` directory, run the experiment by typing the following::

   payu run

This will run the model once and store the output in the ```archive``` directory.

Optionally if there is an existing ``work`` directory the ``-f/--force`` flag 
will automatically ``sweep`` any existing ``work`` directory::

   payu run -f

To continue the simulation from its last point, type ``payu run`` again.

In order to schedule ``N`` successive runs, use the ``-n`` flag::

   payu run -n N

If there are no archived runs, then the model will initialise itself. If the
model has been run ``K`` times, then it will continue from this point and run
``N`` more jobs.

If you need to run (or re-run) the ``K``\ th job, rather than the most recent
run, use the ``-i`` flag::

   payu run -i K

Note that job numbering is 0-based, so that the first run is 0, the second run
is 1, and so on.

Running jobs are stored in laboratory's ``work`` subdirectory, and completed
runs are stored in the ``archive`` subdirectory.

If you have instructed ``payu`` to run for a number of resubmits but for some
reason need to stop a run after the current run has completed create a file
called ``stop_run`` in the control directory. 

You may require a run to reproduce an existing run using the ``-r/--reproduce`` flag, 
which overrides the reproduce setting in the configuration file::

   payu run -r

When enabled, all manifests are read in and hashes are checked for consistency
and only if all executables, inputs and restart files are unchanged will the run
proceed. As the restart files are read directly from the manifests which are written
before the previous run completed, by definition a restart run will not look for 
or use any restart files that are more recent.

The reproduce option can be useful to be able to re-run a simulation for the 
purposes of checking reproducibility when compute infrastructure changes, or when
spinning off a perturbation run to ensure consistency with a control run before
applying modifications.

To override the reproduce setting in configuration and skip the reproducibility check 
for a particular run, please use ``payu run -r False``. This allows the run to 
proceed even if manifests have changed.

To run from an existing model run, also called a warm start, set the
``restart`` option to point to the folder containing the restart files
from a previous matching experiment.

If restart pruning configuration has changed, there may be warnings if 
many restarts will be pruned as a result. If this is desired, at the next 
run use ``-F/--force-prune-restarts`` flag::

   payu run --force-prune-restarts


.. _job-script-templates:
Job script templates
--------------------

Payu submits each run, collate, sync, and catalog job to the scheduler by rendering a job script template.
The default template purges any currently loaded modules, loads the modules specified in the configuration file, 
and runs the appropriate payu command. The default template is::

   #!/bin/bash

   {{ modules_head }}

   {{ python_exe }} {{ payu_exe }}

For example, a rendered job script for a run job would be similar to::

   #!/bin/bash

   module purge
   module use /path/to/modules
   module load pbs
   module load A_module_name/1.0
   module load B_module_name/2.0

   /path/to/payu/bin/python3 /path/to/payu/bin/payu-run

You can run `payu run --dry-run` to generate the job script without submitting it to the scheduler.
Rendered job scripts are saved in ``hpcpy/job_scripts`` inside the experiment's archive directory, 
or in ``$HOME/.hpcpy/job_scripts`` if there is no archive directory. 

The default job script template can be overridden with the ``--script-template/-t`` option::

   payu run -t /path/to/my_template.sh 

Alternatively, you can specify a custom template in configuration file using the 
``script_template`` option (see :ref:`config-script-template`).
Your custom template should retain the ``{{ modules_head }}``, ``{{ python_exe }}``
and ``{{ payu_exe }}`` placeholders. 

The custom template is used for run jobs and their subsequent collate/sync/catalog jobs. 
Postscripts are submitted directly without generating a job script.

Payu recommends keeping custom job script templates in the experiment's control directory 
and committing them to Git. 
This ensures that the templates are tracked, reproducible, and shareable.


Running payu on an interactive session
------------------------------

To run payu on an interactive node, you may execute the following commands::

   module use /path/to/modules
   module load A_module_name/x.y.z
   payu-run

The first two commands load the modules required for the model run, as specified in the ``config.yaml`` file.
The third command launches the payu-run script in the current session.
Please note that executable files are searched for only in the paths added by the loaded modules 
and the existing $PATH environment variable.

Monitoring payu jobs
====================

To monitor the status of running and finished payu run jobs, run::

   payu status

To refresh the payu status automatically, use ``watch``::

   watch -n ${refresh_interval_sec} payu status

e.g., ``watch -n 30 payu status`` refreshes every 30 seconds. Alternatively, you can use a simple loop::

   while true; do payu status; sleep ${refresh_interval_sec}; done

This keeps a history of payu status in the terminal and is helpful to track changes.
Please note that ``payu status`` reads information from job files rather than calling ``qstat`` each time it runs.
This allows it to be refreshed frequently with minimal impact on the scheduler.
By default, this displays information about the latest run number.
This includes:

* Scheduler job ID

* Filepaths to the scheduler standard output and error files (if available)

* Current or last stage of the run, which may be:

   * ``queued`` - Job submitted to the scheduler

   * ``setup`` - Job has started running, and payu is setting up for the
     model run

   * ``model-run`` - Model is running

   * ``archive`` - Model run has finished, and payu is archiving the output

* Total queue time for running or completed jobs. 
  To update the current queue time for a queuing job, use::

   payu status --update

  Please use ``--update`` with caution, as it calls ``qstat`` each time it runs and 
  may be considered attacks in quick succession. We recommend a minimal refresh interval of 60 seconds.


* Current model time for running experiments or finished model time for completed experiments (e.g., 1953-10-23T04:00:00). 
  This feature is implemented in models: 
   * ACCESS-OM2
   * ACCESS-OM3
   * ACCESS-ESM1.5
   * ACCESS-ESM1.6
   * MOM6

* Exit status of the payu run (if available). This is set at the end of a payu
  run so may not reflect the exit status of the scheduler job, e.g., if
  a subsequent payu run on the same job submission fails.

* The exit status of the model run MPI command (if available)

* Filepath to a JSON job file, which stores additional information about the
  payu run, such as the manifests, payu configuration, scheduler information
  queried during the run, and timings of steps in the payu run.

To display all runs, including failed runs, use ``--all`` flag, for example::

   payu status --all

To display the status of a specific run number, use the ``-n`` flag::

   payu status -n 10

To output JSON-formatted status information, use the ``--json`` flag::

   payu status --json

To display the experiment UUID (see :ref:`usage-metadata`), experiment name, 
and paths to the experiment directories, use the ``--paths`` flag::

   payu status --paths

This also supports JSON output for script usage, for example::

   payu status --paths --json

.. _usage-failed-jobs:

Failed jobs
-----------

To list failed jobs, please use the ``--failed`` flag::

   payu status --failed

This checks for all job types across all runs, unless a run number is given with ``-n``, and
displays a table of the failed jobs with the paths to their scheduler error
logs. For example::

   ========================================
   Run   | Job type     | Error log
   ----------------------------------------
   4     | postscript   | archive/pbs_logs/double_gyre.o11111
   ----------------------------------------
   37    | collate      | double_gyre_c.o22222
   ----------------------------------------
   38    | collate      | double_gyre_c.o33333
   ========================================

To filter failed jobs by job type, use the ``--type`` flag. 
Supported job types are ``run``, ``collate``, ``postscript``, ``sync``, and ``catalog``. 
You can specify one or more types. For example::

   payu status --failed --type run sync


Rerunning failed jobs
^^^^^^^^^^^^^^^^^^^^^

To start a wizard that guides you through resubmitting failed jobs, use the
``--rerun-failed`` flag::

   payu status --rerun-failed [--type <job_type>] [-n <run_number>]

The wizard shows the command used to rerun each failed job, for
example ``payu collate -i 2`` for the ``collate`` job of run 2, and asks you
to enter one of:

* ``y`` - submit the command from the control directory
* ``n`` - skip this job
* ``e`` - edit the command before submitting it

When the wizard finishes, it prints the number of submitted, skipped and failed commands.
The ``--type`` flag can be used to filter down the job types and the ``-n`` flag to restrict 
to a specific run number.
You may add the ``--yes`` flag to skip the wizard and submit all commands to 
rerun failed jobs::

   payu status --rerun-failed --yes

The ``--yes`` flag can be combined with a job type flag to automatically re-run 
all failed jobs of a particular type, such as collate::

   payu status --rerun-failed --yes --type collate

Cleaning up 
===========

If you experiment crashes or fails for any reason, then payu will usually abort
and keep any remaining files in the ``work`` and control directories.

To clean up a failed job and prepare it for resubmission, use the ``sweep``
command::

   payu sweep

This will delete the contents of ``work`` and move any model and scheduler logs
into a ``pbs_logs`` directory.  Any model output in ``archive`` will not be
deleted.

Deleting an experiment archive
------------------------------

If you also want to delete all runs from an experiment in the ``archive``, 
use the ``--hard`` flag::

   payu sweep --hard

**This will delete your runs** and can potentially erase months of work, so
use it with caution.

Hard sweeps will only delete the run output for your particular experiment.
Other experiment runs will not be harmed by this command.

.. _Postprocessing:

Postprocessing
==============

By default, payu submits all *enabled* postprocessing jobs automatically after the model 
run has completed. Postprocessing includes:

- collate
- postscript
- sync
- intake-catalog generation

These jobs can also be run manually if required.
When payu submits postprocessing jobs, it adds job dependencies to ensure that they run in the correct order:: 

   collate -> postscript -> sync -> catalog

If a postprocessing job failed, any subsequent job(s) will be terminated and removed from the queue.
You can use ``payu status`` to check the status of all postprocessing jobs.
To clean up postprocessing jobs that have been killed, please run ``payu status --update`` once.


Collate
--------

Model output in parallel jobs is sometimes divided across several files, which
can be inconvenient for analysis. Payu offers a ``collate`` subcommand to
collate these separated files into a single file. This is only necessary, and 
supported, for some models.

For most jobs, collation is called automatically. But if you need to manually
collate output from run ``K``, type the following::

   payu collate -i K

This will also collate restart ``K-1`` if ``restart: true`` in the ``collate``
section of the configuration file.

Alternatively you can directly specify a directory name containing the uncollated files 
(e.g., ``archive/restart001/ocean``)::

  payu collate -d dir_name

This is useful when the data files have been moved out of the payu
directory structure, or if you need to collate restart files, which is
necessary when changing processor layout.

If the uncollated files have been moved outside the original experiment directory,
the original configuration file may need to be provided explicitly
using the ``-c`` option::

  payu collate -d dir_name -c /path/to/config.yaml

This allows payu to use the collation settings from the specified ``config.yaml``
while reading the uncollated files from the directory provided with ``-d``.

When ``payu collate`` is called, payu will submit the subsequent postscript and sync jobs 
after collation has completed, if they are enabled in the configuration file. 

Postscript
----------

You may configure the postscript job in the configuration file (see :ref:`config`),
which will run after the model run and collation (if enabled) has completed.
To manually run the postscript for a specific run ``K``, please use::

   payu postscript -i K

Sync
----

To manually sync experiment output files to a remote archive, firstly ensure
that ``path`` in the ``sync`` namespace in ``config.yaml``, 
is correctly configured as it may overwrite any pre-exisiting outputs. 
Then run::

   payu sync

By default ``payu sync`` will not sync the latest restarts that may be pruned 
at a later date. To sync all restarts including the latest restarts, use the 
``--sync-restarts`` flag::

   payu sync  --sync-restarts

Intake-catalog generation
-------

Payu can build an `intake-esm` datastore catalog for supported model output.
To generate a catalog manually use::

   payu catalog

The command also accepts ``--model``, ``--config``, and ``--laboratory`` to
select the model, configuration file, or laboratory. Use ``--directory`` to
override the output directory, or ``--dry-run`` to print the scheduler
submission command without submitting it.

By default, the datastore is written to the experiment's ``archive`` directory.
When syncing is enabled and its destination is a local directory, the datastore
is written there instead; any existing datastore in the archive is removed to
avoid leaving a duplicate. If syncing is configured to a remote destination or
has no usable destination, the datastore is still written to the local archive.
Datastore files are excluded from the normal sync transfer.

Automatic catalog generation is disabled by default. To enable it, in
``config.yaml`` (see :ref:`config-catalog`) set::
   catalog:
       enable: true

The catalog job will be submitted as part of the postprocessing workflow.
Catalog generation is supported by ACCESS-ESM1.5, ACCESS-ESM1.6, ACCESS-OM2,
ACCESS-OM3, and MOM6 model drivers. The ``access_nri_intake`` package must be
available in the job environment; if it is not installed, payu warns and skips
catalog generation.

.. _usage-metadata:

Metadata and Related Experiments
================================

Metadata files
--------------

Each experiment has a metadata file, called ``metadata.yaml`` in the *control
directory*. This contains high-level metadata about the experiment and uses 
the ACCESS-NRI experiment schema_. An important field is the ``experiment_uuid``
which uniquely identifies the experiment. Payu generates a new UUID when:

* Using payu to clone a pre-existing git_ repository of the *control directory*

* Using payu to create and checkout a new git branch in the *control directory*

* Or, when setting up an experiment run if there is not a pre-existing metadata 
  file, UUID, or experiment ``archive`` directory.

For new experiments, payu may generate some additional metadata fields. This 
includes an experiment name, creation date, contact, and email if defined in 
the git configuration. This also includes parent experiment UUID if starting 
from restarts and the experiment UUID is defined in metadata of the parent directory 
containing the restart.

Once a metadata file is created or updated, it is copied to the directory 
that stores the archived experiment outputs. 

Some common metadata fields are shown in the table below, with their definitions.

.. table:: Metadata Fields

   +------------------+----------------------------------------+------------------------------------------+
   | Category         | Field Name                             | Definition                               |
   +==================+========================================+==========================================+
   | Autogenerated    | ``experiment_uuid``                    | A universal unique identifier (UUID)     |
   |  (do not edit)   |                                        | for the current experiment.              |
   +------------------+----------------------------------------+------------------------------------------+
   | Autogenerated    | ``name``                               | The experiment name used for the work    |
   |   (may edit)     |                                        | and archive directories.                 |
   +                  +----------------------------------------+------------------------------------------+
   |                  | ``created``                            | The creation date of the experiment in   |
   |                  |                                        | ``YYYY-MM-DD`` format.                   |
   +                  +----------------------------------------+------------------------------------------+
   |                  | ``model``                              | The name of the model being run (e.g.,   |
   |                  |                                        | ``ACCESS-OM3``, ``ACCESS-ESM1.5``).      |
   +                  +----------------------------------------+------------------------------------------+
   |                  | ``contact``                            | The name of the person running the       |
   |                  |                                        | current experiment. Automatically        |
   |                  |                                        | populated from git configuration         |
   |                  |                                        | (``user.name``).                         |
   +                  +----------------------------------------+------------------------------------------+
   |                  | ``email``                              | The email address of the experiment      |
   |                  |                                        | contact. Automatically populated from    |
   |                  |                                        | git configuration (``user.email``).      |
   +                  +----------------------------------------+------------------------------------------+
   |                  | ``url``                                | The URL of the git repository origin.    |
   +                  +----------------------------------------+------------------------------------------+
   |                  | ``parent_experiment``                  | The UUID of the parent experiment, if    |
   |                  |                                        | this experiment branches from another.   |
   +                  +----------------------------------------+------------------------------------------+
   |                  | ``parent_experiment_branch_time``      | The model time corresponding to the      |
   |                  |                                        | restart path used to create this branch. |
   +                  +----------------------------------------+------------------------------------------+
   |                  | ``parent_experiment_branch_commit``    | The Git commit hash of the source branch |
   |                  |                                        | when the new branch was created.         |
   +                  +----------------------------------------+------------------------------------------+
   |                  | ``schema_version``                     | The version of the ACCESS-NRI metadata   |
   |                  |                                        | schema used for this experiment.         |
   +------------------+----------------------------------------+------------------------------------------+

Restart metadata
----------------

Payu writes ``restart_metadata.yaml`` to each archived restart directory to record run provenance.

For ACCESS-OM3 and standalone MOM6 experiments, payu also records
additional information about the MOM6 restart decomposition.
See :ref:`mom6-restart-metadata` for details.

.. _schema: https://github.com/ACCESS-NRI/schema/blob/main/experiment_asset.json

.. _experiment_names:
Experiment names
----------------

An experiment name is used to identify the experiment inside the ``work`` and 
``archive`` sub-directories inside the *laboratory*.

The experiment name historically would default to the name of the *control 
directory*. This is still supported for experiments with pre-existing
archived outputs. To support git branches and ensure uniqueness in shared 
archives, the new default behaviour is to add the branch name and a short 
version of the experiment UUID to the name of the *control directory* when 
creating experiment names. 

For example, given a control directory named 
``my_expt`` and a UUID of ``416af8c6-d299-4ee6-9d77-4aefa8a9ebcb``, 
the experiment name would be:

* ``my_expt-perturb-416af8c6`` - if running an experiment on a branch named 
  ``perturb``.

* ``my_expt-416af8c6`` - if the control directory was not a git repository or 
  experiment was run from the ``main`` or ``master`` git branch.

To preserve backwards compatibility, if there's a pre-existing archive under 
the *control directory* name, this will remain the experiment name (e.g. 
``my_expt`` in the above example). Similarly, if the ``experiment`` value is
configured (see :ref:`config`), this will be used for the experiment name.
Alternatively, if ``experiment`` is not set but ``experiment_prefix`` is set, 
payu uses the prefix instead of the control directory name to generate the experiment name 
(i.e., ``<experiment_prefix>-<branch_name>-<UUID>``).

Switching between related experiments
-------------------------------------

To be able to run related experiments from the same control directory 
using git branches, you can use ``payu checkout`` which is a wrapper around 
``git checkout``. Creating new branches will generate a new UUID, update metadata
files, and create a branch-UUID-aware experiment name in ``archive``. 
Switching branches will change ``work`` and ``archive`` symlinks in the control 
directory to point to directories in *laboratory* if they exist.

To create a git branch for a new experiment, use the ``-b`` flag. 
For example, to create and checkout a new branch called ``perturb1``, run::

      payu checkout -b perturb1

To create a new experiment from an existing branch, specify the branch name 
or a commit hash after the new branch name. For example, 
the following creates a new experiment branch called ``perturb2`` 
that starts from ``perturb1``:: 

      payu checkout -b perturb2 perturb1

To specify a restart path to start from, use the ``--restart``/ ``-r`` flag, 
for example::

      payu checkout -b perturb --restart path/to/restart

This automatically sets the parent experiment UUID in the new branch's metadata to the
experiment UUID of the restart directory, if one exists.
Note: This can also be achieved by configuring ``restart`` (see :ref:`config`).

Alternatively, you can base a new experiment on an existing experiment, using the ``--parent-experiment`` or ``-p`` flag, for example::

      payu checkout -b perturb2 perturb1 -p ${PARENT_EXPERIMENT_UUID}

To simplify workflows, you can use ``BASE`` to refer to the experiment UUID of the source branch::

      payu checkout -b perturb2 perturb1 -p BASE

In this example, payu extracts the experiment UUID from the metadata of the source branch ``perturb1``, 
and sets it as the parent experiment UUID for the newly created branch ``perturb2``.
To checkout and switch to an existing branch and experiment, omit the ``-b`` flag. 
For example, the following checks out the ``perturb1`` branch:: 

      payu checkout perturb1

To see more ``payu checkout`` options, run::

      payu checkout --help

For more information on git branches that exist in the control directory 
repository, run::

      payu branch # Display local branches UUIDs
      payu branch --verbose # Display local branches metadata 
      payu branch --remote # Display remote branches UUIDs

Control directory and branch naming guidance
--------------------------------------------

As described above, when using branches, the experiment name is generated from the combination of
*control directory*, the branch name and the unique experiment UUID.

It can be useful to think of the *control directory* name as the top level of a 
namespace_ in which the branch name must be unique only for that control directory 
git repository [#fbranch]_.

The *control directory* therefore should have a name that, when combined with the branch name, is
meaningful and provides a sensible grouping for all the branches.

.. _namespace: https://en.wikipedia.org/wiki/Namespace

Cloning a simple experiment
~~~~~~~~~~~~~~~~~~~~~~~~~~~

When cloning the simple MOM5 bowl1 example from the payu repository 

https://github.com/payu-org/bowl1.git

it would be fine to use the repository name (``bowl1``) as the control directory 
name, but in this case, as it is a MOM5 experiment, the *control directory* is given 
the more accurate name ``mom5_bowl1``.

As an example use case, consider a group of related experiments, run sequentially from a single control directory, to explore the effect 
of changing the diffusivity. This requires a control experiment, one experiment where the 
diffusivity is halved compared to the control, and another experiment with doubled diffusivity. 
In this case, suitable branch names could be: ``control``, ``diff_halve``, ``diff_double``.

These three branches in the ``mom5_bowl1`` control directory would result in experiment 
names like:

* ``mom5_bowl1-control-c3de94ac``
* ``mom5_bowl1-diff_double-daed6c85``
* ``mom5_bowl1-diff_halve-1dba6dac``

Naming schemes will depend a lot on the use case. For example if the goal is
to create a set of related experiments to explore a number of unrelated 
idealised configurations, it could be convenient to have a single directory 
named ``mom5_idealised``.  The branches could then correspond to well known 
idealised configurations: ``bowl1``, ``single_column``, ``dome`` and ``double_gyre``.  
Running experiments from these four branches would result in experiment names like:

* ``mom5_idealised-bowl1-82664df5``
* ``mom5_idealised-single_column-8035e206``
* ``mom5_idealised-dome-9f3c7e0a``
* ``mom5_idealised-double_gyre-bafb77b6``

In the second use case, ``bowl1`` is the branch name, whereas in the first case it
was part of the control directory name. There are no rigid rules, it depends on
the use case.


Cloning an ACCESS-NRI configuration
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

As another example, when cloning a configuration such as ACCESS-OM3 25km global 
Ocean Sea-Ice configuration (``release-MC_25km_jra_ryf``): 

https://github.com/ACCESS-NRI/access-om3-configs/tree/release-MC_25km_jra_ryf

The default repository name would be ``access-om3-configs``. It is not recommended
to directly use this as the control directory name, since the default repository name is to 
curate and release *all* ACCESS-OM3 configurations.

Similarly, the branch that would be cloned (``release-MC_25km_jra_ryf``) is named
to make it unique in the repo which collects and curates *all* ACCESS-OM3 configurations.
In this case, a modified version of the branch name is a better *control directory* 
name, e.g., ``access-om3-MC_25km_jra_ryf``, indicating that this is a set of ACCESS-OM3 25km global 
Ocean Sea-Ice simulations using JRA55 repeat-year forcing.

As an example use case, consider a set of experiments to explore the effect of
modifying mixing parameters. This might require a control experiment, an experiment where
an amount is subtracted from the mixing parameter, and another where the same
amount is added. Example branch names for a such a set of experiments could 
be: ``control``, ``mix_plus``, ``mix_minus``.

This would give three branches in the ``access-om3-MC_25km_jra_ryf`` control directory
with experiment names like:

* ``access-om3-MC_25km_jra_ryf-control-505191d6``
* ``access-om3-MC_25km_jra_ryf-mix_plus-137f7f2e``
* ``access-om3-MC_25km_jra_ryf-mix_minus-216c9431``

Common flags
===============

The flag below can be applied to all payu subcommands.

.. option:: -h, --help

   Display help information about the command and its usage.

.. option:: --stacktrace
   
   Enable full Python stacktraces for warnings. 
   By default, payu displays only the warning messages to remain user-friendly. 
   It will be helpful to enable this flag when debugging internal issues or reporting bugs.


Getting support
===============

To display information about the current computing environment and machine 
configuration, use the support command::

   payu support

The output includes:

* Payu version and installation path.

* Python version and the full system path where packages are loaded from.

* Loaded modules (e.g., PBS).

* Machine information, such as the Operating System and CPU architecture.

This will be helpful in debugging environment issues or providing necessary details 
when reporting an issue.

.. rubric:: Footnotes

.. [#fbranch] The branch name must be unique for any repository it will be pushed to. 
   If the intention is to push multiple control repositories to a single repo this must 
   be taken into account to avoid branch naming conflicts.

