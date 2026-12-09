"""payu.manifest
   ===============

   Provides an manifest class to store manifest data, which uses a
   subclassed yamanifest PayuManifest class

   :copyright: Copyright 2019 Aidan Heerdegen, see AUTHORS for details.
   :license: Apache License, Version 2.0, see LICENSE for details.
"""
from __future__ import print_function, absolute_import

# External
import os
import sys
import shutil
import stat
from pathlib import Path

from yamanifest.manifest import Manifest as YaManifest

from payu.fsops import make_symlink

# Internal
import payu.errors as errors


# fast_hashes = ['nchash','binhash']
fast_hashes = ['binhash']
full_hashes = ['md5']
all_hashes = fast_hashes + full_hashes

def path_full_match(fullpath, ignore_patterns):
    """
    Iteratively check if ignore patterns match filepath. If any pattern matches, return True.
    """
    for pattern in ignore_patterns:
        # Check each part of the filepath against the pattern
        for p in Path(fullpath).parts:  
            if Path(p).match(pattern):
                return True
    return False

class PayuManifest(YaManifest):
    """
    A manifest object sub-classed from yamanifest object with some payu
    specific additions and enhancements.
    """
    def __init__(self, path,
                 ignore=None,
                 fast_hashes=fast_hashes,
                 full_hashes=full_hashes,
                 **kwargs):

        super(PayuManifest, self).__init__(path=path,
                                           hashes=fast_hashes+full_hashes,
                                           **kwargs)
        self.fast_hashes = fast_hashes
        self.full_hashes = full_hashes

        self.ignore = ignore

    def calculate_fast(self, previous_manifest):
        """
        Calculate hash value for all filepaths using a fast hash function and
        fall back to slower full hash functions if fast hashes fail to agree,
        with the pre-existing manifest
        """
        # Calculate all fast hashes
        self.add(
            filepaths=self.data.keys(),
            hashfn=self.fast_hashes,
            force=True,
            fullpaths=[self.fullpath(fpath) for fpath
                       in list(self.data.keys())]
        )

        # If fast hashes from previous manifest match, use previous full hashes
        # to avoid re-calculating slow hashes
        self.update_matching_hashes(other=previous_manifest)

        # Search for new files and files with changed fast hashes
        changed_filepaths = set()
        for filepath in self.data.keys():
            for hash in self.data[filepath]['hashes'].values():
                if hash is None:
                    changed_filepaths.add(filepath)

        # Calculate full hashes for these changed filepaths
        if len(changed_filepaths) > 0:
            self.add(
                filepaths=list(changed_filepaths),
                hashfn=self.full_hashes,
                force=True,
                fullpaths=[self.fullpath(fpath) for fpath
                           in list(changed_filepaths)]
            )

    def check_reproduce(self, previous_manifest):
        """
        Compare full hashes with previous manifest
        """
        # Use paths in both manifests to pick up new and missing files
        all_filepaths = set(self.data.keys()).union(
            previous_manifest.data.keys()
        )
        differences = []
        for filepath in all_filepaths:
            for hashfn in self.full_hashes:
                hash = self.get(filepath, hashfn)
                previous_hash = previous_manifest.get(filepath, hashfn)

                if hash is None:
                    differences.append(
                        f"  {filepath}: Missing file (file not in " +
                        "calculated manifest)"
                    )
                elif previous_hash is None:
                    differences.append(
                        f"  {filepath}: New file (file not in stored manifest)"
                    )
                elif hash != previous_hash:
                    differences.append(
                        f"  {filepath}: {hashfn}: {previous_hash} != {hash}"
                    )

        if len(differences) != 0:
            diff_text = '\n'.join(str(row) for row in differences)
            raise errors.PayuRuntimeError(
                f'Run cannot reproduce: manifest {self.path} is not correct.\n'
                'Manifest path: stored hash != calculated hash\n'
                f'{diff_text}\n')
                

    def add_filepath(self, filepath, fullpath, hashes, copy=False):
        """
        Bespoke function to add filepath & fullpath to manifest
        object without hashing. Can defer hashing until all files are
        added. Hashing all at once is much faster as overhead for
        threading is spread over all files
        """

        # Ignore directories
        if os.path.isdir(fullpath):
            return False

        # Iteratively check if ignore patterns match any part in fullpath
        if path_full_match(fullpath, self.ignore):
            return False

        if filepath not in self.data:
            self.data[filepath] = {}

        self.data[filepath]['fullpath'] = fullpath
        if 'hashes' not in self.data[filepath]:
            self.data[filepath]['hashes'] = {hash: None for hash in hashes}

        if copy:
            self.data[filepath]['copy'] = copy

        return True

    def add_fast(self, filepath, hashfn=None, force=False):
        """
        Bespoke function to add filepaths but set shortcircuit to True, which
        means only the first calculable hash will be stored. In this way only
        one "fast" hashing function need be called for each filepath.
        """
        if hashfn is None:
            hashfn = self.fast_hashes
        self.add(filepath, hashfn, force, shortcircuit=True)

    def copy_file(self, filepath):
        """
        Returns flag which says to copy rather than link a file.
        """
        copy_file = False
        try:
            copy_file = self.data[filepath]['copy']
        except KeyError:
            return False
        return copy_file

    def make_link(self, filepath):
        """
        Payu integration function for creating symlinks in work directories
        which point back to the original file.
        """
        if not os.path.exists(self.fullpath(filepath)):
            raise FileNotFoundError(
                "Unable to create symlink in work directory. "
                f"File not found: {self.fullpath(filepath)}"
            )
        else:
            try:
                destdir = os.path.dirname(filepath)
                # Make destination directory if not already exists
                # Necessary because sometimes this is called before
                # individual model setup
                if not os.path.exists(destdir):
                    os.makedirs(destdir)
                if self.copy_file(filepath):
                    shutil.copy(self.fullpath(filepath), filepath)
                    perm = (stat.S_IRUSR | stat.S_IRGRP
                            | stat.S_IROTH | stat.S_IWUSR)
                    os.chmod(filepath, perm)
                else:
                    make_symlink(self.fullpath(filepath), filepath)
            except Exception as e:
                action = 'copying' if self.copy_file else 'linking'
                raise errors.PayuRuntimeError(
                    f'Error {action} original file: {self.fullpath(filepath)} '
                    f'to work directory: {filepath} \n'
                    'Error: {e}'
                ) from e

    def copy(self, path):
        """
        Copy myself to another location
        """
        shutil.copy(self.path, path)

    def get_fullpaths(self):
        files = []
        for filepath in list(self):
            files.append(self.fullpath(filepath))
        return files

    def get_hashes(self, hashfn):
        hashes = []
        for filepath in self:
            hashes.append(self.get(filepath, hashfn))
        return hashes


