# Performance

Measured with `python benchmarks/run.py 700 7000 40000` on the example shop schema (8 tables with
composite, circular and self references) in a local SQLite file. Windows 11 laptop, Python 3.14.
These numbers show the order of magnitude, not a promise.

| Rows | Generate | Generate, validate, write CSV | Generate, insert | Peak memory |
| ---: | ---: | ---: | ---: | ---: |
| 1,820 | 0.1 s | 0.2 s | 0.2 s | 1 MB |
| 18,200 | 0.7 s | 1.1 s | 1.4 s | 3 MB |
| 104,000 | 3.4 s | 4.5 s | 5.4 s | 13 MB |

Peak memory is for generation. It grows with the number of keys, not with the size of the rows.

MySQL and MariaDB insert rows one at a time when other rows need their generated key, so expect them
to be slower. Client/server engines have not been benchmarked yet.
