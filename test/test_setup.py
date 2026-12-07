import copy
import os
import datetime
from pathlib import Path
import pytest
import shutil
from unittest.mock import patch

import json

import payu
import payu.errors as errors

from .common import cd, make_random_file, get_manifests, make_restarts
from .common import tmpdir, ctrldir, labdir, workdir
from .common import payu_init, payu_setup, sweep_work
from .common import config as config_orig
from .common import write_config
from .common import make_exe, make_inputs, make_expt_archive_dir

# Config files in the test model driver
CONFIG_FILES = ['data', 'diag', 'input.nml']
OPTIONAL_CONFIG_FILES = ['opt_data']
INPUT_NML_FILENAME = 'input.nml'

config_orig = copy.deepcopy(config_orig)


@pytest.fixture(autouse=True)
def setup_and_teardown():
    # Create tmp, lab and control directories
    try:
        tmpdir.mkdir()
        labdir.mkdir()
        ctrldir.mkdir()
    except Exception as e:
        print(e)

    yield

    # Remove tmp directory
    try:
        shutil.rmtree(tmpdir)
    except Exception as e:
        print(e)


def init_experiment(config, reproduce=None, runlog_off=False, repeat=False):
    """Helper function to initialize an experiment with a given config."""
    write_config(config)
    make_inputs()

    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, 
                                        mpi_check=False, 
                                        reproduce=reproduce, 
                                        runlog_off=runlog_off, 
                                        repeat=repeat)
        return expt


def test_init():
    init_experiment(config_orig)
    # Check all the correct directories have been created
    for subdir in ['bin', 'input', 'archive', 'codebase']:
        assert((labdir / subdir).is_dir())

@pytest.mark.parametrize(
    "mpicheck_arg, mpicheck_env, expected_mpicheck",
    [
        (True, "True", True),
        (False, "True", False),
        (True, "False", False)
    ]
)
def test_init_with_mpicheck(monkeypatch, mpicheck_arg, mpicheck_env, expected_mpicheck):
    """Test that mpi_check flag works as expected and experiment initialises successfully."""
    write_config(config_orig)
    make_inputs()

    monkeypatch.setenv('PAYU_MPI_CHECK', mpicheck_env)
    fake_paths = {'/This/is/a/fake/path'}

    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        with patch('payu.experiment.envmod.check_user_modulepaths',
                   return_value=(set(), fake_paths)), \
            patch('payu.envmod.check_for_mpirun') as mock_check:
            expt = payu.experiment.Experiment(lab, mpi_check=mpicheck_arg)
            expt.setup_modules()

    assert expt.mpi_check is mpicheck_arg
    if expected_mpicheck:
        mock_check.assert_called_once_with(fake_paths, 'mpirun')
    else:
        mock_check.assert_not_called()

    for subdir in ['bin', 'input', 'archive', 'codebase']:
        assert((labdir / subdir).is_dir())
    


def make_config_files():
    """
    Create files required for test model
    """
    for file in CONFIG_FILES:
        make_random_file(ctrldir/file, 29)


def run_payu_setup(config=config_orig, create_inputs=False,
                   create_config_files=True, create_restarts=False, restartdir=None):
    """Helper function to write config.yaml files, make inputs,
    config files and run experiment setup"""
    # Setup files
    write_config(config)
    make_exe()
    if create_inputs:
        make_inputs()
    if create_restarts:
        make_restarts(restartdir=restartdir)
    if create_config_files:
        make_config_files()

    # Initialise a payu laboratory
    with cd(ctrldir):
        payu_init(None, None, str(labdir))

    # Run payu setup
    payu_setup(lab_path=str(labdir))


