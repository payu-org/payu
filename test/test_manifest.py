import copy
import os
from pathlib import Path
import pytest
import shutil

import payu
import payu.models.test
import payu.errors as errors
from payu.manifest import Manifest, PayuManifest

from .common import cd, make_random_file, get_manifests
from .common import tmpdir, ctrldir, labdir, workdir
from .common import sweep_work, payu_init, payu_setup
from .common import config as config_orig
from .common import write_config
from .common import make_exe, make_inputs, make_restarts, make_all_files

verbose = True

config = copy.deepcopy(config_orig)

def make_config_files():
    """
    Create files required for test model
    """

    config_files = payu.models.test.config_files
    for file in config_files:
        make_random_file(ctrldir/file, 29)


def setup_module(module):
    """
    Put any test-wide setup code in here, e.g. creating test files
    """
    if verbose:
        print("setup_module      module:%s" % module.__name__)

    # Should be taken care of by teardown, in case remnants lying around
    try:
        shutil.rmtree(tmpdir)
    except FileNotFoundError:
        pass

    try:
        tmpdir.mkdir()
        labdir.mkdir()
        ctrldir.mkdir()
        make_all_files()
    except Exception as e:
        print(e)

    write_config(config)


def teardown_module(module):
    """
    Put any test-wide teardown code in here, e.g. removing test outputs
    """
    if verbose:
        print("teardown_module   module:%s" % module.__name__)

    try:
        # shutil.rmtree(tmpdir)
        print('removing tmp')
    except Exception as e:
        print(e)

# These are integration tests. They have an undesirable dependence on each
# other. It would be possible to make them independent, but then they'd
# be reproducing previous "tests", like init. So this design is deliberate
# but compromised. It means when running an error in one test can cascade
# and cause other tests to fail.
#
# Unfortunate but there you go.


def test_init():

    # Initialise a payu laboratory
    with cd(ctrldir):
        payu_init(None, None, str(labdir))

    # Check all the correct directories have been created
    for subdir in ['bin', 'input', 'archive', 'codebase']:
        assert((labdir / subdir).is_dir())


def test_setup():

    # Create some input and executable files
    make_inputs()
    make_exe()

    bindir = labdir / 'bin'
    exe = config['exe']

    make_config_files()

    # Run setup
    payu_setup(lab_path=str(labdir))

    assert(workdir.is_symlink())
    assert(workdir.is_dir())
    assert((workdir/exe).resolve() == (bindir/exe).resolve())
    workdirfull = workdir.resolve()

    config_files = payu.models.test.config_files

    for f in config_files + ['config.yaml']:
        assert((workdir/f).is_file())

    for i in range(1, 4):
        assert((workdir/'input_00{i}.bin'.format(i=i)).stat().st_size
               == 1000**2 + i)

    manifests = get_manifests(ctrldir/'manifests')
    for mfpath in manifests:
        assert((ctrldir/'manifests'/mfpath).is_file())

    # Check manifest in work directory is the same as control directory
    assert(manifests == get_manifests(workdir/'manifests'))

    # Sweep workdir and recreate
    sweep_work()

    assert(not workdir.is_dir())
    assert(not workdirfull.is_dir())

    payu_setup(lab_path=str(labdir))

    assert(manifests == get_manifests(workdir/'manifests'))


def test_setup_restartdir():

    restartdir = labdir / 'archive' / 'restarts'

    # Set a restart directory in config
    config['restart'] = str(restartdir)
    write_config(config)

    make_restarts()

    manifests = get_manifests(ctrldir/'manifests')
    payu_setup(lab_path=str(labdir))

    # Manifests should not match, as have added restarts
    assert(not manifests == get_manifests(ctrldir/'manifests'))


