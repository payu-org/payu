import os
import shutil
from pathlib import Path
import pytest

import pytest
import f90nml

import payu

from test.common import cd
from test.common import tmpdir, ctrldir, labdir, expt_workdir, ctrldir_basename
from test.common import expt_archive_dir
from test.common import write_config, write_metadata
from test.common import make_random_file, make_inputs, make_exe
from test.test_git_utils import create_new_repo

from types import SimpleNamespace
from payu.errors import PayuConfigError
from payu.models.mom6 import Mom6, check_mom6_restart_compatibility, get_mom6_restart_metadata
from payu.models.cesm_cmeps import CesmCmeps
from payu.metadata import RESTART_METADATA_FILENAME, RESTART_METADATA_YAML

@pytest.fixture(autouse=True)
def setup_module(setup_test_dir, empty_workdir):
    """Put any test-wide setup code in here, e.g. creating test files.
    Files created here will be automatically cleaned up by `setup_test_dir` fixture after tests.
    """
    write_metadata()
    config = {
            'laboratory': 'lab',
            'jobname': 'testrun',
            'model': 'mom6',
            'exe': 'test.exe',
            'experiment': ctrldir_basename,
            'metadata': {
                'enable': False
            }
    }
    write_config(config)

@pytest.mark.parametrize(
    "input_nml, expected_files_added",
    [
        (
            {
                "MOM_input_nml": {
                    "parameter_filename": "MOM_Input"
                }
            },
            ["MOM_Input"]
        ),
        (
            {
                "SIS_input_nml": {
                    "parameter_filename": "SIS_Input"
                }
            },
            ["SIS_Input"]
        ),
        (
            {
                "MOM_input_nml": {
                    "parameter_filename": ["MOM_Input", "MOM_override"]
                },
                "SIS_input_nml": {
                    "output_directory": '.'
                }
            },
            ["MOM_Input", "MOM_override"]
        )
    ])
def test_mom6_add_parameter_files(input_nml,
                                  expected_files_added):
    # Create config.nml
    input_nml_fp = os.path.join(ctrldir, 'input.nml')
    f90nml.write(input_nml, input_nml_fp)

    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, reproduce=False)
        model = expt.models[0]

    prior_config_files = model.config_files[:]

    # Function to test
    payu.models.mom6.mom6_add_parameter_files(model)

    # Check files are added to config_files
    added_files = set(model.config_files).difference(prior_config_files)
    assert added_files == set(expected_files_added)

    # Tidy up input.nml
    os.remove(input_nml_fp)

@pytest.fixture
def mom_parameter_doc(request):

    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, reproduce=False)
        model = expt.models[0]

   # Create docs
    if (request.param != None) :
        for file in request.param:
            filename = os.path.join(model.work_path, file)
            make_random_file(filename, 8)

    yield model

    # and Tidy up 
    if (request.param != None) :
        for file in request.param:
            filename = os.path.join(model.work_path, file)
            os.remove(filename)


@pytest.mark.parametrize(
        "mom_parameter_doc", 
        [["MOM_parameter_doc.all","MOM_parameter_doc.debug","MOM_parameter_docs.debug", "available_diags.000000"]],
        indirect=True
)
@pytest.mark.filterwarnings("error")
def test_mom6_save_doc_files(mom_parameter_doc):
    # Confirm that mom6_save_doc_filse moves files names MOM_parameter_doc.* into the docs folder of a config
    # and doesn't move files that don't match that name

    # don't try and commit during tests
    mom_parameter_doc.expt.runlog.enabled = False

    # Function to test
    payu.models.mom6.mom6_save_docs_files(mom_parameter_doc)

    # Check MOM_parameter_doc.* are added to control_path
    for file in ["MOM_parameter_doc.all","MOM_parameter_doc.debug", "available_diags.000000"]:
        filename = os.path.join(mom_parameter_doc.control_path, "docs", file)
        assert os.path.isfile(filename)==True , "Payu did not move MOM_parameter_doc.* files into docs folder"
        os.remove(filename)

    # Check fake files are not added to control_path
    for file in ["MOM_parameter_docs.debug"]:
        filename = os.path.join(mom_parameter_doc.control_path, "docs", file)
        assert os.path.isfile(filename)==False, "Payu incorrectly moved MOM_parameter_docs.* files into docs folder"


