import os
import re

import pytest
from unittest.mock import patch

from payu.envmod import check_modulefile, check_for_mpirun, get_modules_and_paths, modules_and_paths_added_by_user_module
from payu.envmod import MPI_NOT_FOUND_HELP
import payu.errors as errors

MPI_DIR = '/apps/openmpi/5.0.8/bin'
MPI_DIR2 = '/apps/openmpi/4.1.5/bin'
MPI_PATH = os.path.join(MPI_DIR, 'mpirun')
MPI_PATH2 = os.path.join(MPI_DIR2, 'mpirun')

@pytest.fixture
def mock_shutil_which():
    """Patch shutil.which so 'mpirun' can be found in a specific directory."""
    def fake_which(cmd, path):
        if cmd == 'mpirun':
            if MPI_DIR in path:
                return MPI_PATH
            if MPI_DIR2 in path:
                return MPI_PATH2
        return None

    with patch('payu.envmod.shutil.which', side_effect=fake_which) as mock:
        yield mock

@patch('payu.envmod.run_module_cmd')
def test_check_modulefile_unique(mock_module_cmd):
    # Mock module avail command
    mock_module_cmd.return_value.stderr = """/path/to/modulefiles:
test-module/1.0.0
"""
    # Test runs without an error
    check_modulefile('test-module/1.0.0')


@patch('payu.envmod.run_module_cmd')
def test_check_modulefile_without_version(mock_module_cmd):
    # Mock module avail command
    mock_module_cmd.return_value.stderr = """/path/to/modulefiles:
test-module/1.0.0
test-module/2.0.0
test-module/3.0.1
"""

    # Expect an error raised
    with pytest.raises(errors.PayuConfigError) as exc_info:
        check_modulefile('test-module')
        exc_info.value.startswith(
            "There are multiple modules available for test-module"
        )

    # Mock module avail command use debug in name
    mock_module_cmd.return_value.stderr = """/path/to/modulefiles:
test-module/1.0.0
test-module/1.0.0-debug
"""

    # Expect an error raised
    with pytest.raises(errors.PayuConfigError) as exc_info:
        check_modulefile('test-module')
        exc_info.value.startswith(
            "There are multiple modules available for test-module"
        )


@patch('payu.envmod.run_module_cmd')
def test_check_modulefile_exact_match(mock_module_cmd):
    # Mock module avail command
    mock_module_cmd.return_value.stderr = """/path/to/modulefiles:
test-module/1.0.0
test-module/1.0.0-debug
"""

    # Test runs without an error
    check_modulefile('test-module/1.0.0')


@patch('payu.envmod.run_module_cmd')
def test_check_modulefile_exact_match_with_symbolic_version(mock_module_cmd):
    # Mock module avail command
    mock_module_cmd.return_value.stderr = """/path/to/modulefiles:
test-module/1.0.0(default)
test-module/1.0.0-debug
"""

    # Test runs without an error
    check_modulefile('test-module/1.0.0')

    # Rerun test with another symbolic version/alias other than default
    mock_module_cmd.return_value.stderr = """/path/to/modulefiles:
test-module/1.0.0(some_symbolic_name_or_alias)
test-module/1.0.0-debug
"""

    # Test runs without an error
    check_modulefile('test-module/1.0.0')


@patch('payu.envmod.run_module_cmd')
def test_check_modulefile_multiple_modules(mock_module_cmd):
    # Mock module avail command
    mock_module_cmd.return_value.stderr = """/path/to/modulefiles:
test-module/1.0.0
/another/module/path:
test-module/1.0.0
"""

    # Expect an error raised
    with pytest.raises(errors.PayuConfigError) as exc_info:
        check_modulefile('test-module/1.0.0')
        exc_info.value.startswith(
            "There are multiple modules available for test-module"
        )


@patch('payu.envmod.run_module_cmd')
def test_check_modulefile_no_modules_found(mock_module_cmd):
    # Mock module avail command
    mock_module_cmd.return_value.stderr = ""

    # Expect an error raised
    with pytest.raises(errors.PayuConfigError) as exc_info:
        check_modulefile('test-module/1.0.0')
        exc_info.value.startswith("Module is not found: test-module")