def test_exe_reproduce():

    # Set reproduce exe to True
    config['manifest']['reproduce']['exe'] = True
    write_config(config)
    manifests = get_manifests(ctrldir/'manifests')

    # Run setup with unchanged exe but reproduce exe set to True.
    # Should run without error
    payu_setup(lab_path=str(labdir))

    local_exe_path = list(manifests['exe.yaml'].keys())[0]

    assert(manifests == get_manifests(ctrldir/'manifests'))
    assert((ctrldir / local_exe_path).exists())
    assert(Path(manifests['exe.yaml'][local_exe_path]['fullpath']) ==
           (ctrldir / local_exe_path).resolve())

    bindir = labdir / 'bin'
    exe = config['exe']

    # Update the modification time of the executable, should run ok
    (bindir/exe).touch()

    # Run setup with changed exe
    payu_setup(lab_path=str(labdir))

    # Manifests will have changed as fasthash is altered
    assert(not manifests == get_manifests(ctrldir/'manifests'))

    # Reset manifests "truth"
    manifests = get_manifests(ctrldir/'manifests')

    # Recreate fake executable file
    make_exe()

    # Run setup again, which should raise an error due to changed executable
    with pytest.raises(errors.PayuRuntimeError, match = "Run cannot reproduce: manifest manifests/exe.yaml is not correct"):
        # Run setup with unchanged exe but reproduce exe set to True
        payu_setup(lab_path=str(labdir))

    # Change reproduce exe back to False
    config['manifest']['reproduce']['exe'] = False
    write_config(config)

    # Run setup with changed exe but reproduce exe set to False
    payu_setup(lab_path=str(labdir))

    # Check manifests have changed as expected
    assert(not manifests == get_manifests(ctrldir/'manifests'))

    # Create a separate executable file
    new_exe = "mock_exe_with_a_different_name"
    make_exe(new_exe)

    # Change exe path and back to exe reproduce true in config.yaml
    config['manifest']['reproduce']['exe'] = True
    config['exe'] = new_exe
    write_config(config)

    # Run setup again, which should raise an error due to changed executable
    with pytest.raises(errors.PayuRuntimeError, match = "Run cannot reproduce: manifest manifests/exe.yaml is not correct"):
        # Run setup with unchanged exe but reproduce exe set to True
        payu_setup(lab_path=str(labdir))


def test_input_reproduce():

    inputdir = labdir / 'input' / config['input']
    inputdir.mkdir(parents=True, exist_ok=True)

    # Set reproduce input to True
    config['manifest']['reproduce']['exe'] = False
    config['manifest']['reproduce']['input'] = True

    config['exe'] = config_orig['exe']
    write_config(config)
    manifests = get_manifests(ctrldir/'manifests')

    # Run setup with unchanged input reproduce input set to True
    # to make sure works with no changes
    payu_setup(lab_path=str(labdir))
    assert(manifests == get_manifests(ctrldir/'manifests'))

    # Delete input directory from config
    input = config['input']
    del(config['input'])
    write_config(config)

    # Expect setup to fail
    with pytest.raises(errors.PayuRuntimeError, match = "Run cannot reproduce: manifest manifests/input.yaml is not correct") as pytest_wrapped_e:
        payu_setup(lab_path=str(labdir))

    # Assert manifests have not changed
    assert(manifests == get_manifests(ctrldir/'manifests'))

    # Add input directory back into config
    config['input'] = input
    write_config(config)

    # Update modification times for input files
    for i in range(1, 4):
        (inputdir/'input_00{i}.bin'.format(i=i)).touch()

    # Run setup, should work as only fasthash will differ, code then
    # checks full hash and updates fasthash if fullhash matches
    payu_setup(lab_path=str(labdir))

    # Manifests should no longer match as fasthashes have been updated
    assert(not manifests == get_manifests(ctrldir/'manifests'))

    # Reset manifest "truth"
    manifests = get_manifests(ctrldir/'manifests')

    # Re-create input files
    make_inputs()

    # Run setup again, which should raise an error due to changed inputs
    with pytest.raises(errors.PayuRuntimeError, match = "Run cannot reproduce: manifest manifests/input.yaml is not correct"):
        payu_setup(lab_path=str(labdir))

    # Change reproduce input back to False
    config['manifest']['reproduce']['input'] = False
    write_config(config)

    # Run setup with changed inputs but reproduce input set to False
    payu_setup(lab_path=str(labdir))

    # Check manifests have changed as expected and input files
    # linked in work
    assert(not manifests == get_manifests(ctrldir/'manifests'))
    for i in range(1, 4):
        assert((workdir/'input_00{i}.bin'.format(i=i)).is_file())

    # Reset manifest "truth"
    manifests = get_manifests(ctrldir/'manifests')

    # Delete input manifest
    (ctrldir/'manifests'/'input.yaml').unlink()

    # Remove input from config
    del config['input']
    write_config(config)

    # Setup with no input dir and no manifest. Should work ok
    payu_setup(lab_path=str(labdir))

    # Check there are no linked inputs
    for i in range(1, 4):
        assert(not (workdir/'input_00{i}.bin'.format(i=i)).is_file())

    # Set input path back and recreate input manifest
    config['input'] = input
    write_config(config)
    payu_setup(lab_path=str(labdir))

    # Make a new input file
    (inputdir / 'newInputFile').touch()

    # Set reproduce to true
    config['manifest']['reproduce']['input'] = True
    write_config(config)

    # Run setup again, which should raise an error due to new input file
    with pytest.raises(errors.PayuRuntimeError, match = "Run cannot reproduce: manifest manifests/input.yaml is not correct") as pytest_wrapped_e:
        payu_setup(lab_path=str(labdir))

    # Set reproduce manifests back to False
    config['manifest']['reproduce']['input'] = False
    write_config(config)

    # Check setup runs without an error and new input is linked
    payu_setup(lab_path=str(labdir))
    assert (workdir / 'newInputFile').is_file()


