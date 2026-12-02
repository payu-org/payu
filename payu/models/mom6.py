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
from collections.abc import Mapping
from pathlib import Path
from shlex import quote
from datetime import timedelta
import cftime
from collections import deque

# Extensions
import f90nml
import shutil
from ruamel.yaml.error import YAMLError
from warnings import warn
from glob import glob

# Local
from payu.models.fms import Fms
from payu.models.mom_mixin import MomMixin
from payu.git_utils import GitRepository
from payu.models.model import IntakeMixin
from payu.models.fms import get_uncollated_files
from payu.errors import PayuConfigError
from payu.metadata import RESTART_METADATA_FILENAME, RESTART_METADATA_YAML


MOM6_DOCS = ["MOM_parameter_doc.*","available_diags.*"]


def _parameter_filenames(input_nml, namelist):
    filenames = input_nml.get(namelist, {}).get('parameter_filename', [])
    return [filenames] if isinstance(filenames, str) else filenames


def mom6_add_parameter_files(model):
    """Add parameter files defined in input.nml to model configuration files.
    Broken out of mom6 class so can be used in other models"""
    input_nml = f90nml.read(os.path.join(model.control_path, 'input.nml'))

    input_namelists = ['MOM_input_nml']
    if 'SIS_input_nml' in input_nml:
        input_namelists.append('SIS_input_nml')

    for namelist in input_namelists:
        filenames = _parameter_filenames(input_nml, namelist)

        if filenames == []:
            print("payu: warning: MOM6: There are no parameter files "
                  f"listed under {namelist} in input.nml")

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

    def check_restart_compatibility(self):
        check_mom6_restart_compatibility(self)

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


def _configured_mom6_layouts(control_path):
    """Read explicit layout parameters, leaving unresolved cases to MOM6."""
    control_path = Path(control_path)
    input_nml = f90nml.read(control_path / 'input.nml')
    assignments = {name: {} for name in ('LAYOUT', 'IO_LAYOUT', 'AUTO_MASKTABLE')}
    parameter = re.compile(r'(?:(#override|#define|#undef)\s+)?'
                           r'(LAYOUT|IO_LAYOUT|AUTO_MASKTABLE)\b\s*(.*)')

    for filename in _parameter_filenames(input_nml, 'MOM_input_nml'):
        for line in (control_path / filename).read_text().splitlines():
            line = line.split('!', 1)[0].strip()
            match = parameter.fullmatch(line)
            if not match:
                # Leave conditional input and unhandled parameter directives to MOM6.
                if line.startswith(('#include', '#if', '#elif', '#else', '#endif')) or (
                    line.startswith('#') and any(re.search(rf'\b{name}\b', line) for name in assignments)
                ):
                    return None
                continue

            directive, name, value = match.groups()
            if directive in ('#define', '#undef') and name == 'AUTO_MASKTABLE' and not value:
                value = 'True' if directive == '#define' else 'False'
            elif value.startswith('='):
                value = value[1:].strip()
            else:
                return None

            is_override = directive == '#override'
            if is_override in assignments[name]:
                return None
            assignments[name][is_override] = value

    values = {name: options.get(True, options.get(False)) for name, options in assignments.items()}
    auto_masktable = values['AUTO_MASKTABLE']
    if auto_masktable is not None and auto_masktable.lower() not in ('false', '.false.', 'f'):
        return None

    layout, io_layout = values['LAYOUT'], values['IO_LAYOUT']
    if io_layout is None:
        io_layout = '1,1'
    if not all(re.fullmatch(r'\d+\s*,\s*\d+', value or '') for value in (layout, io_layout)):
        return None
    layout = [int(value) for value in layout.split(',')]
    io_layout = [int(value) for value in io_layout.split(',')]
    if io_layout == [0, 0]:
        io_layout = layout
    if not all(layout) or not all(io_layout):
        return None
    if any(processors % groups for processors, groups in zip(layout, io_layout)):
        return None
    return layout, io_layout


def check_mom6_restart_compatibility(model):
    """Reject a known MOM6 restart I/O layout mismatch before launch."""
    if not model.prior_restart_path:
        return

    restart_path = Path(model.prior_restart_path)
    tile_groups = {Path(tile).stem for tile in get_uncollated_files(restart_path)}
    if not tile_groups:
        return

    mixed = sorted(name for name in tile_groups if (restart_path / name).is_file())
    if mixed:
        raise PayuConfigError(
            f"Restart {restart_path} contains both whole files and tiles for: {', '.join(mixed)}. "
            "Keep one complete representation for each file group before retrying."
        )

    metadata_path = Path(model.expt.control_path) / model.expt.prior_restart_path / RESTART_METADATA_FILENAME
    try:
        metadata = RESTART_METADATA_YAML.load(metadata_path)
    except (OSError, YAMLError):
        metadata = None
    source = metadata.get('mom6_restart') if isinstance(metadata, Mapping) else None
    if not isinstance(source, Mapping) or source.get('representation') != 'tiled' or not all(
        isinstance(pair, list) and len(pair) == 2 and all(type(n) is int and n > 0 for n in pair)
        for pair in (source.get('layout'), source.get('io_layout'))
    ):
        warn(f"Cannot confirm MOM6 restart compatibility for {restart_path}: "
             f"no valid tiled decomposition in {metadata_path}.")
        return

    try:
        target = _configured_mom6_layouts(model.control_path)
    except (OSError, ValueError):
        target = None
    if target is None:
        warn(f"Cannot confirm MOM6 restart compatibility for {restart_path}: "
             "the target LAYOUT or IO_LAYOUT could not be determined before launch.")
        return

    layout, io_layout = target
    if io_layout == source['io_layout']:
        if layout != source['layout']:
            warn(f"Cannot confirm MOM6 restart compatibility for {restart_path}: "
                 f"LAYOUT changes from {source['layout']} to {layout} with the same IO_LAYOUT {io_layout}.")
        return

    command = f"payu collate -d {quote(str(restart_path))}"
    raise PayuConfigError(
        f"Tiled MOM6 restart {restart_path} cannot be used with the configured decomposition. "
        f"Restart LAYOUT={source['layout']}, IO_LAYOUT={source['io_layout']}. "
        f"Target LAYOUT={layout}, IO_LAYOUT={io_layout}.\n"
        f"To collate this restart in place, run `{command}` and wait for it to succeed before retrying. "
        "For a shared or read-only restart supplied through 'restart:', make a writable copy, "
        "point 'restart:' at the copy, and run the same command with the copied path."
    )
