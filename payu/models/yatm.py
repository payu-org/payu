# coding: utf-8
"""payu.models.yatm
   ================

   Driver interface to the YATM model.

   :copyright: Copyright 2011 Marshall Ward, see AUTHORS for details
   :license: Apache License, Version 2.0, see LICENSE for details
"""

# Standard Library
import os
import shutil

# Local
from payu.models.model import Model


class Yatm(Model):

    def __init__(self, expt, name, config):
        super(Yatm, self).__init__(expt, name, config)

        self.model_type = 'yatm'
        self.config_files = ['atm.nml', 'forcing.json']

    def setup(self):
        super(Yatm, self).setup()

        # Make log dir
        os.makedirs(os.path.join(self.work_path, 'log'), exist_ok=True)

    def set_model_pathnames(self):
        super(Yatm, self).set_model_pathnames()

        self.work_input_path = os.path.join(self.work_path, 'INPUT')

    def archive(self):
        shutil.rmtree(self.work_input_path)

    def postarchive(self, pa_config=None):
        pass

    def get_prior_restart_files(self):
        """Override model class method to avoid displaying an error
        when there is no prior restart files. yatm reads from data files
        so it should not require prior restarts"""
        return []
