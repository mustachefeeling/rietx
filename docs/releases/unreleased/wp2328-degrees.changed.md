- A time-of-flight bank is no longer printed in degrees: `summary()` gives its excluded regions in µs, the
  refinement CIF gives a strain as Δd/d (a FWHM), and the live view titles the axis and names a
  tick in µs. `snapshot.json` gains `axis`, `"tof"` or `"two_theta"` (WP-2328, #362).