class Manifest(object):
    """
    A Manifest class which stores all manifests for file tracking and
    methods to operate on them
    """

    def __init__(self, config, reproduce):

        # Manifest control configuration
        self.manifest_config = config

        # Not currently supporting specifying hash functions
        self.fast_hashes = self.manifest_config.get('fasthash', fast_hashes)
        self.full_hashes = self.manifest_config.get('fullhash', full_hashes)

        if type(self.fast_hashes) is str:
            self.fast_hashes = [self.fast_hashes, ]
        if type(self.full_hashes) is str:
            self.full_hashes = [self.full_hashes, ]

        self.ignore = self.manifest_config.get('ignore', ['.*'])
        if isinstance(self.ignore, str):
            self.ignore = [self.ignore]

        # Warn if ignore patterns are set to None
        # And set to default patterns
        if self.ignore is None:
            self.ignore = ['.*']
            print("Warning: Manifest `ignore` pattern is set to NULL. \n"
                  "Using default ignore pattern to ignore hidden files.\n")
        
        # Warn if ignore patterns are empty lists
        if len(self.ignore) == 0:
            print("Warning: Manifest `ignore` pattern is set to an empty list. \n"
                  "All files (including hidden files) will be included!!!\n")

        # Initialise manifests and reproduce flags
        self.manifests = {}
        self.previous_manifests = {}
        self.reproduce = {}

        reproduce_config = self.manifest_config.get('reproduce', {})
        for mf in ['input', 'restart', 'exe']:
            self.init_mf(mf)
            if reproduce is None:
                # If reproduce is None, read config.yaml setting and fall back to False
                self.reproduce[mf] = reproduce_config.get(mf, False)
            else:
                # If reproduce is True or False, set all manifests to that value
                self.reproduce[mf] = reproduce

        # Make sure the manifests directory exists
        os.makedirs(os.path.dirname(self.manifests['exe'].path), exist_ok=True)

    def init_mf(self, mf):
        # Initialise a sub-manifest object
        self.manifests[mf] = PayuManifest(
            os.path.join('manifests', '{}.yaml'.format(mf)),
            ignore=self.ignore,
            fast_hashes=self.fast_hashes,
            full_hashes=self.full_hashes
        )

        # Initialise a sub-manifest object to store pre-existing manifests
        self.previous_manifests[mf] = PayuManifest(
            os.path.join('manifests', '{}.yaml'.format(mf)),
            ignore=self.ignore,
            fast_hashes=self.fast_hashes,
            full_hashes=self.full_hashes
        )

    def __iter__(self):
        """
        Iterator method
        """
        for mf in self.manifests:
            yield self.manifests[mf]

    def __len__(self):
        """Return the number of manifests in the manifest class."""
        return len(self.manifests)

    def load_manifests(self):
        """
        Load pre-existing manifests
        """
        for mf in self.previous_manifests:
            manifest_path = self.previous_manifests[mf].path
            if os.path.exists(manifest_path):
                try:
                    print(f'Loading {mf} manifest: {manifest_path}')
                    self.previous_manifests[mf].load()
                except Exception as e:
                    print(f'Error loading {mf} manifest: {e}')

    def setup(self):
        # Load all available manifests
        self.load_manifests()

    def check_previous_manifests_stale(self, mf):
        """Check if each manifests file is older than any exe/input/restart file list inside the manifest."""
        # If reproduce flag is True, we check the hashes anyway
        if self.reproduce[mf]:
            return True

        current, previous = self.manifests[mf], self.previous_manifests[mf]

        # If the manifest file does not exist, it is considered stale so we can generate one.
        if len(previous) == 0 or not os.path.exists(previous.path):
            return True    

        # Make sure that the current and previous manifests have the same filepaths
        # In case a file is removed/added as input/exe/restart
        if (current.data != previous.data or
            any(current.fullpath(f) != previous.fullpath(f) for f in current.data)):
            return True

        # Get the modification time of the manifest file
        manifest_mtime = os.path.getmtime(previous.path)

        # If any file is not found, or file is newer, 
        # then we need to update the manifest, so return True
        for filepath in previous.data:
            fullpath = current.fullpath(filepath)
            if not os.path.exists(fullpath) or os.path.getmtime(fullpath) > manifest_mtime:
                return True

        return False

    def check_manifests(self):
        for mf in self.manifests:
            # If the previous manifest is up-to-date, skip checking hashes, unless reproduce is True
            if not self.check_previous_manifests_stale(mf):
                print(f"Manifest {mf} is up to date, skip checking hashes.")
                self.manifests[mf] = self.previous_manifests[mf]
                continue

            print(f"Checking {mf} manifests")
            # Calculate hashes in manifests
            self.manifests[mf].calculate_fast(self.previous_manifests[mf])

            if self.reproduce[mf]:
                # Compare manifest with previous manifest
                self.manifests[mf].check_reproduce(self.previous_manifests[mf])

        # Update manifests if there's any changes, or create file if empty
        for mf in self.manifests:
            if (self.manifests[mf].data != self.previous_manifests[mf].data
                    or len(self.manifests[mf]) == 0):
                print("Writing {}".format(self.manifests[mf].path))
                self.manifests[mf].dump()

    def copy_manifests(self, path):

        os.makedirs(path, exist_ok=True)
        try:
            for mf in self.manifests:
                self.manifests[mf].copy(path)
        except IOError:
            pass

    def add_filepath(self, manifest, filepath, fullpath, copy=False):
        """
        Wrapper to the add_filepath function in PayuManifest. Prevents outside
        code from directly calling anything in PayuManifest.
        """
        filepath = os.path.normpath(filepath)
        if self.manifests[manifest].add_filepath(
                filepath=filepath,
                fullpath=fullpath,
                hashes=self.fast_hashes + self.full_hashes,
                copy=copy):
            # Only link if filepath was added
            self.manifests[manifest].make_link(filepath)

    def get_all_previous_fullpaths(self):
        """
        Return a list of all fullpaths in manifest files
        """
        files = []
        for mf in self.previous_manifests:
            files.extend(self.previous_manifests[mf].get_fullpaths())
        return files
