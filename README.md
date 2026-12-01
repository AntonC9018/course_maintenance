# course_maintenance

Shared Python tooling for maintaining course repositories and validating and publishing their
course sites. It uses only the standard library; site builds use the pinned renderer toolchain.

## Common commands

Maintain course sources, previewing with `--check` before applying:

```sh
python3 maintain.py --check <paths>
python3 maintain.py <paths>
```

Generate lesson metadata, validate publishing rules and build a course site locally:

```sh
python3 publish.py metadata generate --course-repo <repo>
python3 publish.py publishing check --course-repo <repo>
python3 publish.py site build --course-repo <repo> --out <outside-dir>
```

Run the full CI validation and build, or this repository's unit tests:

```sh
python3 publish.py ci --course-repo <repo> --out <outside-dir>
python3 -m unittest discover -s tests
```

## Development notes

Follow the maintenance workflow and formatting rules in [AGENTS.md](AGENTS.md). Course settings
and the CI contract are described in [the course configuration guide](docs/course-configuration.md)
and [the caller contract](docs/ci-caller-contract.md). CI logic belongs in the composite action
`.github/actions/course-ci`; caller workflows keep only triggers, permissions, artifacts and
deployment. Visualization tags and trace generation are described in
[the visualization guide](docs/visualizations.md).
