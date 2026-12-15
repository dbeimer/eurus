---
name: git-commit-conventional
description: Write commits following Conventional Commits format
category: git
tags: [git, commits, conventions]
version: "1.0"
---

# Conventional Commits

## When to use
The user is about to commit changes and wants a clean, standardized commit message,
or asks how to format commits.

## Format
```
<type>(<scope>): <subject>

<body — optional>

<footer — optional>
```

## Types
- **feat**: new feature for the user
- **fix**: bug fix for the user
- **docs**: documentation only
- **style**: formatting, missing semicolons, etc. (no code change)
- **refactor**: code change that neither fixes a bug nor adds a feature
- **perf**: performance improvement
- **test**: adding or fixing tests
- **chore**: build process, tooling, dependencies

## Rules
- Subject: imperative mood, lowercase, no period at end, < 72 chars
- Body: explain WHY, not WHAT (the diff already shows what)
- Reference issues in footer: `Closes #123`, `Refs #456`

## Examples
```
feat(auth): add JWT refresh token rotation
fix(api): handle null user in profile endpoint
refactor(db): extract connection pool into module
chore(deps): bump fastapi to 0.110
```
