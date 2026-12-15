# Document Size and Splitting

A single document should cover a single coherent topic.

## When to Split

- The document covers distinct subsystems (e.g., auth + payment in the same doc)
- Its sections could each stand alone
- Different audiences need different parts (e.g., API consumers vs. internal developers)

## When Long Is Fine

- API references with many endpoints — a single file is easier to search than scattered files
- Feature docs where the lifecycle, database, and endpoints are tightly coupled — splitting would force the reader to jump between files

## How to Split

- Create one overview doc that links to the detail docs
- Make each split doc self-contained. A reader should not need 3 other docs to understand it.
- Name split docs by concept, in the same `snake_case` as the naming convention of the parent skill: `auth_overview.md`, `auth_api_reference.md`, `auth_mobile.md`. Never use `auth_part1.md`.
- Update cross-references in all affected docs

## Suggest, Then Ask

Length alone is not a reason to split. If a split would help readers, explain what it would look like. The user decides.
