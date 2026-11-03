# ADR 0004: Pluggable detector strategy pattern

## Status

Accepted

## Context

The OpenCV HOG detector (ADR 0001) is a starting point. Production deployments on construction sites will likely need a trained PPE detection model (hard hat, safety vest, safety boots) for accurate violation detection.

## Decision

Define `BaseDetector` as an abstract base class with a `detect(frame)` method. `PPERuleEngine` depends on `BaseDetector` via constructor injection, not a concrete class. `OpenCVPersonDetector` is one concrete implementation.

## Rationale

* **Open/Closed** — new detection backends can be added without modifying PPE reasoning
* **Testable** — `PPERuleEngine` can be tested with a mock detector returning controlled detections
* **Production path** — a YOLOv8 or similar PPE model can implement `BaseDetector` and be injected at startup

## Consequences

* Slight indirection — detection calls go through an interface rather than directly to OpenCV
* Concrete detector must handle its own model loading and preprocessing
