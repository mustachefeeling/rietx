- `TOFReduction.sample` corrects time-of-flight counts for a powder in its can (#192): the absorption of both,
  the can's scattering as the powder shades it, and neutrons scattered more than once. For a weighed powder
  `ReductionRecord.scale_is` can be `"absolute"`, and `SampleOutcome.normalisation` says how well the inputs
  agree. For an unknown amount the packing is stated or tuned, and the scale stays arbitrary.
