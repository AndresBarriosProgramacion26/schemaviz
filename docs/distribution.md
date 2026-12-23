# Distribution of values

New in 0.3. See what the generated data looks like before you use it: which values are common, how
numbers are spread, and how much is missing.

```bash
schemaviz distribution                               # every column in one line, nothing is written
schemaviz distribution --column orders.total_amount  # every detail of one column
schemaviz generate --distribution                    # write files, and add it to the manifest
```

Only generated data is described. SchemaViz never does this for rows that are in your database, so
none of their values can end up in a report.

## In the terminal

```text
users, 1,000 rows
┌─────────────┬──────────┬──────┬───────────┬───────────────────────────────────────────────────────────────┐
│ Column      │ Type     │ NULL │ Different │ Values                                                        │
├─────────────┼──────────┼──────┼───────────┼───────────────────────────────────────────────────────────────┤
│ first_name  │ string   │ 0%   │ 276       │ no value above 2%                                             │
│ email       │ string   │ 0%   │ 1,000     │ all different                                                 │
│ status      │ string   │ 0%   │ 2         │ active 92%, inactive 8%                                       │
│ age         │ integer  │ 10%  │ 63        │ 18 to 80, median 50                                           │
│ created_at  │ datetime │ 0%   │ 1,000     │ 2024-01-05 07:16 to 2025-12-30 14:58, median 2025-01-13 18:55 │
└─────────────┴──────────┴──────┴───────────┴───────────────────────────────────────────────────────────────┘
```

`--column TABLE.COLUMN` shows all statistics with a bar for each range or value, and can be repeated.
`--top 20` lists more frequent values (10 by default, at most 100). `--json` prints the structure below.
The usual options, such as `--table`, `--rows`, `--seed` and `--schema-file`, work as well.

## In the interface

![The distribution of each column of one table](images/gui-distribution.png)

Open *Generate*, then *Distribution* next to the preview. It follows the open table and your rules, so you
can change a rule and see its effect. Point at a bar for its numbers; *All numbers* lists everything. More
than 20,000 rows are generated only when you ask for it. The report after an export shows the same.

## In Python

```python
found = app.distribution()  # or: dataset.distribution(top=20)
age = found.tables["users"].columns["age"]
print(age.minimum, age.median, age.maximum, age.nulls)
```

`generate(out, distribution=True)` and `dataset.export(..., distribution=True)` put it into
`Report.distribution` and the manifest.

## What is measured

| Group | Types | Statistics |
| --- | --- | --- |
| `numeric` | integer, decimal, float | smallest, largest, mean, standard deviation, median, percentiles, histogram, different values |
| `interval` | interval | the same, as durations |
| `temporal` | date, time, datetime | the same without mean and deviation |
| `categorical` | string, enum, boolean, uuid | empty text, different values, frequent values, all others |
| `array` | arrays of the types above | NULL and empty arrays, the number of elements (`numeric`), and the elements, described like a column of their type |
| `other` | JSON, binary, unknown types | observations and NULL only |

Columns that the database fills, such as defaults, are listed as `omitted`. Intervals of years and months
have no fixed length; SchemaViz does not generate them, so they are never turned into seconds.

**Definitions**

- *NULL*, *empty* and *invalid* are separate. Empty is text without characters, or an array without
  elements. Invalid is infinity, "not a number", or a value of another type from a rule of yours. Other
  statistics use the remaining values.
- *Standard deviation* is that of the whole population, because all rows are known.
- *Median* is the middle value, or halfway between the two middle ones. A date is rounded down to a day.
- *Percentile* p95 is the smallest value that at least 95% of the values do not exceed.
- A *histogram* has at most 12 ranges with round borders. Dates use hours, days, weeks, months, quarters or
  years. A value on a border belongs to the range that starts there. Empty ranges are listed too.
- *Frequent values* are in order of their count, then of their text. When there are more different values
  than fit into the list, values that occur once are left out.

## Exact and estimated