def test_setup_configuration_files():
    """Test model config_files are copied to work directory,
    and that any symlinks are followed"""
    # Create configuration files
    all_config_files = CONFIG_FILES + OPTIONAL_CONFIG_FILES
    for file in all_config_files:
        if file != INPUT_NML_FILENAME:
            make_random_file(ctrldir / file, 8)

    # For input.nml, create a file symlink in control directory
    input_nml_realpath = tmpdir / INPUT_NML_FILENAME
    input_nml_symlink = ctrldir / INPUT_NML_FILENAME
    make_random_file(input_nml_realpath, 8)
    input_nml_symlink.symlink_to(input_nml_realpath)
    assert input_nml_symlink.is_symlink()

    # Run payu setup
    run_payu_setup(create_inputs=True, create_config_files=False)

    # Check config files have been copied to work path
    for file in all_config_files + ['config.yaml']:
        filepath = workdir / file
        assert filepath.exists() and filepath.is_file()
        assert not filepath.is_symlink()
        assert filepath.read_bytes() == (ctrldir / file).read_bytes()


@pytest.mark.parametrize(
    "input_path, is_symlink, is_absolute",
    [
        (labdir / 'input' / 'lab_inputs', False, False),
        (ctrldir / 'ctrl_inputs', False, False),
        (tmpdir / 'symlinked_inputs', True, False),
        (tmpdir / 'tmp_inputs', False, True)
    ]
)
def test_setup_inputs(input_path, is_symlink, is_absolute):
    """Test inputs are symlinked to work directory,
    and added in input manifest"""
    # Make inputs
    input_path.mkdir(parents=True, exist_ok=True)
    for i in range(1, 4):
        make_random_file(input_path / f'input_00{i}.bin', 1000**2 + i)

    if is_symlink:
        # Create an input symlink in control directory
        (ctrldir / input_path.name).symlink_to(input_path)

    # Modify config to specify input path
    config = copy.deepcopy(config_orig)
    config['input'] = str(input_path) if is_absolute else input_path.name

    # Run payu setup
    run_payu_setup(config=config, create_config_files=True)

    input_manifest = get_manifests(ctrldir/'manifests')['input.yaml']
    for i in range(1, 4):
        filename = f'input_00{i}.bin'
        work_input = workdir / filename

        # Check file exists and file size is expected
        assert work_input.exists() and work_input.is_symlink()
        assert work_input.stat().st_size == 1000**2 + i

        # Check relative input path is added to manifest
        filepath = str(Path('work') / filename)
        assert filepath in input_manifest

        # Check manifest fullpath
        manifest_fullpath = input_manifest[filepath]['fullpath']
        assert manifest_fullpath == str(input_path / filename)

        # Check fullpath is a resolved path
        assert Path(manifest_fullpath).is_absolute()
        assert not Path(manifest_fullpath).is_symlink()


@pytest.mark.parametrize(
    "restart_path, is_absolute",
    [
        (labdir / 'restart' / 'my_restart', False),
        (ctrldir / 'ctrl_restart', False),
        (tmpdir / 'tmp_restart', True)
    ]
)
def test_setup_restart_paths(restart_path, is_absolute):
    """Test restart paths are created in work directory,
    and added to restart manifest"""
    # Modify config to specify restart path
    # If not is_absolute, use relative path to the control directory
    config = copy.deepcopy(config_orig)
    config['restart'] = str(restart_path) if is_absolute else os.path.relpath(restart_path, start=ctrldir)

    # Run payu setup
    run_payu_setup(config=config, create_inputs=True, create_config_files=True,
                   create_restarts=True, restartdir=restart_path)

    restart_manifest = get_manifests(ctrldir/'manifests')['restart.yaml']

    for i in range(1, 4):
        file_name = f'restart_00{i}.bin'

        # Check relative path is added to manifest
        filepath = str(Path('work') / file_name)
        assert filepath in restart_manifest

        # Check manifest fullpath
        manifest_fullpath = restart_manifest[filepath]['fullpath']
        assert manifest_fullpath == str(restart_path / file_name)

        # Check fullpath is a resolved path
        assert Path(manifest_fullpath).is_absolute()


def test_setup():
    """Test work directory and executable are setup as expected,
    and re-running setup requires a force=True"""
    run_payu_setup(create_inputs=True, create_config_files=True)

    assert workdir.is_symlink and workdir.is_dir()

    # Check executable symlink is in work directory
    bin_exe = labdir / 'bin' / config_orig['exe']
    work_exe = workdir / config_orig['exe']
    assert work_exe.exists() and work_exe.is_symlink()
    assert work_exe.resolve() == bin_exe.resolve()

    # Re-run setup - expect an error
    with pytest.raises(errors.PayuRuntimeError,
                       match="work path already exists"):
        payu_setup(lab_path=str(labdir), sweep=False, force=False)

    assert workdir.is_symlink and workdir.is_dir()


