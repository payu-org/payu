"""Driver interface to the FMS model framework.

:copyright: Copyright 2011 Marshall Ward, see AUTHORS for details
:license: Apache License, Version 2.0, see LICENSE for details
"""
from __future__ import print_function

from collections import defaultdict
from pathlib import Path
import multiprocessing
import os
import resource as res
import shlex
import shutil
import subprocess as sp
import sys
from itertools import count
import fnmatch
import re
import warnings
import logging

from yamanifest.hashing import hash

from payu.models.model import Model
from payu import envmod
from payu.fsops import required_libs
from payu.manifest import full_hashes
import payu.errors as errors
from payu.metadata import RESTART_METADATA_FILENAME, RESTART_METADATA_YAML

# Only need one hashfn in the list of full_hashes to calculate the collate mapping.
full_hashes = full_hashes[0]

logger = logging.getLogger(__name__)

# There is a limit on the number of command line arguments in a forked
# MPI process. This applies only to mppnccombine-fast. The limit is higher
# than this, but mppnccombine-fast is very slow with large numbers of files
MPI_FORK_MAX_FILE_LIMIT = 1000


def cmdthread(cmd, cwd):
    # This is run in a thread, so the GIL of python makes it sensible to
    # capture the output from each process and print it out at the end so
    # it doesn't get scrambled when collates are run in parallel
    output = ''
    returncode = None
    try:
        output = sp.check_output(shlex.split(cmd), cwd=cwd, stderr=sp.STDOUT)
    except sp.CalledProcessError as e:
        output = e.output
        returncode = e.returncode
    return returncode, output


def get_uncollated_files(dir):

    if not os.path.isdir(dir):
        return []

    # Generate collated file list and identify the first tile
    tile_fnames = [f for f in Path(dir).glob('*.nc.*')
                   if f.suffixes[-2] == '.nc' and
                   f.suffixes[-1][1:].isdigit()]

    # Sort numerically according to the number in the suffix and strip off
    # path information
    return [f.name for f
            in sorted(tile_fnames, key=lambda e: int(e.suffixes[-1][1:]))]


def get_avail_collate_flags(mppnc_path):
    """
    Returns a set of the available mppnccombine flags parsed from the help string

    Parameters
    ----------
    mppnc_path: The mppnccombine executable path
    """
    try:
        collate_help = sp.run([mppnc_path, '-h'], stdout=sp.PIPE, text=True)
    except Exception as e:
        raise RuntimeError(f"Failed to run '{mppnc_path} -h' to detemine available flags") from e

    return set(re.findall(r"\B-[A-Za-z0-9]+\b", collate_help.stdout))


def get_restart_uncollated_hashes(mnc_tiles, model):
    """
    Map future collated restart files to the full hashes of each uncollated tile.
    
    Parameters
    ----------
    mnc_tiles: A dictionary structured as:
               {restart_path: {collated_filename: [list_of_tile_filenames]}}
    model: The payu model class

    Returns
    -------
        A dictionary structured as:
        {
            "restartXXX": {
                "/path/to/restartN/model-component/collated_filename_1": ["full_hash_tile_1a", "full_hash_tile_1b", ...],
                "/path/to/restartN/model-component/collated_filename_2": ["full_hash_tile_2a", "full_hash_tile_2b", ...],
                ...
            },
        }
    """
    uncollate_hashes = {}

    for path, file_dict in mnc_tiles.items():
        # Get the relative path from the archive dir to the targeted restart dir
        # Support both flat (restart001/) and nested (restart001/ocean/) layouts.
        rel_path = os.path.relpath(os.path.realpath(path), start=model.expt.archive_path)
        base_directory = rel_path.split(os.sep, 1)[0]

        # Only consider base_directory that matches the restart directory pattern, e.g., restart001
        if re.match(r'^restart\d+$', base_directory):
            uncollate_hashes[base_directory] = {}

            # calculate full hashes of all tiles
            for nc_fname, tiles in file_dict.items():
                uncollate_hashes[base_directory][os.path.join(path, nc_fname)] = [
                    hash(os.path.join(path, tile), hashfn=full_hashes) for tile in tiles
                ]

    return uncollate_hashes

