# STAGE_WINDOWS_STALE on every stage, over the suite's own fits

Written by stale_stages.py. `last` is the rule until Q33, `every` the shipped one. A fit counts once however many tests share it. `worse` ends more than 2 % above its own start's Rwp, `back` within it. `acceptance`: the fits of tests/test_acceptance_*.py alone; only fits with a counterpart from their own start are in those columns.

| Cells | Fits | Stages | last | every | acceptance: fits, last, every | worse: fits, last, every | back: fits, last, every |
|---|---|---|---|---|---|---|---|
| x1 | 2298 | 4798 | 7 | 14 | 214, 0, 4 | - | - |
| x1.01 | 181 | 1077 | 0 | 34 | 177, 0, 34 | 28, 0, 7 | 68, 0, 23 |
| x1.03 | 214 | 1060 | 6 | 45 | 209, 6, 45 | 69, 4, 28 | 27, 0, 12 |

| Cells | Test file | last | every |
|---|---|---|---|
| x1 | acceptance_si640c | 0 | 1 |
| x1 | acceptance_wavelength | 0 | 3 |
| x1 | joint_report | 3 | 3 |
| x1 | joint_xray_neutron | 1 | 1 |
| x1 | multi_histogram | 1 | 1 |
| x1 | window_slack | 2 | 5 |
| x1.01 | acceptance_calibrate | 0 | 1 |
| x1.01 | acceptance_capillary | 0 | 4 |
| x1.01 | acceptance_dispersion | 0 | 1 |
| x1.01 | acceptance_extra_peaks | 0 | 1 |
| x1.01 | acceptance_lab6_cbn | 0 | 4 |
| x1.01 | acceptance_qpa_roundrobin | 0 | 1 |
| x1.01 | acceptance_si640c | 0 | 16 |
| x1.01 | acceptance_srm676a | 0 | 1 |
| x1.01 | acceptance_stephens | 0 | 2 |
| x1.01 | acceptance_wavelength | 0 | 3 |
| x1.03 | acceptance_dispersion | 3 | 9 |
| x1.03 | acceptance_magnetic_lamno3 | 3 | 3 |
| x1.03 | acceptance_qpa_roundrobin | 0 | 12 |
| x1.03 | acceptance_sequential | 0 | 2 |
| x1.03 | acceptance_si640c | 0 | 8 |
| x1.03 | acceptance_srm676a | 0 | 1 |
| x1.03 | acceptance_stephens | 0 | 6 |
| x1.03 | acceptance_wavelength | 0 | 4 |
