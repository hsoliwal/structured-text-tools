all: README.md sql-based.md

# Render privately in the target directory, then publish only a complete result.
# Preserve the mode of existing regular files; new files honor the shell umask.
define render_document
	@set -eu; \
	target='$@'; \
	require_render_target() { \
		if [ -L "$$target" ] || { [ -e "$$target" ] && [ ! -f "$$target" ]; }; then \
			printf '%s\n' "Refusing non-regular render target: $$target" >&2; exit 1; \
		fi; \
	}; \
	require_render_target; \
	stage=$$(mktemp -d "./.$$target.render.XXXXXX"); \
	trap 'rm -f "$$stage/output"; rmdir "$$stage"' 0; \
	trap 'exit 1' 1 2 15; \
	if [ -f "$$target" ]; then cp -p "$$target" "$$stage/output"; fi; \
	./render-template.py "$(1)" "$(2)" > "$$stage/output"; \
	if [ -L "$$stage/output" ] || [ ! -f "$$stage/output" ]; then \
		printf '%s\n' "Refusing non-regular staged render: $$target" >&2; exit 1; \
	fi; \
	require_render_target; \
	uv run --offline --quiet --no-project --python '>=3.8' python -c 'import os, sys; os.replace(sys.argv[1], sys.argv[2])' "$$stage/output" "$$target"
endef

README.md: README.md.jinja Makefile data/projects.toml macros.md.jinja render-template.py
	$(call render_document,README.md.jinja,data/projects.toml)

sql-based.md: sql-based.md.jinja Makefile data/sql-based.toml macros.md.jinja render-template.py
	$(call render_document,sql-based.md.jinja,data/sql-based.toml)