@pytest.mark.parametrize("env_path, user_added_paths, raise_error", 
[
    (['/server/env/path/'], set(['/test/path', MPI_DIR]), False),
    (['/server/env/path/'], set(['/test/path']), True),
    (['/server/env/path/', MPI_DIR], set(['/test/path']), False),
    (['/server/env/path/', MPI_DIR], set(['/test/path', MPI_DIR]), False),
])
def test_check_for_mpirun(monkeypatch, mock_shutil_which, 
                        env_path, user_added_paths, raise_error, capsys):
    """Test that check_for_mpirun returns an error when mpi dir is not found 
    in the search paths, which includes the PATH environment variable and user-added paths.
    """
    monkeypatch.setenv('PATH', os.pathsep.join(env_path))

    if raise_error:
        with pytest.raises(errors.PayuConfigError) as exc_info:
            check_for_mpirun(user_added_paths, 'mpirun')
        assert str(exc_info.value) == MPI_NOT_FOUND_HELP
    else:
        check_for_mpirun(user_added_paths, 'mpirun')
        captured = capsys.readouterr().out
        assert f'payu: Found mpirun executable at {MPI_PATH}.' in captured


def test_check_for_mpirun_multiple_paths(monkeypatch, mock_shutil_which, capsys):
    """Test that check_for_mpirun emits a warning when multiple mpirun paths are found."""
    monkeypatch.setenv('PATH', os.pathsep.join(['/server/env/path/', MPI_DIR2]))
    monkeypatch.setattr(os.path, 'realpath', lambda x: x)  # Mock os.path.realpath to return the input path

    expected_warning = f"Multiple mpirun executable found: {[MPI_PATH, MPI_PATH2]}. Using the first one found."
    with pytest.warns(UserWarning, match=re.escape(expected_warning)):
        check_for_mpirun(set(['/test/path', MPI_DIR]), 'mpirun')

    captured = capsys.readouterr().out
    assert f'payu: Found mpirun executable at {MPI_PATH}.' in captured


@patch('payu.envmod.subprocess.check_output')
def test_get_modules_and_paths_parses_output(mock_check_output):
    """Check that get_modules_and_paths correctly parses the output of $LOADEDMODULES and $PATH."""
    mock_check_output.return_value = (
        'pbs:openmpi/4.1.5\0/apps/openmpi/4.1.5/bin:/usr/bin\n'
    )

    modules, paths = get_modules_and_paths('module load openmpi/4.1.5')

    # Check that the command passed to subprocess.check_output is correct
    args, kwargs = mock_check_output.call_args
    bash_cmd = args[0]
    assert bash_cmd[:2] == ['/bin/bash', '-c']
    assert bash_cmd[2].startswith('module load openmpi/4.1.5 >/dev/null && ')
    assert 'printf' in bash_cmd[2]
    assert kwargs.get('text') is True

    # Check that the returned sets contain the expected modules and paths
    assert modules == {'pbs', 'openmpi/4.1.5'}
    assert paths == {'/apps/openmpi/4.1.5/bin', '/usr/bin'}


@patch('payu.envmod.subprocess.check_output')
def test_get_modules_and_paths_no_loaded_modules(mock_check_output):
    """An empty LOADEDMODULES gives an empty set in get_modules_and_paths."""
    mock_check_output.return_value = '\0/usr/bin:/bin'

    modules, paths = get_modules_and_paths('module purge')

    assert modules == set()
    assert paths == {'/usr/bin', '/bin'}


@patch('payu.envmod.get_modules_and_paths')
def test_modules_and_paths_added_returns_difference(mock_get_paths):
    """Check that modules_and_paths_added_by_user_module returns the difference between 
    the initial and final sets of modules and paths."""
    mock_get_paths.side_effect = [
        # Baseline after `module purge`
        ({'pbs'}, {'/usr/bin', '/bin'}),
        # After `module use` + `module load openmpi/4.1.5`
        ({'pbs', 'openmpi/4.1.5'},
         {'/usr/bin', '/bin', '/apps/openmpi/4.1.5/bin'}),
    ]

    added_modules, added_paths = modules_and_paths_added_by_user_module(
        ['/user/module/path'], 'openmpi/4.1.5')

    # Check that get_modules_and_paths was called twice: once for the baseline and once after loading the module
    assert mock_get_paths.call_count == 2
    assert mock_get_paths.call_args_list[0][0][0] == 'module purge'
    assert mock_get_paths.call_args_list[1][0][0] == (
        'module purge && '
        'module use /user/module/path && '
        'module load openmpi/4.1.5'
    )

    # Check that the returned sets contain only the newly added module and path
    assert added_modules == {'openmpi/4.1.5'}
    assert added_paths == {'/apps/openmpi/4.1.5/bin'}

