# course_maintenance

Shared Python tooling for maintaining course repositories and validating and publishing their
course sites. It uses the standard library; site builds use the pinned renderer toolchain.

## Common commands

Preview maintenance before applying it:

```sh
python3 maintain.py --check <paths>
python3 maintain.py <paths>
```

Run the full CI validation and site build for a course, or run this repository's unit tests:

```sh
python3 publish.py ci --course-repo <repo> --out <outside-dir>
python3 -m unittest discover -s tests
```

## Development notes

Follow the maintenance workflow and formatting rules in [AGENTS.md](AGENTS.md). Course-specific
publishing settings and the local CI integration are described in
[the course configuration guide](docs/course-configuration.md) and
[the caller contract](docs/ci-caller-contract.md). For visualization tags and trace generation,
see [the visualization guide](docs/visualizations.md).