@pytest.mark.parametrize(
        "mom_parameter_doc", 
        [["MOM_parameter_doc.layout"]],
        indirect=True
)
@pytest.mark.filterwarnings("error")
def test_mom6_commit_doc_files(mom_parameter_doc):
    # Confirm that mom6_save_doc_files commits files named MOM_parameter_doc.* into the docs folder of a config
    mom_parameter_doc.expt.runlog.enabled = True

    #init a git repo
    repo = create_new_repo(Path(mom_parameter_doc.control_path))
    initial_commit = repo.head.commit

    # Function to test
    payu.models.mom6.mom6_save_docs_files(mom_parameter_doc)

    # Check files are added to control_path
    for file in ["MOM_parameter_doc.layout"]:
        filename = os.path.join(mom_parameter_doc.control_path, "docs", file)
        assert os.path.isfile(filename)==True , "docs/MOM_parameter_doc.* do not exist"
        os.remove(filename)
    
    assert repo.head.commit != initial_commit,  "Payu did not commit MOM_parameter_doc.layout"

    # Confirm it doesn't commit twice if unchanged
    initial_commit = repo.head.commit
    payu.models.mom6.mom6_save_docs_files(mom_parameter_doc)

    assert repo.head.commit == initial_commit,  "Payu commit MOM_parameter_doc incorrectly"

    # Confirm it does commit twice correctly
    file = "MOM_parameter_doc.all"
    filename = os.path.join(mom_parameter_doc.work_path, file)
    make_random_file(filename, 8)

    payu.models.mom6.mom6_save_docs_files(mom_parameter_doc)

    assert repo.head.commit != initial_commit,  "Payu did not commit MOM_parameter_doc.all"

    # and Tidy up 
    filename = os.path.join(mom_parameter_doc.work_path, file)
    os.remove(filename)


@pytest.mark.parametrize(
        "mom_parameter_doc", 
        [["MOM_parameter_doc.layout"]],
        indirect=True
)
@pytest.mark.filterwarnings("error")
def test_mom6_not_commit_doc_files(mom_parameter_doc):
    # Confirm that mom6_save_doc_files doesn't commits files if runlog is False

    mom_parameter_doc.expt.runlog.enabled = False

    #init a git repo
    repo = create_new_repo(Path(mom_parameter_doc.control_path))
    initial_commit = repo.head.commit

    # Function to test
    payu.models.mom6.mom6_save_docs_files(mom_parameter_doc)

    # Check files are added to control_path
    for file in ["MOM_parameter_doc.layout"]:
        filename = os.path.join(mom_parameter_doc.control_path, "docs", file)
        assert os.path.isfile(filename)==True , "docs/MOM_parameter_doc.* do not exist"
        os.remove(filename)
    
    assert repo.head.commit == initial_commit,  "Payu incorrectly committed MOM_parameter_docs.layout"

@pytest.mark.parametrize(
        "mom_parameter_doc", 
        [None],
        indirect=True
)
@pytest.mark.filterwarnings("error")
def test_mom6_not_commit_doc_files(mom_parameter_doc):
    # Confirm that mom6_save_doc_files doesn't commits files if runlog is False

    #init a git repo
    repo = create_new_repo(Path(mom_parameter_doc.control_path))
    initial_commit = repo.head.commit

    # Function to test
    payu.models.mom6.mom6_save_docs_files(mom_parameter_doc)
   
    assert repo.head.commit == initial_commit,  "Payu incorrectly committed with no docs to add"


def test_setup():
    input_nml = {
        "MOM_input_nml": {
            "input_filename": 'F',
            "parameter_filename": ["MOM_input", "MOM_override"]
        },
        "SIS_input_nml": {
            "parameter_filename": "SIS_input"
        }
    }

    expected_files_added = {'input.nml', 'diag_table',
                            'MOM_input', 'MOM_override', 'SIS_input'}

    # Create config files in control directory
    for file in expected_files_added:
        if file != 'input.nml':
            filename = os.path.join(ctrldir, file)
            make_random_file(filename, 8)

    # Create config.nml
    input_nml_fp = os.path.join(ctrldir, 'input.nml')
    f90nml.write(input_nml, input_nml_fp)

    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, reproduce=False)
        model = expt.models[0]

        # Function to test
        model.setup()

    # Check config files are moved to model's work path
    work_path_files = os.listdir(model.work_path)
    for file in expected_files_added:
        assert file in work_path_files

    # Check input.nml was patched as new run
    work_input_fpath = os.path.join(model.work_path, 'input.nml')
    input_nml = f90nml.read(work_input_fpath)
    assert input_nml['MOM_input_nml']['input_filename'] == 'n'
    assert input_nml['SIS_input_nml']['input_filename'] == 'n'


