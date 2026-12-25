- `reduce_total_scattering` takes time-of-flight neutron counts too (#192): `read_tof_counts` reads each bank
  with its bin edges, `ReductionModel.tof` divides by a vanadium rod corrected for absorption and multiple
  scattering, takes off the pulse's lag where you say the calibration allows it, and merges the banks.
  `SQData.banks` keeps each bank's own S(Q). The sample's own absorption is corrected where you describe it in `TOFReduction.sample`.
