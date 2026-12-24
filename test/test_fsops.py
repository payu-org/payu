import json
import pytest
import os
import shutil
from pathlib import Path

# import payu packages
from payu.fsops import atomic_write_file, is_postarchive_enabled, movetree, list_sorted_archive_dirs, get_size, resolve_script_template
from payu.fsops import read_config, resolve_file_path_with_symlink, _migrate_collate_config

# import some common variables for testing
from .common import tmpdir, ctrldir, testdir, labdir, archive_dir, make_all_files, write_config

@pytest.fixture
def write_dir_with_size():
    """A fxiture to write files into designated directory with the specified sizes in bytes."""
    def _createdir(dir_path, file_sizes):
        dir_path.mkdir(parents=True, exist_ok=True)
        for size in file_sizes:
            file_path = dir_path / f"file_{size}.txt"
            with open(file_path, 'wb') as f:
                f.write(b'\0' * size)
    return _createdir

def scantree(path):
    """
    Recursively yield DirEntry objects for given directory.
    https://stackoverflow.com/a/33135143/4727812
    """
    for entry in os.scandir(path):
        if entry.is_dir(follow_symlinks=False):
            yield from scantree(entry.path)
        else:
            yield entry

def savetree(path):
    """
    Save a directory tree to a dict
    """
    result = {}
    for entry in scantree(path):
        result[entry.name] = (Path(entry.path).relative_to(path),
                              entry.stat().st_size)
    return(result)

def test_movetree():
    tmptwo = testdir / 'tmp2'
    try:
        shutil.rmtree(tmptwo)
    except FileNotFoundError:
        pass

    make_all_files()

    treeinfo = savetree(tmpdir)

    tmp_inode = tmpdir.stat().st_ino

    movetree(tmpdir, tmptwo)

    # Ensure src directory removed
    assert(not tmpdir.exists())

    # Ensure dst directory has new inode number
    assert(tmp_inode != tmptwo.stat().st_ino)

    # Ensure directory tree faithfully moved
    assert(treeinfo == savetree(tmptwo))

    # Move tmp2 back to tmp
    shutil.move(tmptwo, tmpdir)

def test_atomic_write_file_new_content():
    """Test that atomic_write_file write expected content into designated file
    and delete the temp file."""
    write_dir = tmpdir / "test_write_dir"
    orig_file = write_dir / "origin.json"
    content = {"key1": "value1", "key2": 123}
    # write original file
    write_dir.mkdir(parents=True, exist_ok=True)
    with orig_file.open("w") as f:
        json.dump(content, f)

    new_content = {"key1": "new_value", "key2": 456}
    atomic_write_file(orig_file, new_content)

    # assert correct content
    assert json.loads(orig_file.read_text()) == new_content

    # assert no other files exist in this directory (e.g. temp files)
    files_in_dir = list(write_dir.iterdir())
    assert len(files_in_dir) == 1
    assert files_in_dir[0] == orig_file

def sim_disrupt(*args, **kwargs):
        raise RuntimeError("Simulated disruption")

def test_atomic_write_file_disrupt_replace(monkeypatch):
    """Test that when atomic_write_file is disrupted during replace operation,
    the original file will not be corrupted/changed."""
    write_dir = tmpdir / "test_disrupt_replace_dir"
    orig_file = write_dir / "origin.json"
    content = {"key1": "value1", "key2": 123}

    # write original file
    write_dir.mkdir(parents=True, exist_ok=True)
    with orig_file.open("w") as f:
        json.dump(content, f)

    # simulate disruption by raising an exception during replacing
    new_content = {"key1": "new_value", "key2": 456}
    monkeypatch.setattr("payu.fsops.os.replace", sim_disrupt)
    with pytest.raises(RuntimeError):
        atomic_write_file(orig_file, new_content)

    # assert the original file is unchanged and not corrupted
    with open(orig_file, 'r') as f:
        content_after_error = json.load(f)
    assert content_after_error == content


def test_atomic_write_file_disrupt_dump(monkeypatch):
    """Test that when atomic_write_file is disrupted during writing tmp file,
    the original file will not be corrupted/changed."""
    write_dir = tmpdir / "test_disrupt_dump_dir"
    orig_file = write_dir / "origin.json"
    content = {"key1": "value1", "key2": 123}

    # write original file
    write_dir.mkdir(parents=True, exist_ok=True)
    with orig_file.open("w") as f:
        json.dump(content, f)

    # simulate disruption in writing tmp file
    new_content = {"key1": "new_value", "key2": 456}
    monkeypatch.setattr("payu.fsops.json.dump", sim_disrupt)
    with pytest.raises(RuntimeError):
        atomic_write_file(orig_file, new_content)

    # assert the original file is unchanged and not corrupted
    with open(orig_file, 'r') as f:
        content_after_error = json.load(f)
    assert content_after_error == content


