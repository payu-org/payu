# coding: utf-8
"""payu.models.mom6
   ================

   Driver interface to the MOM6 ocean model.

   :copyright: Copyright 2011 Marshall Ward, see AUTHORS for details
   :license: Apache License, Version 2.0, see LICENSE for details
"""

# Standard library
import os
import re
from pathlib import Path
from datetime import timedelta
import cftime
from collections import deque
import warnings

# Extensions
import f90nml
import shutil
from warnings import warn
from glob import glob

# Local
from payu.models.fms import Fms
from payu.models.mom_mixin import MomMixin
from payu.git_utils import GitRepository
from payu.models.model import IntakeMixin
from payu.models.fms import get_uncollated_files


MOM6_DOCS = ["MOM_parameter_doc.*","available_diags.*"]

def mom6_add_parameter_files(model):
    """Add parameter files defined in input.nml to model configuration files.
    Broken out of mom6 class so can be used in other models"""
    input_nml = f90nml.read(os.path.join(model.control_path, 'input.nml'))

    input_namelists = ['MOM_input_nml']
    if 'SIS_input_nml' in input_nml:
        input_namelists.append('SIS_input_nml')

    for input in input_namelists:
        input_namelist = input_nml.get(input, {})
        filenames = input_namelist.get('parameter_filename', [])

        if filenames == []:
            warnings.warn("MOM6: There are no parameter files "
                          f"listed under {input} in input.nml")

        if isinstance(filenames, str):
            model.config_files.append(filenames)
        else:
            model.config_files.extend(filenames)

def mom6_save_docs_files(model):
    """Add docs files created as MOM output back to the control directory"""
    docs_folder = os.path.join(model.control_path, 'docs')
    os.makedirs(docs_folder, exist_ok=True)

    # copy everything that matches MOM_parameter_doc.* to the control dir
    for pattern in MOM6_DOCS:
        for f in glob(os.path.join(model.work_path, pattern)):
            try:
                shutil.copy(f, docs_folder)
            except Exception as e:
                warn(e)

    if model.expt.runlog.enabled: #if runlog true, default to true
        # commit new files to the control dir
        repo = GitRepository(repo_path = model.control_path, catch_error=True)
        if repo.repo is None:
            warn("Failed to commit MOM6 run-time configuration to the control directory.")
            return

        paths_to_commit = []
        for pattern in MOM6_DOCS:
            for i in glob(os.path.join(docs_folder, pattern)):
                paths_to_commit.append(i)

        repo.commit(
            commit_message = "payu archive: documentation of MOM6 run-time configuration" ,
            paths_to_commit = paths_to_commit
        )

class Mom6(IntakeMixin, MomMixin, Fms):
    """Interface to GFDL's MOM6 ocean model."""

    def __init__(self, expt, name, config):

        # FMS initialisation
        super(Mom6, self).__init__(expt, name, config)

        self.model_type = 'mom6'
        self.default_exec = 'MOM6'

        self.config_files = [
            'input.nml',
            'diag_table',
        ]

        self.optional_config_files = [
            'data_table',
            'field_table'
        ]

        self.intake_builder = 'Mom6Builder'

    def setup(self):
        # FMS initialisation
        super(Mom6, self).setup()

        # Add parameter files to config files
        mom6_add_parameter_files(self)

        # Copy configuration files over to work path
        self.setup_configuration_files()

        self.init_config()

    def init_config(self):
        """Patch input.nml as a new or restart run."""

        input_fpath = os.path.join(self.work_path, 'input.nml')

        input_nml = f90nml.read(input_fpath)

        if (self.prior_restart_path is None):
            input_type = 'n'
        else:
            input_type = 'r'
        input_nml['MOM_input_nml']['input_filename'] = input_type

        if 'SIS_input_nml' in input_nml:
            input_nml['SIS_input_nml']['input_filename'] = input_type

        f90nml.write(input_nml, input_fpath, force=True)

    def archive(self):
        # Move any the MOM_parameter_docs output back into the control repo 
        # and commit it for documentation
        mom6_save_docs_files(self)

        super().archive()

    def get_restart_metadata(self):
        """
        Return MOM6 restart decomposition metadata.
        """
        return get_mom6_restart_metadata(self)

    def read_start_date(self, input_path, calendar):
        """Read the start date from input.nml."""
        input_nml = f90nml.read(input_path)
        start_date_list = input_nml.get('ocean_solo_nml', {}).get('date_init', None)
        if start_date_list is None:
            raise ValueError(f"Key 'date_init' not found in {input_path}")
        return cftime.datetime(*start_date_list, calendar=calendar)

    def read_timestep(self, stats_path):
        """ Read the current timestep from ocean.stats."""
        with open(stats_path, 'r') as f:
            line = deque(f, maxlen=1)[0]
            timestep = float(line.split(',')[1])
            return timestep

    def get_cur_expt_time(self):
        """Get the current experiment time from log file.
        --- 
        output:
            cftime.datetime
        """
        ocean_solo_path = os.path.join(self.expt.work_path, 'INPUT', 'ocean_solo.res')
        calendar = self.get_calendar(ocean_solo_path)

        input_path = os.path.join(self.expt.work_path, 'input.nml')
        start_date = self.read_start_date(input_path, calendar)

        stats_path = os.path.join(self.expt.work_path, 'ocean.stats')
        timestep = self.read_timestep(stats_path)

        cur_expt_time = start_date + timedelta(days=timestep)
        return cur_expt_time


def get_mom6_restart_metadata(model):
    """
    Return the MOM6 restart metadata entry, {"mom6_restart": {...}}, using the
    effective layout recorded at runtime in MOM_parameter_doc.layout.
    Return {} if the layout cannot be read.
    """
    doc = Path(model.output_path) / "MOM_parameter_doc.layout"
    if not doc.exists():
        return {}

    content = doc.read_text()

    def get_layout(name):
        match = re.search(
            rf"(?m)^{name}\s*=\s*(\d+)\s*,\s*(\d+)",
            content,
        )
        return list(map(int, match.groups())) if match else None

    layout = get_layout("LAYOUT")
    io_layout = get_layout("IO_LAYOUT")

    if layout is None or io_layout is None:
        return {}

    # MOM6 uses LAYOUT when IO_LAYOUT = 0,0
    if io_layout == [0, 0]:
        io_layout = layout.copy()

    return {
        "mom6_restart": {
            "layout": layout,
            "io_layout": io_layout,
            "representation": "tiled" if get_uncollated_files(model.restart_path) else "collated",
        }
    }