def restart_mapping_log(uncollate_hashes_dict):
    """ Return a dictionary of collate mapping.
    Example mapping_collate_dict structure:
    {   
        "restart001": {
            "full_hash_collated_filename_1": ["full_hash_tile_1a", "full_hash_tile_1b", ...],
            "full_hash_collated_filename_2": ["full_hash_tile_2a", "full_hash_tile_2b", ...],
            ...
        }
    }
    """
    mapping_collate_dict = {}

    for restart_dir, uncollate_hashes in uncollate_hashes_dict.items():
        mapping_collate_dict[restart_dir] = {}

        for nc_fpath, tile_hashes in uncollate_hashes.items():
            # calculate full hash of the final collated file
            collate_hash = hash(nc_fpath, hashfn=full_hashes)

            # match the collated file hash with the list of uncollated tile hashes
            mapping_collate_dict[restart_dir][collate_hash] = tile_hashes

    return mapping_collate_dict

def fms_collate(model):
    """
    Collate model output using mppnccombine. This is broken out of the Fms class so that it can
    be used by other models

    Parameters
    ----------
    model: :py:class:`~payu.models.model`
        The payu model class or child thereof
    """
    
    # Set the stacksize to be unlimited
    res.setrlimit(res.RLIMIT_STACK, (res.RLIM_INFINITY, res.RLIM_INFINITY))

    if 'collate' in model.expt.config:
        collate_config = model.expt.config.get('collate', {})
        cpucount = int(collate_config.get('ncpus',
                    multiprocessing.cpu_count()))
    else:
        collate_config = model.expt.config.get('postarchive', {}).get('mom', {})
        cpucount = int(model.expt.config.get('postarchive', {}).get('ncpus',
                    multiprocessing.cpu_count()))

    # The mpi flag implies using mppnccombine-fast
    mpi = collate_config.get('mpi', False)

    if mpi:
        # Load mpi modules for collation
        model.expt.load_modules()
        default_exe = 'mppnccombine-fast'
    else:
        default_exe = 'mppnccombine'

    # Locate the FMS collation tool
    # Check config for collate executable
    mppnc_path = collate_config.get('exe')
    if mppnc_path is None:
        for f in os.listdir(model.expt.lab.bin_path):
            if f == default_exe:
                mppnc_path = os.path.join(model.expt.lab.bin_path, f)
                break
    else:
        mppnc_path = model.expand_executable_path(mppnc_path)

    if not mppnc_path:
        raise FileNotFoundError('No mppnccombine program found')

    # Check config for collate command line options
    collate_flags = collate_config.get('flags')
    if collate_flags is None:
        if mpi:
            collate_flags = '-r'
        else:
            collate_flags = '-n4 -m -r'

            # Unfortunately there are two versions of mppnccombine floating around that support
            # different flags:
            # 1. https://github.com/ACCESS-NRI/MOM5/tree/master/src/postprocessing/mppnccombine
            # 2. https://github.com/NOAA-GFDL/FRE-NCtools/tree/main/src/mpp-nccombine
            # Here we parse the available flags from the help string to determine which version
            # we are using and set the compression flag accordingly
            avail_collate_flags = get_avail_collate_flags(mppnc_path)
            
            if "-z" in avail_collate_flags:
                # Legacy mppnccombine uses -z to turn on compression
                # Default deflate level is 5
                collate_flags += " -z"
            elif "-d" in avail_collate_flags:
                # Set deflate level to 5
                collate_flags += " -d 5"
            else:
                warnings.warn("No compression flag set for mppnccombine")

    if mpi:
        # The output file is the first argument after the flags
        # and mppnccombine-fast uses an explicit -o flag to specify
        # the output
        collate_flags = " ".join([collate_flags, '-o'])
        envmod.lib_update(required_libs(mppnc_path), 'libmpi.so')
        # List all loaded environment modules
        envmod.module("list")

    # Import list of collated files to ignore
    collate_ignore = collate_config.get('ignore')
    if collate_ignore is None:
        collate_ignore = []
    elif type(collate_ignore) != list:
        collate_ignore = [collate_ignore]

    # Generate collated file list and identify the first tile
    tile_fnames = {}
    fnames = get_uncollated_files(model.output_path)
    tile_fnames[model.output_path] = fnames

    print(tile_fnames)

    if (collate_config.get('restart', False) and
            model.prior_restart_path is not None):
        # Add uncollated restart files
        fnames = get_uncollated_files(model.prior_restart_path)
        tile_fnames[model.prior_restart_path] = fnames

    # mnc_tiles = defaultdict(list)
    mnc_tiles = defaultdict(defaultdict(list).copy)
    for t_dir in tile_fnames:
        for t_fname in tile_fnames[t_dir]:
            t_base, t_ext = os.path.splitext(t_fname)
            t_ext = t_ext.lstrip('.')

            # Skip any files listed in the ignore list
            if t_base in collate_ignore:
                continue

            mnc_tiles[t_dir][t_base].append(t_fname)

    # print(mnc_tiles)

    # generate a dictionary of full hashes for uncollated tile files
    uncollate_hashes_dict = get_restart_uncollated_hashes(mnc_tiles, model)

    if mpi and collate_config.get('glob', True):
        for t_dir, file_dict in mnc_tiles.items():
            for t_base, tiles in file_dict.items():
                globstr = f"{t_base}.*"

                # Try an equivalent glob and check the same files are returned
                mnc_glob = fnmatch.filter(os.listdir(t_dir), globstr)

                if sorted(tiles) == sorted(mnc_glob):
                    file_dict[t_base] = [globstr, ]
                    logger.debug("Using glob pattern %s for collating %s", globstr, t_base)
                else:
                    warnings.warn(
                        f"Cannot use globstr {globstr} to collate {t_base}. "
                        "Falling back to listing tiles individually."
                    )
                    if len(tiles) > MPI_FORK_MAX_FILE_LIMIT:
                        warnings.warn(f"Large number of tiles: {len(tiles)}")
                        warnings.warn("Collation will be slow and may fail")


    if mpi:
        # Default to one for mpi
        nprocesses = int(collate_config.get('threads', 1))
    else:
        nprocesses = int(collate_config.get('threads', cpucount))

    ncpusperprocess = int(cpucount/nprocesses)

    if ncpusperprocess == 1 and mpi:
        print("Warning: running collate with mpirun on a single processor")

    pool = multiprocessing.Pool(processes=nprocesses)

    # Collate each tileset into a single file
    results = []
    codes = []
    outputs = []
    for output_path in mnc_tiles:
        for nc_fname in mnc_tiles[output_path]:
            nc_path = os.path.join(output_path, nc_fname)

            # Remove the collated file if it already exists, since it is
            # probably from a failed collation attempt
            # TODO: Validate this somehow : issue #820
            if os.path.isfile(nc_path):
                os.remove(nc_path)

            cmd = ' '.join([mppnc_path, collate_flags, nc_fname,
                            ' '.join(mnc_tiles[output_path][nc_fname])])
            if mpi:
                cmd = "mpirun -n {} {}".format(ncpusperprocess, cmd)

            print(cmd)
            results.append(
                pool.apply_async(cmdthread, args=(cmd, output_path)))

    pool.close()
    pool.join()

    for result in results:
        rc, op = result.get()
        codes.append(rc)
        outputs.append(op)

    if any(rc is not None for rc in codes):
        for p, rc, op in zip(count(), codes, outputs):
            if rc is not None:
                error_msg = op.decode()
                raise errors.PayuRuntimeError(
                    f'Thread {p} crashed with error code '
                    f'{rc}\n'
                    f'Error message: {error_msg}'
                )

    # Get full hash for collated files and write collate mapping into job file
    mapping_collate_dict = restart_mapping_log(uncollate_hashes_dict)

    # Update metadata after successful collation.
    for tiled_dir in mnc_tiles:
        metadata_path = Path(tiled_dir) / RESTART_METADATA_FILENAME
        if not metadata_path.is_file():
            continue

        metadata = RESTART_METADATA_YAML.load(metadata_path)

        if metadata and "mom6_restart" in metadata:
            tiled = bool(get_uncollated_files(tiled_dir))
            metadata["mom6_restart"]["representation"] = "tiled" if tiled else "collated"
            RESTART_METADATA_YAML.dump(metadata, metadata_path)

    return mapping_collate_dict

class Fms(Model):

    def __init__(self, expt, name, config):
        
        # payu initialisation
        super().__init__(expt, name, config)

    def set_model_pathnames(self):

        super().set_model_pathnames()

        # Define local FMS directories
        self.work_restart_path = os.path.join(self.work_path, 'RESTART')
        self.work_input_path = os.path.join(self.work_path, 'INPUT')
        self.work_init_path = self.work_input_path

    def archive(self, **kwargs):
        super().archive()

        # Remove the 'INPUT' path
        shutil.rmtree(self.work_input_path, ignore_errors=True)

        # Archive restart files before processing model output
        if os.path.isdir(self.restart_path):
            os.rmdir(self.restart_path)

        shutil.move(self.work_restart_path, self.restart_path)

    def postarchive(self, pa_config):
        mapping_collate_dict = fms_collate(self)
        return mapping_collate_dict
