# Tests

The tests cover the database logic (migrations, backups, reading cycles, statistics),
the pages (via NiceGUI's simulated browser), the exports and the backup import.

**Important:** The page tests use `data/database.db` in the current folder. If that file
already exists, the tests abort so that real data is never touched. Run them in a fresh
copy of the project, e.g. with the Docker image:

```bash
docker build -t booktracker:test .
docker run --rm --entrypoint sh -v "$PWD:/src:ro" booktracker:test -c \
  "cp -r /src/. /tmp/work && cd /tmp/work && rm -rf data \
   && pip install -q -r requirements-dev.txt && python -m pytest -q"
```

On Windows (Git Bash) prefix the command with `MSYS_NO_PATHCONV=1`.

The GitHub workflow runs the same tests for every pull request to `main` and before
each release image is pushed to Docker Hub.