def test_sweep():
    """Test sweeping ephemeral work directory functions
    correctly"""
    run_payu_setup(create_inputs=True, create_config_files=True)

    assert workdir.is_symlink and workdir.is_dir()

    sweep_work()

    assert not workdir.exists()


@pytest.mark.parametrize(
    "current_version, min_version",
    [
        ("2.0.0", "1.0.0"),
        ("v0.11.2", "v0.11.1"),
        ("1.0.0", "1.0.0"),
        ("1.0.0+4.gabc1234", "1.0.0"),
        ("1.0.0+0.gxyz987.dirty", "1.0.0"),
        ("1.1.5", 1.1)
    ]
)
def test_check_payu_version_pass(current_version, min_version):
    # Mock the payu version
    with patch('payu.__version__', current_version):
        # Avoid running Experiment init method
        with patch.object(payu.experiment.Experiment, '__init__',
                          lambda x: None):
            expt = payu.experiment.Experiment()

            # Mock config.yaml
            expt.config = {
                "payu_minimum_version": min_version
            }
            expt.check_payu_version()


@pytest.mark.parametrize(
    "current_version, min_version",
    [
        ("1.0.0", "2.0.0"),
        ("v0.11", "v0.11.1"),
        ("1.0.0+4.gabc1234", "1.0.1"),
        ("1.0.0+0.gxyz987.dirty", "v1.2"),
    ]
)
def test_check_payu_version_fail(current_version, min_version):
    with patch('payu.__version__', current_version):
        with patch.object(payu.experiment.Experiment, '__init__',
                          lambda x: None):
            expt = payu.experiment.Experiment()

            expt.config = {
                "payu_minimum_version": min_version
            }

            with pytest.raises(errors.PayuConfigError):
                expt.check_payu_version()


@pytest.mark.parametrize(
    "current_version", ["1.0.0", "1.0.0+4.gabc1234"]
)
def test_check_payu_version_pass_with_no_minimum_version(current_version):
    with patch('payu.__version__', current_version):
        with patch.object(payu.experiment.Experiment, '__init__',
                          lambda x: None):
            expt = payu.experiment.Experiment()

            # Leave version out of config.yaml
            expt.config = {}

            # Check runs without an error
            expt.check_payu_version()


@pytest.mark.parametrize(
    "minimum_version", ["abcdefg", None]
)
def test_check_payu_version_configured_invalid_version(minimum_version):
    with patch('payu.__version__', "1.0.0"):
        with patch.object(payu.experiment.Experiment, '__init__',
                          lambda x: None):
            expt = payu.experiment.Experiment()

            expt.config = {
                "payu_minimum_version": minimum_version
            }

            with pytest.raises(errors.PayuConfigError):
                expt.check_payu_version()


# model.expt.runlog.enabled is used in code for writing runlog
# it can be set as runlog:true or runlog:enable:true in config.yaml
@pytest.mark.parametrize(
        "runlog, enabled", 
        [   
            (None, True), #default is True
            (True, True), 
            (False, False), 
            ({"enable":True}, True),
            ({"enable":False}, False)
         ]
)
@pytest.mark.filterwarnings("error")
def test_runlog_enable(runlog, enabled):
    config = copy.deepcopy(config_orig)
    if runlog == None:
        config.pop('runlog') #remove from config for default case
    else:
        config['runlog'] = runlog

    expt = init_experiment(config)
    model = expt.models[0]

    assert model.expt.runlog.enabled == enabled


