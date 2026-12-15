# Code Patterns Documentation

This guide explains how to document recurring code patterns, conventions, and architectural decisions. Pattern docs capture *how things should be done*.

## When to Create Pattern Docs

- A pattern recurs across the codebase
- New developers keep asking "how do I do X here?"
- Code reviews repeatedly catch the same convention violations
- A non-obvious approach was chosen for good reasons that need to be recorded

## What a Pattern Doc Answers

- What the pattern is, and when to use it
- The canonical way to do it, in a short code example
- What not to do, and why
- Which real files demonstrate it

Choose headings that suit the pattern. If it is replaced, mark the doc as superseded and link to the new one.

## Common Pattern Categories

### Error Handling

Document how the codebase handles errors consistently:
- Error wrapping and propagation
- Custom error types and when to use them
- Retry logic and circuit breakers
- User-facing error messages vs. internal logging

### Authentication / Authorization

Document how to protect resources:
- Middleware wiring for new endpoints
- Role and permission checks
- Token handling patterns
- Service-to-service auth

### Data Access

Document how the codebase interacts with data stores:
- Repository or service layer patterns
- Query builders vs. raw queries
- Transaction handling
- Connection management and pooling

### Testing

Document how to write tests that fit the project:
- Test file naming and location
- Fixture and factory setup
- Mocking and stubbing conventions
- Integration test database handling
- Assertion styles and custom matchers

### Configuration / Environment

Document how new configuration is added:
- Environment variable registration
- Config validation at startup
- Feature flags and toggles
- Secrets management

### API Conventions

Document how to build consistent APIs:
- Request/response envelope format
- Pagination patterns
- Filtering and sorting conventions
- Versioning approach

## Writing Effective Pattern Examples

### Keep Examples Focused

Show only the pattern, not surrounding boilerplate:

**Good** — shows the error handling pattern:
```
const result = await userService.findById(id);
if (!result) {
  throw new NotFoundError("User", id);
}
return result;
```

**Bad** — buries the pattern in boilerplate:
```
import { Router } from 'express';
import { userService } from '../services';
import { NotFoundError } from '../errors';
import { validate } from '../middleware';
import { getUserSchema } from '../schemas';

const router = Router();

router.get('/:id', validate(getUserSchema), async (req, res, next) => {
  try {
    const result = await userService.findById(req.params.id);
    if (!result) {
      throw new NotFoundError("User", req.params.id);
    }
    res.json({ data: result });
  } catch (err) {
    next(err);
  }
});
```

### Show the Anti-pattern Too

Contrast helps developers recognize what to avoid:

```
## Anti-patterns

### Swallowing errors silently
try {
  await service.process(data);
} catch (e) {
  // Don't do this — failures disappear
}

### Why: Silent failures cause data inconsistencies that surface
hours later with no trail back to the root cause.
```

### Reference Real Files

Point to actual implementations so developers can see the pattern in full context:

```
## Examples in Codebase

| File | Pattern Usage |
|------|--------------|
| `src/services/USER_SERVICE.ts` | `findById()` with NotFoundError |
| `src/services/ORDER_SERVICE.ts` | `create()` with transaction wrapping |
| `src/middleware/AUTH.ts` | Role-based access pattern |
```

## Architecture Decision Records (ADR)

ADRs capture *why* a decision was made.

### ADR Structure

```
---
decided: YYYY-MM-DD
status: accepted
deciders:
  - [who was involved]
---

# Decision name

Decision records live under `docs/decisions/` and use semantic
`snake_case.md` filenames. Keep dates in `decided:` metadata, not in the
filename.

[The problem and its constraints, the decision, the alternatives
and why each was rejected, and the trade-offs accepted.]
```

Choose the headings. State the decision specifically: name the technology,
pattern or approach. Include the negative consequences you accepted.

### When to Write an ADR

- Choosing a database, framework, or major library
- Selecting an architectural pattern (monolith vs. microservices, REST vs. GraphQL)
- Establishing a convention that affects multiple modules
- Making a performance/security/maintainability trade-off
- Deciding NOT to do something (these are often the most valuable ADRs)

### ADR Naming

Follow the canonical decision convention: `docs/decisions/auth_jwt.md`,
`docs/decisions/database_postgres.md`,
`docs/decisions/monorepo_structure.md`.

## Organizing Pattern Docs

Place pattern docs where they make sense:

- `docs/patterns/` — Cross-cutting patterns (error handling, testing, config)
- `docs/decisions/` — Architecture decision records
- `src/module/patterns.md` — Module-specific patterns (alongside the code)

When patterns become hard to find, add a `docs/patterns/index.md` that groups them by category.