def test_get_cur_expt_time():
    """ Test that get_model_cur_expt_time() correctly reads the start date from input.nml 
    and the time from ocean.stats."""
    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, reproduce=False)

    # Write a restart date into input.nml
    input_path = os.path.join(expt.work_path, 'input.nml')
    nml = f90nml.Namelist()
    nml['ocean_solo_nml'] = {'date_init': [1900, 1, 31, 0, 0, 0]}
    f90nml.write(nml, input_path, force=True)

    # Write a timestep into ocean.stats
    stats_path = os.path.join(expt.work_path, 'ocean.stats')
    with open(stats_path, 'w') as f:
        f.write("360,      50.000,\n") # timestep, time in days

    # Write a calendar into ocean_solo.res
    ocean_solo_path = os.path.join(expt.work_path, 'INPUT', 'ocean_solo.res')
    os.makedirs(os.path.dirname(ocean_solo_path), exist_ok=True)
    with open(ocean_solo_path, 'w') as f:
        f.write("2\n")  # Use Julian calendar

    cur_expt_time = expt.get_model_cur_expt_time()
    assert cur_expt_time.isoformat() == "1900-03-21T00:00:00"
    
@pytest.mark.parametrize("missing_file",[
    (
        ['input.nml']
    ),
    (
        ['ocean.stats']
    ),
    (
        ['ocean_solo.res']
    ),
    (
        ['input.nml', 'ocean.stats', 'ocean_solo.res']
    )
])
def test_get_cur_expt_time_missing_files(missing_file):
    """ Test that get_model_cur_expt_time() correctly handles missing files."""
    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, reproduce=False)

    # Write a restart date into input.nml
    input_path = os.path.join(expt.work_path, 'input.nml')
    nml = f90nml.Namelist()
    nml['ocean_solo_nml'] = {'date_init': [1900, 1, 31, 0, 0, 0]}
    f90nml.write(nml, input_path, force=True)

    # Write a timestep into ocean.stats
    stats_path = os.path.join(expt.work_path, 'ocean.stats')
    with open(stats_path, 'w') as f:
        f.write("360,      50.000,\n") # timestep, time in days

    # Write a calendar into ocean_solo.res
    ocean_solo_path = os.path.join(expt.work_path, 'INPUT', 'ocean_solo.res')
    os.makedirs(os.path.dirname(ocean_solo_path), exist_ok=True)
    with open(ocean_solo_path, 'w') as f:
        f.write("2\n")  # Use Julian calendar

    for file in missing_file:
        if file == 'input.nml' or file == 'ocean.stats':
            os.remove(os.path.join(expt.work_path, file))
        elif file == 'ocean_solo.res':
            os.remove(os.path.join(expt.work_path, 'INPUT', file))

    with pytest.raises(FileNotFoundError):
        cur_expt_time = expt.get_model_cur_expt_time()


def test_read_start_date():
    """ Test that read_start_date() correctly handle errors."""
    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, reproduce=False)

    # Write a restart date into input.nml
    input_path = os.path.join(expt.work_path, 'input.nml')
    nml = f90nml.Namelist()
    nml['top_key'] = {'key': 'value'}
    f90nml.write(nml, input_path, force=True)

    # Write a calendar and current model time into ocean_solo.res
    ocean_solo_path = os.path.join(expt.work_path, 'INPUT', 'ocean_solo.res')
    os.makedirs(os.path.dirname(ocean_solo_path), exist_ok=True)
    with open(ocean_solo_path, 'w') as f:
        f.write("2\n")  # Use Julian calendar

    with pytest.raises(ValueError, match=f"Key 'date_init' not found in {input_path}"):
        calendar = expt.model.get_calendar(ocean_solo_path)
        start_date = expt.model.read_start_date(input_path, calendar)


def test_read_timestep():
    """ Test that read_timestep() correctly handle errors."""
    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, reproduce=False)

    # Write a timestep into ocean.stats
    stats_path = os.path.join(expt.work_path, 'ocean.stats')
    with open(stats_path, 'w') as f:
        f.write("0\n")

    with pytest.raises(IndexError):
        timestep = expt.model.read_timestep(stats_path)

