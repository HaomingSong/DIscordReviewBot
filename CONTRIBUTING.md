# Contributing

## Branch Model

This repository uses a lightweight GitFlow model:

- `main`: production branch. Every commit on `main` should be releasable.
- `develop`: integration branch for day-to-day work.
- `feature/<short-name>`: new feature branches created from `develop`.
- `fix/<short-name>`: bug fix branches created from `develop`.
- `release/vX.Y.Z`: optional stabilization branch before a release.
- `hotfix/vX.Y.Z`: urgent production fix created from `main`.

All pull requests should pass CI before merge. Release tags use semantic
versioning and are created from `main`, for example `v0.1.0`.

## Development Flow

```bash
git switch develop
git pull --ff-only
git switch -c feature/my-change

uv sync --frozen --all-groups
uv run ruff check .
uv run pytest
uv build --no-sources
```

Open a pull request from the feature branch into `develop`. When `develop` is
ready for release, merge it into `main`, tag the release, and push the tag:

```bash
git switch main
git pull --ff-only
git merge --no-ff develop
git tag -a vX.Y.Z -m "vX.Y.Z"
git push origin main develop --tags
```

Pushing a `vX.Y.Z` tag triggers the release workflow, which publishes the Docker
image to GitHub Container Registry and creates a GitHub Release.

## Repository Hygiene

Do not commit local secrets, generated runtime state, logs, SQLite databases,
reports, virtual environments, caches, or package build artifacts. The tracked
`.env.example` file documents configuration without containing real secrets.