def test_restart_reproduce():

    # Set reproduce restart to True
    config['manifest']['reproduce']['input'] = False
    config['manifest']['reproduce']['restart'] = True
    write_config(config)
    manifests = get_manifests(ctrldir/'manifests')

    # Run setup with unchanged restarts
    payu_setup(lab_path=str(labdir))
    assert(manifests == get_manifests(ctrldir/'manifests'))

    restartdir = labdir / 'archive' / 'restarts'
    # Change modification times on restarts
    for i in range(1, 4):
        (restartdir/'restart_00{i}.bin'.format(i=i)).touch()

    # Run setup with touched restarts, should work with modified
    # manifest
    payu_setup(lab_path=str(labdir))

    # Manifests should have changed
    assert(not manifests == get_manifests(ctrldir/'manifests'))

    # Reset manifest "truth"
    manifests = get_manifests(ctrldir/'manifests')

    # Modify restart files
    make_restarts()

    # Run setup again, which should raise an error due to changed restarts
    with pytest.raises(errors.PayuRuntimeError, match = "Run cannot reproduce: manifest manifests/restart.yaml is not correct"):
        payu_setup(lab_path=str(labdir))

    # Set reproduce restart to False
    config['manifest']['reproduce']['restart'] = False
    write_config(config)

    # Run setup with modified restarts reproduce set to False
    payu_setup(lab_path=str(labdir))

    # Manifests should have changed
    assert(not manifests == get_manifests(ctrldir/'manifests'))

    # Set reproduce restart to True
    config['manifest']['reproduce']['restart'] = True
    write_config(config)

    # Add a new restart file to restart directory
    make_restarts(['restart_005.bin'])

    # Run setup again, which should raise an error due to new restart file
    with pytest.raises(errors.PayuRuntimeError, match = "Run cannot reproduce: manifest manifests/restart.yaml is not correct"):
        payu_setup(lab_path=str(labdir))


def test_all_reproduce():

    # Remove reproduce options from config
    del(config['manifest']['reproduce'])
    write_config(config)

    # Run setup
    payu_setup(lab_path=str(labdir))

    manifests = get_manifests(ctrldir/'manifests')

    make_all_files()

    # Run setup with reproduce=True, which should raise an error as
    # all files changed
    with pytest.raises(errors.PayuRuntimeError, match = "Run cannot reproduce"):
        # Run setup with unchanged exe but reproduce exe set to True
        payu_setup(lab_path=str(labdir), reproduce=True)

    # Run setup
    payu_setup(lab_path=str(labdir))

    # Manifests should have changed
    assert(not manifests == get_manifests(ctrldir/'manifests'))


