import copy
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from access_nri_intake.source import builders as builders

import payu
from payu.subcommands import catalog_cmd
from test.common import cd
from test.common import tmpdir, ctrldir, labdir
from test.common import config as config_orig
from test.common import write_config, make_inputs

# Global config
config = copy.deepcopy(config_orig)

# Enable metadata
config.pop('metadata')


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

@pytest.fixture
def mock_catalog():
    with (
        patch("payu.subcommands.catalog_cmd.cli.set_env_vars", return_value={}),
        patch("payu.subcommands.catalog_cmd.Laboratory") as mock_lab,
        patch("payu.subcommands.catalog_cmd.Experiment") as mock_experiment,
        patch("payu.subcommands.catalog_cmd.record_run") as mock_record_run,
    ):
        mock_expt = mock_experiment.return_value

        mock_expt.timings = {}
        mock_expt.scheduler = "pbs"
        mock_expt.config = {}
        mock_expt.archive_path = "/tmp/archive"
        mock_expt.get_job_file.return_value = Path("/tmp/archive/catalog.json")

        yield mock_expt, mock_record_run

def setup_experiment(additional_config=None, model=None):
    """Helper function to initialize an experiment with a given config."""
    test_config = copy.deepcopy(config)
    if additional_config is not None:
        test_config.update(additional_config)
    if model is not None:
        test_config['model'] = model

    write_config(test_config)
    make_inputs()

    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab)
        return expt


def mock_make_intake_datastore(self):
    """Write a mock datastore description in the destination directory."""
    description = f"Intake-ESM datastores for experiment {self.expt.name} ({self.expt.metadata.uuid})"
    datastore_path = Path(self.expt.datastore_path)
    datastore_file = datastore_path / 'test_datastore.txt'
    with open(datastore_file, 'w') as f:
        f.write(description)

    
def check_intake_datastore_contents(datastore_path, expt_name, expt_uuid):
    """Check that the datastore file contains the expected description."""
    datastore_file = Path(datastore_path) / 'test_datastore.txt'
    with open(datastore_file, 'r') as f:
        content = f.read()
        expected_description = f"Intake-ESM datastores for experiment {expt_name} ({expt_uuid})"
        assert content == expected_description


@pytest.mark.parametrize("sync_config, datastore_in_sync", [
    # Create datastore in archive when sync is disabled
    (None, False),
    # Sync is enabled with a valid path, should create datastore in sync destination
    ({
        'sync': {
            'enable': True,
            'path': str(tmpdir / "sync_path"),
        }
    }, True),
    # Sync is enabled but no path is provided, should create datastore in archive
    ({
        'sync': {
            'enable': True,
            'base_path': None,
            'path': None,
        }
    }, False),
    # Sync is enabled with a remote URL, should create datastore in archive
    ({
        'sync': {
            "url": "test.domain",
            "user": "test-usr",
            "path": str(tmpdir / "sync_path"),
        }
    }, False),
    ({
            'sync': {
                "path": "server.domain:/path/on/remote",
            }
        }, False),
])
def test_expt_make_datastore(monkeypatch, sync_config, datastore_in_sync):
    """Test the make_datastore choose sync path when sync is enabled, 
    and choose archive path when sync is disabled or unconfigured."""
    expt = setup_experiment(sync_config)

    # Mock the model.make_intake_datastore method
    expt.model.make_intake_datastore = MagicMock(side_effect=lambda: mock_make_intake_datastore(expt.model))

    # Mock the remove_datastore function
    remove_datastore = MagicMock()
    monkeypatch.setattr(payu.experiment, 'remove_datastore', remove_datastore)

    expt.make_datastore()

    if datastore_in_sync:
        check_intake_datastore_contents(
            sync_config['sync']['path'], expt.name, expt.metadata.uuid)
    
        remove_datastore.assert_called_once_with(expt.archive_path)
    else:
        check_intake_datastore_contents(
            expt.archive_path, expt.name, expt.metadata.uuid)



def test_datastore_raises_error_for_unsupported_model():
    """Test that a NotImplementedError is raised for unsupported models."""
    expt = setup_experiment()

    with pytest.raises(NotImplementedError, match='Datastore generation is not implemented for this model.'):
        expt.make_datastore()


@pytest.mark.parametrize(
    "model_type, builder",
    [
        ('access', 
        builders.AccessEsm15Builder),
        ('access-esm1.6', 
         builders.AccessEsm16Builder),
        ('access-om2', 
        builders.AccessOm2Builder),
        ('mom6', 
         builders.Mom6Builder),
    ]
)
def test_datastore_generation_uses_correct_builder(
        monkeypatch, model_type, builder):
    """Test each supported model calls use_datastore with its builder."""
    expt = setup_experiment(model=model_type)
    use_datastore = MagicMock()
    from access_nri_intake import experiment
    monkeypatch.setattr(experiment, 'use_datastore', use_datastore)

    expt.make_datastore()

    use_datastore.assert_called_once_with(
        experiment_dir=expt.archive_path,
        description=(
            f'Intake-ESM datastores for experiment {expt.name} '
            f'({expt.metadata.uuid})'
        ),
        builder=builder,
        builder_kwargs={},
    )


def test_datastore_generation_skips_when_access_nri_intake_not_found(monkeypatch):
    """Test that a warning is issued and datastore generation is skipped when
    access_nri_intake is not found."""
    expt = setup_experiment(model='access-om2')

    def mock_import(name, *args, **kwargs):
        if name.startswith("access_nri_intake"):
            raise ImportError

    monkeypatch.setattr("builtins.__import__", mock_import)

    with pytest.warns(UserWarning, match="access_nri_intake not found, skip datastore generation."):
        expt.make_datastore()


@pytest.mark.parametrize(
    "exit_status",
    [0, 1]
)
def test_catalog_job_file_is_updated(exit_status, mock_catalog):
    """This tests the try::except::finally block in catalog_cmd.runscript 
    to ensure that the job file is updated no matter how make_datastore exists."""
    mock_expt, mock_record_run = mock_catalog

    run_args = {
        "init_run": False,
        "lab_path": "/tmp/lab",
        "dir_path": "/tmp",
        "model_type": "access-om2",
        "config_path": "/tmp/config.yaml",
    }

    if exit_status != 0:
        mock_expt.make_datastore.side_effect = NotImplementedError
        with pytest.raises(NotImplementedError):
            catalog_cmd.runscript(**run_args)
    else:
        catalog_cmd.runscript(**run_args)

    mock_expt.make_datastore.assert_called_once()

    # Assert that the job file called to is updated
    mock_expt.get_job_file.assert_called_once_with(type="catalog")
    mock_record_run.assert_called_once_with(
        timings=mock_expt.timings,
        scheduler=mock_expt.scheduler,
        status=exit_status,
        config=mock_expt.config,
        file_path=Path("/tmp/archive/catalog.json"),
        archive_path=Path("/tmp/archive"),
        type="catalog",
        stage="exited",
    )
