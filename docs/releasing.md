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
5. The owner reviews the draft and publishes it.

Publishing to PyPI is deliberately not automated. It needs the owner's explicit approval each time.
When it is approved, configure [trusted publishing](https://docs.pypi.org/trusted-publishers/) and
add a job with a protected environment, instead of storing a token.

## Before the first public release

- [ ] Decide about the name: see [the naming findings](COMPETITIVE_ANALYSIS.md#name).
- [ ] The owner approves making the repository public.
- [ ] The owner approves the PyPI upload.
- [ ] Private vulnerability reporting is enabled in the repository settings.
- [ ] Installation instructions no longer say "from a checkout".
