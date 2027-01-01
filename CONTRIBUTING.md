# Contributing

## Do not edit `README.md` directly

`README.md` is automatically generated from `README.md.jinja` and the data in [`data/projects.toml`](data/projects.toml). Do not edit `README.md` directly. To add a project or update a project's information, edit `data/projects.toml`. Edit `README.md.jinja` to change information not derived from `data/projects.toml`.

Run `make -B README.md sql-based.md` to regenerate the catalogue pages. Each page is replaced only after its renderer succeeds; if one renderer fails, the last good version of that page is retained (or remains absent if it did not exist). The two pages remain independent targets. Inspect the generated diff before submitting.
