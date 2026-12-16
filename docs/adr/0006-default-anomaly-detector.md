# 0006. Default anomaly detector

Date: 2026-12-16 · Status: accepted

## Context
FR-AGT-001 asks for anomalies against a learned, seasonal baseline, with few false positives.

## Decision
Per metric and instance, keep the median and median absolute deviation (MAD) per hour-of-week
bucket over the last 4 weeks. A point is anomalous when it is more than k MADs from the median
(k = 4 by default) for at least 3 consecutive samples. The detector does not fire until it has
7 days of data. Detectors implement the `AnomalyDetector` interface so a seasonal model or an
external service can replace this one.

## Consequences
Cheap to compute nightly in SQL or Python. Operator feedback (real or noise) tunes k per metric.