def test_get_all_previous_fullpaths():

    make_all_files()
    make_config_files()

    # Run setup
    payu_setup(lab_path=str(labdir))

    manifests = get_manifests(ctrldir/'manifests')

    sweep_work()

    with cd(ctrldir):
        manifest = Manifest(config={}, reproduce=False)
        manifest.load_manifests()
        files = manifest.get_all_previous_fullpaths()

    allfiles = []
    for mf in manifests:
        for f in manifests[mf]:
            allfiles.append(manifests[mf][f]['fullpath'])

    assert(set(files) == set(allfiles))


def test_get_hashes():

    make_all_files()
    make_config_files()

    # Run setup
    payu_setup(lab_path=str(labdir))

    manifests = get_manifests(ctrldir/'manifests')

    sweep_work()

    with cd(ctrldir):
        lab = payu.laboratory.Laboratory(lab_path=str(labdir))
        expt = payu.experiment.Experiment(lab, reproduce=False)
        expt.setup()
        hashes = expt.manifest.manifests['input'].get_hashes('md5')

    allhashes = []
    for f in manifests['input.yaml']:
        allhashes.append(manifests['input.yaml'][f]['hashes']['md5'])

    assert(set(hashes) == set(allhashes))


def test_set_hash():

    # Revert to original config
    config = copy.deepcopy(config_orig)
    write_config(config)

    make_all_files()
    make_config_files()

    # Run setup
    payu_setup(lab_path=str(labdir))

    manifests = get_manifests(ctrldir/'manifests')

    sweep_work()

    # Remove existing manifests. Don't support changing
    # hashes and retaining manifests
    shutil.rmtree(ctrldir/'manifests')

    # Change full hash from md5 to sha256
    config['manifest']['fullhash'] = 'sha256'
    write_config(config)

    # Run setup
    payu_setup(lab_path=str(labdir))

    assert(not manifests == get_manifests(ctrldir/'manifests'))

    manifests = get_manifests(ctrldir/'manifests')

    for mf in manifests:
        for f in manifests[mf]:
            assert(manifests[mf][f]['hashes']['sha256'])
            assert(len(manifests[mf][f]['hashes']['sha256']) == 64)

    sweep_work()

    # Remove existing manifests. Don't support changing
    # hashes and retaining manifests
    shutil.rmtree(ctrldir / 'manifests')

    # Change full hash from md5 to binhash
    config['manifest']['fullhash'] = 'binhash'
    write_config(config)

    # Run setup
    payu_setup(lab_path=str(labdir))

    manifests = get_manifests(ctrldir/'manifests')

    for mf in manifests:
        for f in manifests[mf]:
            assert(list(manifests[mf][f]['hashes'].keys()) == ['binhash'])

def test_hard_sweep():

    # Sweep workdir
    sweep_work(hard_sweep=True)

    # Check all the correct directories have been removed
    assert(not (labdir / 'archive' / 'ctrl').is_dir())
    assert(not (labdir / 'work' / 'ctrl').is_dir())

def test_path_full_match():
    """Test that path_full_match correctly identifies matches to ignore patterns"""

    from payu.manifest import path_full_match

    # Test with no ignore patterns, should return False for all files
    assert(path_full_match(tmpdir/'visible_file', []) == False)
    assert(path_full_match(tmpdir/'.hidden_file', []) == False)

    # Test with default pattern ['.*'], should match hidden file and directories
    assert(path_full_match(tmpdir/'.hidden_file', ['.*']) == True)
    assert(path_full_match(tmpdir/'visible_file', ['.*']) == False)
    assert(path_full_match(tmpdir/'.hidden_dir/visible_file', ['.*']) == True)
    assert(path_full_match(tmpdir/'test.nc', ['.*']) == False)
    
    # Test with custom pattern, should match files and directories with pattern but not those without
    assert(path_full_match(tmpdir/'pattern_test_004', ['pattern_*']) == True)
    assert(path_full_match(tmpdir/'test_002', ['pattern_*']) == False)
    assert(path_full_match(tmpdir/'pattern_dir/test_005', ['pattern_*']) == True)
    
    #Test with multiple patterns
    assert(path_full_match(tmpdir/'pattern_test_004', ['pattern_*', '.*']) == True)
    assert(path_full_match(tmpdir/'pattern_dir/test_005', ['pattern_*', '.*']) == True)
    assert(path_full_match(tmpdir/'.hidden_file', ['pattern_*', '.*']) == True)
    assert(path_full_match(tmpdir/'visible_file', ['pattern_*', '.*']) == False)
    assert(path_full_match(tmpdir/'pattern_dir/.hidden_file', ['pattern_*', '.*']) == True)
    