def test_list_sorted_archive_dirs(setup_test_dir):
    """Test that list_sorted_archive_dirs correctly lists and sorts directory names."""
    # Create archive directories - mix of valid/invalid names
    archive_dirs = [
        'output000', 'output1001', 'output023', 'output404',
        'output', 'Output001', 'output44', # not valid output dir
        'Restart', 'restart2', 'restart', 'restart55', # not valid restart dir
        'restart102932', 'restart021', 'restart009', 'restart606'
    ]

    os.makedirs(archive_dir, exist_ok=True)
    for dir in archive_dirs:
        (archive_dir / dir).mkdir(parents=True)

    # Add some files
    (archive_dir / 'restart005').touch()
    (archive_dir / 'output005').touch()

    # Add a restart symlink
    archive_dir2 = labdir / 'archive2'
    source_path = archive_dir2 / 'restart999'
    source_path.mkdir(parents=True)
    (archive_dir / 'restart23042').symlink_to(source_path)

    # Test list output dirs and with string archive path
    outputs = list_sorted_archive_dirs(str(archive_dir), dir_type="output")
    assert outputs == ['output000', 'output023', 'output404', 'output1001']

    # Test list restarts
    restarts = list_sorted_archive_dirs(archive_dir, dir_type="restart")
    assert restarts == ['restart009', 'restart021', 'restart606',
                        'restart23042', 'restart102932']


@pytest.mark.parametrize("file_sizes", 
                         [[100, 200, 300]]
)
def test_get_size(setup_test_dir, write_dir_with_size, file_sizes):
    """Test that get_size correctly calculates the size of a directory and return it in GB."""
    # Create files with known sizes
    test_dir = tmpdir / "test_size_dir"
    write_dir_with_size(test_dir, file_sizes)

    # Create a subdirectory with additional files
    sub_dir = test_dir / "subdir"
    write_dir_with_size(sub_dir, file_sizes)

    # Create a symlink to an external file, should be ignored in size calculation
    symlink_dir = tmpdir / "test_symlink_dir"
    write_dir_with_size(symlink_dir, [2000])
    (test_dir / "symlink_to_dir").symlink_to(symlink_dir)

    # Assert the calculation gets an expected total size
    expected_size = sum(file_sizes) * 2 / 1024 **3 # Convert bytes to GB
    assert get_size(test_dir) == expected_size


CLI_TEMPLATE = "/path/to/cli-template.sh"
ENV_TEMPLATE = "/path/to/env-template.sh"
CONFIG_TEMPLATE = "config-template.sh"

@pytest.mark.parametrize(
    "cli_value, env_value, config, expected",
    [
        # CLI wins over everything
        (CLI_TEMPLATE, ENV_TEMPLATE, {"script_template": CONFIG_TEMPLATE}, CLI_TEMPLATE),
        (CLI_TEMPLATE, None, {"script_template": CONFIG_TEMPLATE}, CLI_TEMPLATE),
        (CLI_TEMPLATE, None, {}, CLI_TEMPLATE),
        # env var) wins over config
        (None, ENV_TEMPLATE, {"script_template": CONFIG_TEMPLATE}, ENV_TEMPLATE),
        (None, ENV_TEMPLATE, {}, ENV_TEMPLATE),
        # Config is used when there is no CLI value or env var
        (None, None, {"script_template": CONFIG_TEMPLATE}, CONFIG_TEMPLATE),
        # Nothing set: None, so the scheduler falls back to its default
        (None, None, {}, None),
        # Empty values are treated as unset
        ("", "", {"script_template": CONFIG_TEMPLATE}, CONFIG_TEMPLATE),
        (None, None, {"script_template": ""}, None),
    ],
)
def test_resolve_script_template(monkeypatch, cli_value, env_value, config, expected):
    """Template priority: CLI > PAYU_JOB_SCRIPT_TEMPLATE > config > None."""
    if env_value is None:
        monkeypatch.delenv("PAYU_JOB_SCRIPT_TEMPLATE", raising=False)
    else:
        monkeypatch.setenv("PAYU_JOB_SCRIPT_TEMPLATE", env_value)

    assert resolve_script_template(cli_value, config) == expected

@pytest.mark.parametrize(
    "modules, mpi_field, expected_modules",
    [
        (
            {"use": ["/g/data/vk83/modules"], "load": ["netcdf/4.9.2"]},
            {"modulepath": ["/g/data/vk83/prerelease/modules"], "module": "openmpi/4.1.4"},
            {
                "use": ["/g/data/vk83/modules", "/g/data/vk83/prerelease/modules"],
                "load": ["netcdf/4.9.2", "openmpi/4.1.4"],
            },
        ),
        (
            {"use": ["/g/data/vk83/modules"]},
            {"module": "openmpi/4.1.4"},
            {
                "use": ["/g/data/vk83/modules"],
                "load": ["openmpi/4.1.4"],
            },
        ),
        (
            {},
            {
                "modulepath": ["/g/data/vk83/modules"],
                "module": "openmpi/4.1.4",
            },
            {
                "use": ["/g/data/vk83/modules"],
                "load": ["openmpi/4.1.4"],
            },
        ),
    ],
)
def test_read_config_legacy_mpi(
    tmp_path, modules, mpi_field, expected_modules
):
    """Legacy modules and MPI configuration options are migrated."""
    config = {"modules": modules, "mpi": mpi_field}

    if not modules:
        config.pop("modules")

    write_config(config, tmp_path / "config.yaml")

    result = read_config(tmp_path / "config.yaml")

    assert result["modules"] == expected_modules
