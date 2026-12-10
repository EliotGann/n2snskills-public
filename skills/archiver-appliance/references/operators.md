# Archiver Appliance operators

A request for archived data can wrap the PV in an operator, for example
`mean_60`, so the archiver returns one summary value per time bin instead of
every sample. Pass it as the last argument of
`archiver.py get PV START END OPERATOR_N`. `archiver.py` accepts only the
operators in this table. Each was tested on the accelerator archiver.

| Operator | `N` means | One value per bin is | Points returned |
| -------- | --------- | -------------------- | --------------- |
| `mean_N` | bin length, seconds | average | window / N, plus up to 2 |
| `min_N` | bin length, seconds | smallest sample | window / N, plus up to 2 |
| `max_N` | bin length, seconds | largest sample | window / N, plus up to 2 |
| `firstSample_N` | bin length, seconds | first sample in the bin | window / N, plus up to 2 |
| `lastSample_N` | bin length, seconds | last sample in the bin | window / N, plus up to 2 |
| `count_N` | bin length, seconds | number of samples | window / N, plus up to 2 |
| `std_N` | bin length, seconds | standard deviation | window / N, plus up to 2 |
| `optimized_N` | number of output points | `mean,std,min,max,count` of each bin, in one comma-separated value | slightly more than N: the bin length is rounded down to whole seconds, so asking for 1995 points over a day returned 2011 |
| `nth_N` | sample interval | every Nth raw sample | raw samples / N, plus 1 |

Bins are aligned to the epoch (integer division of the time in seconds), not to
your start time, so the first and last bins can be partial, and the sample from
before START is carried in. Empty bins are left out. `archiver.py` estimates the
point count with these margins, and checks the real count again before it prints
anything.

## Choosing one

- A quick overview of a long window: `optimized_500`. It keeps the extremes and
  spread.
- A trend or a plot: `mean_N` with `N = window seconds / 500`, rounded up to a
  whole number and at least 1.
- Peaks or dips: `max_N` or `min_N`. A mean hides short spikes.
- Setpoints and states that change rarely: no operator is needed when the sample
  count is small, and `lastSample_N` gives the value at the end of each bin.
- Subsampling the raw data: `nth_N`.

`archiver.py count PV START END` shows how many raw samples a window holds. A
raw `get` is refused when that is above the point limit.

## Sizes measured on the beam current PV (about 1 sample per second)

| Request | Points |
| ------- | ------ |
| raw, 10 minutes | 582 |
| `mean_60`, 1 day | 1441 |
| `optimized_200`, 7 days | 202 |
| `firstSample_3600`, 7 days | 169 |
| `max_3600`, 1 day | 26 |

## Not offered

The archiver has more operators (`median`, `jitter`, `variance`, `kurtosis`,
`skewness`, `linear`, `loess`, `deadBand`, `errorbar`, `ignoreflyers`, `flyers`,
`ncount`, `caplotbinning`, `firstFill`, `lastFill`). `ncount` is used internally
by `archiver.py count`. The others are not accepted. See the [post-processor
documentation](https://epicsarchiver.readthedocs.io/en/latest/reader/references/post-processors.html).
