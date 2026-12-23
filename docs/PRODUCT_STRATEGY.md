# Product strategy

**Positioning.** SchemaViz understands an existing relational schema and generates realistic,
constraint-aware, reproducible test data. It is not a diagram tool.

**For** developers and QA engineers who have a database with real constraints and no time to maintain
seed scripts, whatever language their application uses.

## Where we differ

Each point follows from a gap in the [competitive analysis](COMPETITIVE_ANALYSIS.md#gaps).

1. **Correct at the difficult edges.** Junction tables up to the last pair, references that share a
   tenant, hierarchies and cycles that are actually filled.
2. **Hard to misuse.** Production guard, confirmation by name, one transaction, read-only
   inspection.
3. **Honest.** What cannot be inspected or interpreted is reported in the plan, and "not checked" is
   never shown as "passed".
4. **Obviously synthetic.** Reserved email domains and phone numbers.
5. **Permissive license** (Apache-2.0), so companies can embed the SDK.

## What we do not compete on

AI features, hosted services, and anonymizing production data. The local interface exists to make plans
easy to review, not to replace a database client.

## How we will know it works

- A new user fills a test database within five minutes.
- Issues are about missing types and names, not about violated constraints.
- Every supported engine passes the same integration tests in CI.