@pytest.fixture
def stale_check_setup(tmp_path, monkeypatch):
    """Manifest object with a previous input manifest listing one real file"""
    monkeypatch.chdir(tmp_path)
    manifest = Manifest(config={}, reproduce=False)

    # Create an input file whose hash will be stored in the previous manifest
    input_file1 = tmp_path / 'input1.bin'
    input_file2 = tmp_path / 'input2.bin'
    previous = manifest.previous_manifests['input']
    current = manifest.manifests['input']

    for f in [input_file1, input_file2]:
        f.write_text(f'input data {f.name}')
        previous.add_filepath(f.name, str(f), hashes=['binhash'])
        current.add_filepath(f.name, str(f), hashes=['binhash'])

    previous.add(filepaths=list(previous.data), hashfn='binhash', force=True)
    current.add(filepaths=list(current.data), hashfn='binhash', force=True)
    previous.dump()

    return manifest, previous, input_file1

def test_check_previous_manifests_stale_up_to_date(stale_check_setup):
    """When the manifest file is created after all files listed inside, 
    check_previous_manifests_stale should return False"""
    manifest, _, _ = stale_check_setup

    assert manifest.check_previous_manifests_stale('input') is False

def test_check_previous_manifests_stale_reproduce_true(stale_check_setup):
    """When the reproduce flag is set to True, check_previous_manifests_stale should return True"""
    manifest, _, _ = stale_check_setup
    manifest.reproduce['input'] = True

    assert manifest.check_previous_manifests_stale('input') is True


def test_check_previous_manifests_stale_empty_manifest(stale_check_setup):
    """When the previous manifest is empty, check_previous_manifests_stale should return True"""
    manifest, _, _ = stale_check_setup
    # Restart is empty, so should be stale
    assert manifest.check_previous_manifests_stale('restart') is True


@pytest.mark.parametrize("missing_file_scenario", ["missing_previous_manifest", "missing_input_file"])
def test_check_previous_manifests_stale_file_missing(stale_check_setup, missing_file_scenario):
    """When a file listed in the previous manifest is missing, 
    or the manifest file itself is missing,
    check_previous_manifests_stale should return True"""
    manifest, previous, input_file1 = stale_check_setup
    if missing_file_scenario == "missing_input_file":
        os.remove(input_file1)
    else:
        os.remove(previous.path)

    assert manifest.check_previous_manifests_stale('input') is True


def test_check_previous_manifests_stale_file_newer(stale_check_setup):
    """When the file listed inside is newer than the manifest file itself,
    check_previous_manifests_stale should return True"""
    manifest, previous, input_file1 = stale_check_setup

    # I magically make the input file 1 newer than the manifest input file.
    manifest_modified_time = os.path.getmtime(previous.path)
    os.utime(input_file1, (manifest_modified_time + 10, manifest_modified_time + 10))

    assert manifest.check_previous_manifests_stale('input') is True


@pytest.mark.parametrize("data_mismatch_scenario", ["file_added", "file_removed"])
def test_check_previous_manifests_stale_data_mismatch(stale_check_setup, data_mismatch_scenario, tmp_path):
    """When a file is removed/added into the file list, check_previous_manifests_stale should return True"""
    manifest, _, input_file1 = stale_check_setup

    if data_mismatch_scenario == "file_added":
        # Add a new file to the current manifest
        input_file3 = tmp_path / 'input3.bin'
        input_file3.write_text('input data input3.bin')
        manifest.manifests['input'].add_filepath(input_file3.name, str(input_file3), hashes=['binhash'])
    else:
        # Remove a file from the current manifest
        manifest.manifests['input'].data.pop(input_file1.name, None)

    assert manifest.check_previous_manifests_stale('input') is True