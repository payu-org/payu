# Contributing to Payu

## Report a problem or propose a change

Search the [issues](https://github.com/payu-org/payu/issues) for the model or
command involved. If you find a matching report, add any new evidence there.

For a bug, include the command you ran, the result you expected and the error
or unexpected output. If the problem depends on an experiment, a small
`config.yaml` excerpt and the model name are more useful than a full run
directory. For example, if a job fails after submission, say whether the
failure occurs during setup, model execution or collating output.

For environment problems, run `payu support` in the affected environment.
Review the output before posting it. Remove private paths, account details
and credentials from logs and configuration snippets.

For a feature request, describe the workflow you want to support and what
you currently have to do by hand.

## Set up a development checkout

Fork the repository, clone your fork and create a branch from `master`.
From the repository root, use a fresh Python environment. For example, on
Linux with Python 3.12:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test,docs]'
payu list
```

The editable install picks up changes in [payu/](payu/) without reinstalling.
The extras include the test and documentation tools.

## Check your changes

Add a regression test for a bug fix. Start with the relevant module in
[test/](test/). For example, to check changes to the support command:

```sh
python -m pytest test/test_support.py
```

The [CI workflow](.github/workflows/CI.yml) runs the following checks from
the repository root:

```sh
pylint --extension-pkg-whitelist=netCDF4 --ignored-modules=backports -E payu
python -m pytest --cov-report=xml
(cd docs && make html)
```

For changes to commands or configuration, update [docs/source/](docs/source/)
and inspect the generated pages in `docs/build/html/`.

## Open a pull request

Push your branch to your fork and open a pull request against
`payu-org/payu:master`. Link the issue, explain the effect on existing
experiments and list the checks you ran. If a change depends on a scheduler
or a particular machine, distinguish what you tested locally from what still
needs a cluster run.