Counts, NULL, smallest, largest, mean and standard deviation are **always exact**.

The rest is exact while a column has at most 5,000 different values. Above that, SchemaViz does not count
each value any more:

- Median, percentiles and histogram come from an even sample of 4,096 to 8,192 values. The largest error we
  measured was about one percentage point of the rows.
- Frequent values are those with at least 1% of the sample. Their counts are estimates.
- The number of different values is given as "over 5,000", except for a unique column, where it is known.

Estimates are never shown as exact: the terminal and the interface say *about*, and `estimated` in the
manifest names them.

The same data gives the same result on every platform, estimates included. `batch_size` has no influence.

## In the manifest

`manifest.json` gets a new key next to the existing ones, which do not change. Without `--distribution`
the manifest is the same as before.

Shortened to two columns, and two ranges of the histogram:

```json
"distribution": {
  "version": 1,
  "top": 10,
  "tables": {
    "users": {
      "rows": 1000,
      "columns": {
        "age": {
          "type": "integer", "group": "numeric",
          "observations": 1000, "nulls": 100, "invalid": 0, "distinct": 63,
          "min": 18, "max": 80, "mean": 49.55666667, "deviation": 18.20506981, "median": 50,
          "percentiles": { "p5": 21, "p25": 34, "p75": 65, "p95": 77 },
          "histogram": [ { "from": 10, "to": 20, "count": 27 }, { "from": 20, "to": 30, "count": 148 } ],
          "estimated": []
        },
        "status": {
          "type": "string", "group": "categorical",
          "observations": 1000, "nulls": 0, "invalid": 0, "empty": 0, "distinct": 2,
          "frequencies": [ { "value": "active", "count": 915 }, { "value": "inactive", "count": 85 } ],
          "other": 0, "estimated": []
        }
      },
      "omitted": []
    }
  }
}
```

- Every column of a group has the same fields. A statistic without a value is `null` or an empty list.
- Values have the form they have in the exported JSON: decimals are text, moments and durations ISO 8601.
  Text is cut after 80 characters. Mean and deviation of numbers are rounded to ten digits.
- `distinct` is `null` when there are too many different values; `distinct_above` then has the limit.
- Arrays have `lengths` and `elements` instead, each with the fields of its own group. They are `null` when
  there is nothing to describe.
- `version` grows when a field changes its meaning or disappears. New fields can appear without that.

A column takes about 1 KB, no matter how many rows there are.

## Cost

It happens in the same pass that validates and writes the rows; nothing is generated twice. Only the columns
of one table are kept in memory at a time.

Exporting the [example shop](../examples/shop.sql) with 100,000 rows to CSV took 3.7 seconds, and 4.1 with the
distribution. The next table shows the extremes: tables with eight columns of the same kind and 100,000 rows.

| Columns | Export | With distribution | Peak memory | With | In manifest | Largest error of a percentile |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| whole numbers | 2.4 s | 2.3 s | 8 MB | 8 MB | 7 KB | 0.4 points |
| decimals | 2.2 s | 3.3 s (+52%) | 8 MB | 11 MB | 8 KB | 0.4 points |
| few categories | 1.8 s | 2.0 s (+10%) | 2 MB | 2 MB | 3 KB | |
| many texts | 4.6 s | 5.3 s (+15%) | 21 MB | 21 MB | 2 KB | |
| 90% NULL | 0.7 s | 0.7 s (+10%) | 1 MB | 3 MB | 6 KB | exact |
| timestamps | 2.9 s | 3.1 s (+6%) | 17 MB | 17 MB | 9 KB | 0.5 points |
| arrays | 5.1 s | 5.6 s (+10%) | 21 MB | 21 MB | 8 KB | |
| intervals | 3.0 s | 3.4 s (+12%) | 10 MB | 10 MB | 7 KB | 0.1 points |

Windows 11 laptop, Python 3.14. Repeated runs differ by about 10%. For 1,000 rows it adds a few hundredths of
a second. Reproduce it with `python benchmarks/distribution.py 100000`.