@pytest.mark.parametrize(
    "with_symlink, expected_path", 
    [
        (True, "archive/pbs_logs/double_gyre.o181113888"), 
        (False, str(archive_dir / "pbs_logs" / "double_gyre.o181113888"))
    ]
)
def test_resolve_file_path_with_symlink(setup_test_dir, with_symlink, expected_path):
    """Resolve a file path through the archive symlink."""
    archive_dir.mkdir()

    # create symlink in control path pointing to archive path
    if with_symlink:
        (ctrldir / "archive").symlink_to(archive_dir)

    file_path = archive_dir / "pbs_logs" / "double_gyre.o181113888"

    result = resolve_file_path_with_symlink(file_path, ctrldir)
    assert result == expected_path


def test_resolve_file_path_outside_symlink_target(setup_test_dir):
    """Return the original path if the file is outside the symlink target."""
    archive_dir.mkdir()
    (ctrldir / "archive").symlink_to(archive_dir)

    file_path = testdir / "other" / "pbs_logs" / "job.o12345"

    result = resolve_file_path_with_symlink(file_path, ctrldir)
    assert result == str(file_path)

COLLATE_MIGRATED_CONFIG = {
    "postarchive": {
        "walltime": "00:30:00",
        "ncpus": 2, 
        "queue": "express", 
        "mom": {"enable": True, 
                "exe": "mppnccombine"},
    }
}

@pytest.mark.parametrize(
    "pre_config",
    [
        # Collate config exists, postarchive config does not exist
        ({
            "collate": {"enable": True, 
                    "walltime": "00:30:00",
                    "ncpus": 2,
                    "queue": "express",
                    "exe": "mppnccombine"}
        }),

        # Collate config doesn't exist, postarchive config exists
        (COLLATE_MIGRATED_CONFIG),

        # Collate config is only 'true' and use collate_ prefix, postarchive doesn't exist
        ({
            "collate": True,
            "collate_walltime": "00:30:00",
            "collate_ncpus": 2,
            "collate_queue": "express",
            "collate_exe": "mppnccombine"
        }),
    ],
)
def test__migrate_collate_config(pre_config):
    """Test that the _migrate_collate_config function correctly migrates collate config to postarchive config."""
    
    assert _migrate_collate_config(pre_config) == COLLATE_MIGRATED_CONFIG["postarchive"]


def test__migrate_collate_config_skip_when_overlap():
    """Test that the _migrate_collate_config function skips migration a key 
    if it already exists in the postarchive config."""
    pre_config = {
        "collate": {"enable": True, 
                    "walltime": "01:00:00",
                    "queue": "copyq",
                    "exe": "mppnccombine-fast"},
        "postarchive": {"walltime": "00:30:00",
                        "ncpus": 2,
                        "queue": "express",
                        "mom": {"enable": True,
                                "exe": "mppnccombine"}
        }
    }

    with pytest.warns(UserWarning) as record:
        result = _migrate_collate_config(pre_config) 
    assert result == COLLATE_MIGRATED_CONFIG["postarchive"]
    assert "collate" not in pre_config

    messages = [str(w.message) for w in record]
    assert any("The collate options in config.yaml are deprecated." in msg for msg in messages)
    for key in ["walltime", "enable", "exe"]:
        assert any(f"Skip migrating collate option '{key}'" in msg for msg in messages)


@pytest.mark.parametrize(
    "config, enable_postarchive",
    [   
        # If nothing is configured in postarchive, should be disabled
        ({}, False),
        ({"postarchive": {}}, False),

        # If the top-level 'enable' is set, postarchive should follow that, disregardless of submodel settings
        ({"postarchive": {"enable": False}}, False),
        ({"postarchive": {"enable": False, "mom": {"enable": True}}}, False),
        ({"postarchive": {"enable": True}}, True),
        ({"postarchive": {"enable": True, "mom": {"enable": False}}}, True),
        ({"postarchive": {"enable": True, "mom": {"enable": True}}}, True),

        # Top-level is not set, but any model is enabled, postarchive should be enabled
        ({"postarchive": {"mom": {"enable": True}}}, True),
        ({"postarchive": {"mom": {"enable": False}, "cice5": {"enable": True}}}, True),

        # Top-level is not set, and all models are disabled, postarchive should be disabled
        ({"postarchive": {"mom": {"enable": False}}}, False),
        ({"postarchive": {"mom": {"enable": False}, "cice5": {"enable": False}}}, False),
    ],
)
def test_is_postarchive_enabled(config, enable_postarchive):
    """Test that is_postarchive_enabled correctly identifies if payu need to submit a postarchive job."""
    assert is_postarchive_enabled(config) == enable_postarchive