def test_get_calendar():
    """ Test that get_calendar() correctly handle error when ocean_solo.res is empty."""
    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, reproduce=False)
    
    # Write a calendar into ocean_solo.res
    ocean_solo_path = os.path.join(expt.work_path, 'INPUT', 'ocean_solo.res')
    os.makedirs(os.path.dirname(ocean_solo_path), exist_ok=True)
    with open(ocean_solo_path, 'w') as f:
        f.write("\n")  # Empty

    with pytest.raises(IndexError):
        calendar = expt.model.get_calendar(ocean_solo_path)

@pytest.mark.parametrize(
    "document,tiles,expected",
    [
        pytest.param(
            "LAYOUT = 72,48\nIO_LAYOUT = 0,0\n",
            True,
            {"layout": [72, 48], "io_layout": [72, 48], "representation": "tiled"},
            id="default-io-layout-with-tiled-restart",
        ),
        pytest.param(
            "LAYOUT = 72,48\nIO_LAYOUT = 6,4\n",
            False,
            {"layout": [72, 48], "io_layout": [6, 4], "representation": "collated"},
            id="explicit-io-layout-with-collated-restart",
        ),
        pytest.param(
            "LAYOUT = 40,70\nIO_LAYOUT = 0,0\n",
            False,
            {"layout": [40, 70], "io_layout": [40, 70], "representation": "collated"},
            id="default-io-layout-with-collated-restart",
        ),
    ],
)
def test_get_mom6_restart_metadata(tmp_path, document, tiles, expected):
    """
    Read effective runtime layouts and detect the restart file reprensentation.
    """
    output_path = tmp_path / "output000"
    restart_path = tmp_path / "restart000"
    output_path.mkdir()
    restart_path.mkdir()

    (output_path / "MOM_parameter_doc.layout").write_text(document)

    if tiles:
        (restart_path / "access-om3.mom6.r.nc.0000").touch()
        (restart_path / "access-om3.mom6.r.nc.0001").touch()

    model = SimpleNamespace(
        output_path=str(output_path),
        restart_path=str(restart_path)
    )

    assert get_mom6_restart_metadata(model) == {"mom6_restart": expected}

@pytest.mark.parametrize(
    "document",
    [
        "LAYOUT = 72, 48\n",
        "IO_LAYOUT = 0, 0\n",
        "LAYOUT = invalid\nIO_LAYOUT = 0, 0\n",
        "LAYOUT = 72, 48\nIO_LAYOUT = invalid\n",
    ],
)
def test_get_mom6_restart_metadata_missing_layout(tmp_path, document):
    """
    Omit decomposition metadata if either runtime layout cannot be parsed
    """
    output_path = tmp_path / "output000"
    output_path.mkdir()
    (output_path / "MOM_parameter_doc.layout").write_text(document)

    model = SimpleNamespace(
        output_path=str(output_path),
        restart_path=tmp_path / "restart000",
    )

    assert get_mom6_restart_metadata(model) == {}

def test_get_mom6_restart_metadata_missing_document(tmp_path):
    """
    Omit decomposition metadata when MOM6 did not produce a layout document
    """
    model = SimpleNamespace(
        output_path=tmp_path / "output000",
        restart_path=tmp_path / "restart000",
    )

    assert get_mom6_restart_metadata(model) == {}


@pytest.mark.parametrize(
    'files,metadata,override,expected',
    [
        pytest.param(['MOM.res.nc'], True, '#override IO_LAYOUT = 3,4', None, id='collated'),
        pytest.param(['MOM.res.nc.0000'], True, '', None, id='matching-tiles'),
        pytest.param(['MOM.res.nc.0000'], True, '#override IO_LAYOUT = 3,4', 'mismatch', id='same-tile-count'),
        pytest.param(['MOM.res.nc.0000'], True, '#override IO_LAYOUT = 0,0', 'mismatch', id='io-layout-follows-layout'),
        pytest.param(['MOM.res.nc.0000'], True, '#define AUTO_MASKTABLE', 'unknown', id='runtime-layout'),
        pytest.param(['MOM.res.nc.0000'], True, '#override LAYOUT = 48,24', 'unknown', id='same-io-layout'),
        pytest.param(['MOM.res.nc.0000'], False, '', 'unknown', id='legacy-tiles'),
        pytest.param(['MOM.res.nc', 'MOM.res.nc.0000'], True, '', 'mixed', id='mixed-representations'),
    ],
)
def test_check_mom6_restart_compatibility(tmp_path, files, metadata, override, expected):
    restart = tmp_path / 'restart000'
    restart.mkdir()
    for name in files:
        (restart / name).touch()
    if metadata:
        RESTART_METADATA_YAML.dump(
            {'mom6_restart': {'layout': [24, 24], 'io_layout': [4, 3], 'representation': 'tiled'}},
            restart / RESTART_METADATA_FILENAME,
        )
    f90nml.write(
        {'MOM_input_nml': {'parameter_filename': ['MOM_input', 'MOM_override']}},
        tmp_path / 'input.nml',
    )
    (tmp_path / 'MOM_input').write_text('LAYOUT = 24,24\nIO_LAYOUT = 4,3\n')
    (tmp_path / 'MOM_override').write_text(override)
    model = SimpleNamespace(
        expt=SimpleNamespace(control_path=tmp_path, prior_restart_path=restart),
        control_path=tmp_path, prior_restart_path=restart,
    )

    if expected == 'unknown':
        with pytest.warns(UserWarning, match='Cannot confirm MOM6 restart compatibility'):
            check_mom6_restart_compatibility(model)
    elif expected in ('mismatch', 'mixed'):
        message = 'payu collate -d' if expected == 'mismatch' else 'both whole files and tiles for: MOM.res.nc'
        with pytest.raises(PayuConfigError, match=message) as error:
            check_mom6_restart_compatibility(model)
        if expected == 'mismatch':
            effective_io = [24, 24] if '0,0' in override else [3, 4]
            assert f'Target LAYOUT=[24, 24], IO_LAYOUT={effective_io}' in str(error.value)
    else:
        check_mom6_restart_compatibility(model)


