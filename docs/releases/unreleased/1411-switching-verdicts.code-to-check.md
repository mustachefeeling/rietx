- **Moment verdicts that switch back and forth along a series are a note, not a
  warning** (#1411). Noise alone passes the 3 esd support cut in about 1 pattern in
  15 with no moment, so the verdicts of a clean ramp often switch more than once above
  the ordering temperature. `SEQUENTIAL_MOMENT_ONSET_UNRESOLVED` then warned on 88 of 180 clean
  simulated ramps. It now fires there only where a supported fit among the switches
  stopped early, and names it. Otherwise `SEQUENTIAL_MOMENT_ONSET` carries a note at `info`
  with `value=None`: how often the verdicts switch, over what range, and how strong
  the strongest supported pattern beyond an unsupported one is. Code that reads
  that row's `value` as the bracket's midpoint must allow `None`. A real gap in the
  order is a note too, with a number far above the cut, and `SEQUENTIAL_MOMENT_HOLD` still
  warns. No onset is quoted in either case.
- Two chains whose verdicts both switch no longer count as a disagreement, and a
  switching chain disagrees with one that reads every pattern alike only where a
  pattern both judged got two verdicts (#1411).
