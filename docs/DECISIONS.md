# Decisions

**1. Python with SQLAlchemy 2, Pydantic, Typer, Rich and Faker.** SQLAlchemy covers reflection,
quoting and drivers for all target engines. The others replace code we would write worse. PyYAML is
the only further dependency.

**2. The core does not import SQLAlchemy.** It can be tested without a database.

**3. Apache-2.0.** Permissive like MIT, plus an explicit patent grant, which companies ask for. All
required dependencies are MIT licensed. The optional drivers psycopg and pymssql are LGPL; they are
installed separately and used unmodified. sqlseed and DBSprout are AGPL, so none of their code
may be copied; they were only run and searched for behavior.

**4. The database assigns generated keys.** Writing explicit ids would be simpler and faster, but it
leaves PostgreSQL sequences behind, and the next insert of the application fails.

**5. Permutations instead of retries for unique combinations.** Retries slow down and then fail when
a junction table is nearly full.

**6. The date window is fixed**, not relative to today. Otherwise a seed would give other data
tomorrow.

**7. No override for the production guard.** An override ends up in scripts. The way out is an SQL
export, which a person has to run.

**8. Faker only fills pools.** Names are drawn from 1,000 values per kind and locale. That is much
faster than calling Faker for each row, and enough variety for tests.

**9. SQLite constraints are read from the catalog.** SQLAlchemy parses the DDL text and misses, for
example, `VARCHAR(120) UNIQUE`. We found this when the database rejected a dataset that our own
validator had accepted.

**10. SQLite counts a key as generated only for `INTEGER PRIMARY KEY`.** `INT PRIMARY KEY` is not a
rowid alias, and SQLite stores NULL when it is left out.

**11. pymssql for SQL Server.** It installs without a system ODBC driver.

**12. The interface uses the standard library and plain JavaScript.** It works after a normal install,
offline, without a build step or another web framework to keep secure. The cost is a little more code
of our own.

**13. The interface runs on the local machine only.** A random token, and checks of the Host and Origin
headers, keep other websites and other users out. Making it reachable from a network would need real
user accounts.

**14. Datasets are descriptions.** `generate()` without a folder returns an object that generates rows
when they are used. Determinism makes this safe, and nothing large stays in memory.

**15. Bulk sizes come from measurements.** 100 rows for one UPDATE was the best or close to it on all
five servers; 500 was slower than single rows on SQL Server.

**16. The product name stays SchemaViz**, as the owner decided. The risk of confusion is documented for the owner in the
[competitive analysis](COMPETITIVE_ANALYSIS.md#name).

**17. Schema files are read by our own small parser.** General SQL parsers rewrite expressions or fall
back to raw text for the statements that matter here, and running the script would execute whatever is
in it. The risk of our own parser is a wrong reading, so the tests compare it with real servers.

**18. The dialect of a schema file is never guessed.** `TIMESTAMP`, `BIT` and `TINYINT(1)` mean different
things in different databases, and a wrong choice gives data that does not load.

**19. One module calculates the distribution of values.** The terminal, the interface and the manifest show its
result and add nothing. A statistics library would be a large dependency for a few well-known formulas, and
would need whole columns in memory.

**20. The distribution is optional outside the interface.** Existing manifests stay as they are, and an export
that nobody inspects does not get slower. The word is "distribution" because `--profile` selects a profile
of the configuration.

**21. Large columns are sampled, not summarized by a sketch.** One value of each block of rows is kept, with
whole random numbers only. That is easy to check, repeats on every platform, and its error is known.