@pytest.mark.parametrize(
    "driver,components,document",
    [
        pytest.param(Mom6, {}, False, id="mom6-missing-document"),
        pytest.param(CesmCmeps, {"ocn": "mom"}, False, id="cmeps-missing-document"),
        pytest.param(CesmCmeps, {"ocn": "docn"}, True, id="cmeps-without-mom6"),
    ],
)
def test_get_restart_metadata_returns_empty(
    tmp_path, driver, components, document
):
    output_path = tmp_path / "output000"
    restart_path = tmp_path / "restart000"
    output_path.mkdir()
    restart_path.mkdir()

    if document:
        (output_path / "MOM_parameter_doc.layout").write_text(
            "LAYOUT = 24,18\nIO_LAYOUT = 4,3\n"
        )

    model = SimpleNamespace(
        output_path=output_path,
        restart_path=restart_path,
        components=components,
    )

    assert driver.get_restart_metadata(model) == {}


@pytest.mark.parametrize(
    "restart_files,expected_representation",
    [
        pytest.param(
            ["MOM.res.nc.0000", "MOM.res.nc.0001"], "tiled", id="tiled-restart"
        ),
        pytest.param(["MOM.res.nc"], "collated", id="collated-restart"),
    ],
)
def test_archive_writes_mom6_restart_metadata(
    restart_files, expected_representation
):
    """
    Archive a MOM6 run with a real Experiment and check the decomposition
    written to restart000/restart_metadata.yaml.
    """
    config = {
        'laboratory': 'lab',
        'jobname': 'testrun',
        'model': 'mom6',
        'exe': 'test.exe',
        'experiment': ctrldir_basename,
        'runlog': False,
        'metadata': {
            'enable': False
        }
    }
    write_config(config)

    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, reproduce=False)

    # Files a MOM6 run leaves in the work directory. Model.archive removes
    # empty files, so give them some content.
    (expt_workdir / "MOM_parameter_doc.layout").write_text(
        "LAYOUT = 40,70\nIO_LAYOUT = 0,0\n"
    )
    work_restart = Path(expt.models[0].work_restart_path)
    work_restart.mkdir(parents=True)
    for restart_file in restart_files:
        make_random_file(work_restart / restart_file, 8)

    with cd(ctrldir):
        expt.archive()

    output_path = expt_archive_dir / "output000"
    restart_path = expt_archive_dir / "restart000"
    assert (output_path / "MOM_parameter_doc.layout").exists()
    assert sorted(os.listdir(restart_path)) == sorted(
        restart_files + [RESTART_METADATA_FILENAME]
    )

    metadata_path = restart_path / RESTART_METADATA_FILENAME
    restart_metadata = RESTART_METADATA_YAML.load(metadata_path)

    assert restart_metadata["payu_current_run"] == 0
    assert restart_metadata["mom6_restart"] == {
        "layout": [40, 70],
        "io_layout": [40, 70],
        "representation": expected_representation,
    }

    # Layouts are written inline
    content = metadata_path.read_text()
    assert "layout: [40, 70]" in content
    assert "io_layout: [40, 70]" in content