@pytest.mark.parametrize(
    "runlog_off_flag, runlog_off_env, config_runlog, expected_enabled",
    [
        (True, None, True, False),
        (False, "True", True, False),
        (False, None, False, False),
        (False, None, True, True),
    ],
)
def test_runlog_off_flag(monkeypatch, runlog_off_flag, runlog_off_env, config_runlog, expected_enabled):
    """Test that --runlog-off disables runlog and overrides config.yaml."""
    config = copy.deepcopy(config_orig)
    config["runlog"] = config_runlog

    if runlog_off_env is None:
        monkeypatch.delenv("PAYU_RUNLOG_OFF", raising=False)
    else:
        monkeypatch.setenv("PAYU_RUNLOG_OFF", runlog_off_env)

    expt = init_experiment(config, runlog_off=runlog_off_flag)
    assert expt.runlog.enabled == expected_enabled


@pytest.mark.parametrize(
    "reproduce_flag, env_value, expected_reproduce",
    [
        (True, None, True),
        (False, None, False),
        (None, "True", True),
        (None, "False", False),
    ],
)
def test_reproduce_flag(monkeypatch, reproduce_flag, env_value, expected_reproduce):
    config = copy.deepcopy(config_orig)

    if env_value is None:
        monkeypatch.delenv("PAYU_REPRODUCE", raising=False)
    else:
        monkeypatch.setenv("PAYU_REPRODUCE", env_value)

    expt = init_experiment(config, reproduce=reproduce_flag)

    for value in expt.manifest.reproduce.values():
        assert value == expected_reproduce


@pytest.mark.parametrize(
    "config_reproduce",
    [
        ({"input": True, "exe": True, "restart": True}),
        ({"input": False, "exe": True, "restart": False}),
        ({"input": True, "exe": False, "restart": True}),
    ],
)
def test_no_reproduce_flag(monkeypatch, config_reproduce):
    """Test that manifest reproduce values are taken from config.yaml when -r is not provided."""
    config = copy.deepcopy(config_orig)
    config["manifest"]["reproduce"] = config_reproduce

    monkeypatch.delenv("PAYU_REPRODUCE", raising=False)
    expt = init_experiment(config)

    assert expt.manifest.reproduce == config_reproduce


@pytest.mark.parametrize(
    "repeat_flag, repeat_env, repeat_config, expected_repeat",
    [
        (True, None, False, True),  # CLI flag > environment variable > config.yaml
        (False, 'True', False, True),  
        (False, None, True, True),
        (False, None, False, False),
        (True, 'False', False, True),
    ]
)
def test_repeat_flag_priority(monkeypatch, repeat_flag, repeat_env, repeat_config, expected_repeat):
    """Test that the repeat flag follows the priority: CLI flag > environment variable > config.yaml"""
    config = copy.deepcopy(config_orig)
    config['repeat'] = repeat_config

    # Set up or clear the PAYU_REPEAT environment variable
    if repeat_env is None:
        monkeypatch.delenv('PAYU_REPEAT', raising=False)
    else:
        monkeypatch.setenv('PAYU_REPEAT', repeat_env)

    expt = init_experiment(config, repeat=repeat_flag)
    assert expt.repeat == expected_repeat


def test_check_restart_exists_repeat_true():
    """Test that an error is raised if repeat is True and restarts exist in the archive."""
    # Make an archive directory with a restart
    make_expt_archive_dir(type='restart', index=9)

    with pytest.raises(errors.PayuConfigError, match="Pre-existing restarts are found in the archive"):
        init_experiment(config_orig, repeat=True)


def test_check_restart_exists_repeat_false(monkeypatch):
    """Test that no error is raised if repeat is False and restarts exist in the archive."""
    # Make an archive directory with a restart
    make_expt_archive_dir(type='restart', index=9)

    # Set repeat:False in config.yaml
    config = copy.deepcopy(config_orig)
    config['repeat'] = False

    # Remove environment variable PAYU_REPEAT
    monkeypatch.delenv('PAYU_REPEAT', raising=False)

    init_experiment(config)


def test_set_prior_restart_path_no_restarts_in_archive():
    """Test that prior restart path is set to None if no restarts in archive."""
    expt = init_experiment(config_orig)
    assert expt.prior_restart_path is None


