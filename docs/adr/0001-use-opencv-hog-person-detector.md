# ADR 0001: Use OpenCV HOG person detector

## Status

Accepted

## Context

ObsidianSurveilance needs to detect people in construction site camera frames to evaluate PPE and danger-zone violations. The detection backend must run on CPU-only edge devices without requiring a GPU or large model downloads.

## Decision

Use OpenCV's built-in HOG (Histogram of Oriented Gradients) + SVM people detector via `cv2.HOGDescriptor` with the default people detector SVM.

## Rationale

* **Zero model download** — ships with OpenCV, no ~100+ MB model file to distribute to edge devices
* **CPU-only** — runs efficiently on modest site hardware without a GPU
* **No external dependency** beyond OpenCV, which is already required for image processing
* **Good enough for demo/prototype** — detects upright persons reliably in typical site camera views

## Consequences

* Detection accuracy is lower than modern deep-learning models (YOLO, Faster R-CNN) — may miss occluded, small, or unusually posed persons
* Works best on upright, full-body persons facing the camera
* Easy to swap: `BaseDetector` defines the strategy interface, so a YOLO-based implementation can be plugged in later (see ADR 0004)

## Related

* ADR 0004 — Pluggable detector strategy pattern
