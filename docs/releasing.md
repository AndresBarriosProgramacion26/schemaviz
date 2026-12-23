# Releasing

Versions follow [Semantic Versioning](https://semver.org/).

1. In a pull request, set `__version__` in `src/schemaviz/__init__.py`, move the notes from
   `Unreleased` to the new version in `CHANGELOG.md`, and add the date.
2. Merge it when CI is green.
3. Tag the merge commit and push the tag:

   ```bash
   git tag -a v0.1.0 -m "SchemaViz 0.1.0"
   git push origin v0.1.0
   ```

4. The release workflow checks that tag, package and changelog agree, runs the tests, builds the
   wheel and the source archive, installs the wheel, and creates a **draft** GitHub release.
   You can rehearse this without a tag: run the *Release* workflow by hand. It does everything except
   creating the release.
5. The owner reviews the draft and publishes it. That starts the publish workflow, which uploads the
   same files to PyPI.

Nothing reaches PyPI until the owner publishes a draft.

## PyPI setup, once

The upload uses [trusted publishing](https://docs.pypi.org/trusted-publishers/): PyPI accepts files from
this workflow and no token is stored. For the first upload, sign in to PyPI and add a *pending
publisher* under *Your account → Publishing*:

| Field | Value |
| --- | --- |
| PyPI project name | `schemaviz` |
| Owner | `Chrisyesaya` |
| Repository name | `schemaviz` |
| Workflow name | `publish.yml` |
| Environment name | `pypi` |

If an upload fails, fix the cause and run the failed job again. A version can be uploaded only once.