def test_set_prior_restart_path_with_restart_in_archive(tmp_path):
    """Test prior restart path is set to restart directory in archive"""
    # Create an external restart directory
    user_restart = tmp_path / "external_restart"
    user_restart.mkdir(parents=True, exist_ok=True)

    # Add restart to config
    config = copy.deepcopy(config_orig)
    config["restart"] = str(user_restart)

    # Make an archive directory with a restart
    make_expt_archive_dir(type='restart', index=9)

    expt = init_experiment(config)
    assert expt.prior_restart_path == os.path.join(expt.archive_path, 'restart009')


def test_set_prior_restart_with_non_zero_counter_and_no_restarts(monkeypatch):
    """Test set prior restart path warns if the prior restart
    is not found with a non-zero run counter"""
    monkeypatch.setenv('PAYU_CURRENT_RUN', '10')
    msg = (
        "No prior restart directory found in archive or "
        "specified in config.yaml"
    )
    with pytest.warns(UserWarning, match=msg):
        expt = init_experiment(config_orig)
    assert expt.prior_restart_path is None


def test_set_prior_restart_with_non_zero_counter_and_restart(tmp_path,
                                                             monkeypatch):
    """Test prior restart path is set to restart directory in config.yaml
    when PAYU_CURRENT_RUN is set to non-zero"""
    monkeypatch.setenv("PAYU_CURRENT_RUN", "10")

    # Create an external restart directory
    user_restart = tmp_path / 'restart009'
    user_restart.mkdir(parents=True, exist_ok=True)

    # Add restart to config
    config = copy.deepcopy(config_orig)
    config['restart'] = str(user_restart)
    msg = r'Starting run from restart directory \(in config.yaml\):*'
    with pytest.warns(UserWarning, match=msg):
        expt = init_experiment(config)
    assert expt.prior_restart_path == str(user_restart)

    # Test error is raised if restart directory does not exist
    user_restart.rmdir()

    error_msg = rf'No restart directory found at {user_restart}.*'
    with pytest.raises(errors.PayuConfigError, match=error_msg):
        expt = init_experiment(config)


def test_setup_timing():
    """Check timings are initialised and payu setup
    time is recorded"""
    make_exe()
    make_inputs()
    make_config_files()
    config = copy.deepcopy(config_orig)
    # Add setup userscript
    config['userscripts'] = {
        'setup': 'echo "Running setup userscript"'
    }

    # Initialize the experiment
    expt = init_experiment(config)
    # Test timings are initialized
    assert expt.timings is not None
    assert "payu_start_time" in expt.timings
    assert isinstance(expt.timings['payu_start_time'], datetime.datetime)
    assert len(expt.timings) == 1

    with cd(ctrldir):
        expt.setup()

    # Check setup method time has been recorded
    assert len(expt.timings) == 3
    assert 'payu_setup_duration_seconds' in expt.timings
    assert isinstance(expt.timings['payu_setup_duration_seconds'], float)
    assert 'setup_userscript_duration_seconds' in expt.timings
    assert isinstance(expt.timings['setup_userscript_duration_seconds'], float)


def test_setup_telemetry_file(tmp_path):
    """Check job file used for telemetry is created at setup"""
    make_exe()
    make_inputs()
    make_config_files()

    expt = init_experiment(config_orig)
    with cd(ctrldir):
        expt.job_file = tmp_path / 'job-id.json'
        # Run setup
        expt.setup()

    path = tmp_path / 'job-id.json'
    assert path.exists() and path.is_file()

    with open(path, 'r') as f:
        data = json.load(f)
    assert data['stage'] == 'setup'
    assert data['payu_current_run'] == 0

def test_null_userscripts():
    '''Test when userscripts is set to null in config.yaml'''
    config_orig_null = copy.deepcopy(config_orig)
    config_orig_null['userscripts'] = None
    expt = init_experiment(config_orig_null)
    assert expt.userscripts == {}


@patch('payu.git_utils.get_git_repository')
def test_setup_runlog_enabled_not_git(mock_git_repo):
    """ Test an error is raised if runlog is enabled but no git repository is found."""
    mock_git_repo.return_value = None

    config = copy.deepcopy(config_orig)
    config['runlog'] = True

    with pytest.raises(errors.PayuRuntimeError, match="Runlog is enabled, but current directory is not a git repository"):
        run_payu_setup(config=config, create_inputs = True, create_config_files=True)