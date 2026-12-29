# WP-2017 group R4, read from group_r4.jsonl

head d2aa4c941, Linux x86_64, numpy 2.5.3, rietx-kernels 1.5.0, compiled tier on.
46 rows, 0 errors.

## R4. The floor-hold arm

Start shift: the largest move of a row that is not background between the Biso 0.5 and 1.5 starts of one arm, plain esd over the larger esd (bar 0.1). Against held: the same measure against the held arm of the same start.

| family | arm | Biso start | Rwp | evals | against held | row | off the widths | QPA wt % | X, Y | specimen rows held at 0 | flat/bound codes |
|---|---|---|---|---|---|---|---|---|---|---|---|
| lab6cbn | held | protocol | 0.137577 | 48 | 0 | - | 0 | LaB6 16.787, cBN 83.213 | profile.x 0.0024456; profile.y 0.037445 | - | FLOOR_HIT |
| lab6cbn | held | 0.5 | 0.136895 | 51 | 0 | - | 0 | LaB6 16.788, cBN 83.212 | profile.x 0.002572; profile.y 0.036286 | - | FLOOR_HIT |
| lab6cbn | held | 1.5 | 0.133452 | 53 | 0 | - | 0 | LaB6 16.798, cBN 83.202 | profile.x 0.0032979; profile.y 0.028807 | - | FLOOR_HIT |
| lab6cbn | floor | protocol | 0.129168 | 48 | 8.93 | phases.0.atoms.La1.biso | 8.93 | LaB6 16.783, cBN 83.217 | profile.x 0.0026265(2.1e-05); profile.y 0.029602(0.00017) | phases.0.lor_size, phases.0.lor_strain, phases.1.lor_size | — |
| lab6cbn | floor | 0.5 | 0.129168 | 51 | 8.29 | phases.0.atoms.La1.biso | 8.29 | LaB6 16.783, cBN 83.217 | profile.x 0.0026266(2.1e-05); profile.y 0.029602(0.00017) | phases.0.lor_size, phases.0.lor_strain, phases.1.lor_size | — |
| lab6cbn | floor | 1.5 | 0.129168 | 53 | 5.19 | phases.1.lor_strain | 2.17 | LaB6 16.783, cBN 83.217 | profile.x 0.0026257(2.1e-05); profile.y 0.029609(0.00017) | phases.0.lor_size, phases.0.lor_strain, phases.1.lor_size | — |
| lab6cbn | none | protocol | 0.128941 | 49 | 55 | phases.0.lor_size | 9.55 | LaB6 16.849, cBN 83.151 | profile.x 0.0013121; profile.y 0.029187 | - | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT |
| lab6cbn | none | 0.5 | 0.128941 | 50 | 55.3 | phases.0.lor_size | 8.91 | LaB6 16.849, cBN 83.151 | profile.x 0.0013115; profile.y 0.028936 | - | COVARIANCE_DIRECTION_DISCARDED |
| lab6cbn | none | 1.5 | 0.128941 | 54 | 9.73e+05 | phases.0.lor_strain | 2.82 | LaB6 16.849, cBN 83.151 | profile.x 0.00092177; profile.y -180 ±180 | - | BOUND_HIT, COVARIANCE_DIRECTION_DISCARDED, RESOLUTION_NOT_POSITIVE |
| lab6cbn | noise | protocol | 0.137577 | 48 | 9.72e-07 | phases.1.cell.a | 9.72e-07 | LaB6 16.787, cBN 83.213 | profile.x 0.0024456; profile.y 0.037445 | - | FLOOR_HIT |
| cpd1a | held | protocol | 0.162559 | 145 | 0 | - | 0 | corundum 1.677, zincite 3.378, fluorite 94.945 | profile.x 0.00057128; profile.y 0.068828 | - | FLOOR_HIT, HIGH_CORRELATION |
| cpd1a | held | 0.5 | 0.162572 | 140 | 0 | - | 0 | corundum 1.677, zincite 3.376, fluorite 94.947 | profile.x 0 floor; profile.y 0.070904 | - | FLOOR_HIT, HIGH_CORRELATION |
| cpd1a | held | 1.5 | 0.162214 | 149 | 0 | - | 0 | corundum 1.649, zincite 3.450, fluorite 94.901 | profile.x 0.01906; profile.y 0.014717 | - | FLOOR_HIT, HIGH_CORRELATION |
| cpd1a | floor | protocol | 0.162159 | 145 | 3.49 | phases.2.lor_strain | 2.72 | corundum 1.639, zincite 3.492, fluorite 94.868 | profile.x 0.00057128; profile.y -0.0021054(0.019) | phases.0.gauss_size, phases.0.gauss_strain, phases.0.lor_strain, phases.1.gauss_size, phases.1.gauss_strain, phases.1.lor_strain | FLOOR_HIT, HIGH_CORRELATION, RESOLUTION_NOT_POSITIVE |
| cpd1a | floor | 0.5 | 0.162159 | 139 | 3.59 | phases.2.lor_strain | 2.77 | corundum 1.639, zincite 3.492, fluorite 94.868 | profile.x 0 floor; profile.y -0.0021014(0.019) | phases.0.gauss_size, phases.0.gauss_strain, phases.0.lor_strain, phases.1.gauss_size, phases.1.gauss_strain, phases.1.lor_strain | FLOOR_HIT, HIGH_CORRELATION, RESOLUTION_NOT_POSITIVE |
| cpd1a | floor | 1.5 | 0.161961 | 148 | 4.36 | phases.2.lor_strain | 2.34 | corundum 1.810, zincite 3.531, fluorite 94.659 | profile.x 0.01906; profile.y -0.085234(0.023) | phases.0.gauss_size, phases.0.gauss_strain, phases.0.lor_strain, phases.1.gauss_size, phases.1.lor_strain, phases.2.gauss_strain | FLOOR_HIT, HIGH_CORRELATION, RESOLUTION_NOT_POSITIVE |
| cpd1a | none | protocol | 0.161872 | 146 | 6.33 | phases.1.lor_size | 3.88 | corundum 1.968, zincite 3.538, fluorite 94.494 | profile.x 0.0015063; profile.y -0.19766(4.9e+03) | - | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT, HIGH_CORRELATION, RESOLUTION_NOT_POSITIVE |
| cpd1a | none | 0.5 | 0.161872 | 140 | 85.6 | phases.2.lor_strain | 3.92 | corundum 1.968, zincite 3.537, fluorite 94.494 | profile.x 0.0012647; profile.y -0.19705 | - | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT, HIGH_CORRELATION, RESOLUTION_NOT_POSITIVE |
| cpd1a | none | 1.5 | 0.161872 | 153 | 68.6 | phases.2.lor_strain | 2.19 | corundum 1.969, zincite 3.537, fluorite 94.493 | profile.x 0.010749; profile.y -0.19835 | - | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT, HIGH_CORRELATION, RESOLUTION_NOT_POSITIVE |
| cpd1a | noise | protocol | 0.162559 | 145 | 6.05e-06 | phases.2.cell.a | 6.05e-06 | corundum 1.677, zincite 3.378, fluorite 94.945 | profile.x 0.00057128; profile.y 0.068828 | - | FLOOR_HIT, HIGH_CORRELATION |
| nac | held | protocol | 0.088249 | 46 | 0 | - | 0 | 1000236 98.491, CaF2 1.509 | profile.x 0.0020689; profile.y 0.0041335 | - | FLOOR_HIT |
| nac | held | 0.5 | 0.088265 | 43 | 0 | - | 0 | 1000236 98.490, CaF2 1.510 | profile.x 0.0018795; profile.y 0.0061844 | - | FLOOR_HIT |
| nac | held | 1.5 | 0.089034 | 46 | 0 | - | 0 | 1000236 98.491, CaF2 1.509 | profile.x 0.002346; profile.y 0.00094369 | - | FLOOR_HIT |
| nac | floor | protocol | 0.088172 | 49 | 3.52 | phases.0.lor_strain | 0.895 | 1000236 98.486, CaF2 1.514 | profile.x 0.0019783(1.7e-05); profile.y -0.00040687(0.0015) | phases.0.lor_size, phases.1.lor_strain | FLOOR_HIT, HIGH_CORRELATION |
| nac | floor | 0.5 | 0.088203 | 43 | 5.31 | phases.0.lor_size | 0.776 | 1000236 98.490, CaF2 1.510 | profile.x 0.0018795; profile.y 0.0052433(0.00017) | phases.0.lor_strain, phases.1.lor_strain | FLOOR_HIT |
| nac | floor | 1.5 | 0.088172 | 50 | 9.53 | instrument.profile.w | 2.52 | 1000236 98.486, CaF2 1.514 | profile.x 0.0019783(1.7e-05); profile.y -0.00040744(0.0015) | phases.0.lor_size, phases.1.lor_strain | FLOOR_HIT, HIGH_CORRELATION |
| nac | none | protocol | 0.088172 | 50 | 113 | phases.0.lor_size | 0.869 | 1000236 98.486, CaF2 1.514 | profile.x 0 floor; profile.y -0.00040208 | - | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT, HIGH_CORRELATION, RESOLUTION_NOT_POSITIVE |
| nac | none | 0.5 | 0.088172 | 50 | 113 | phases.0.lor_size | 1.14 | 1000236 98.486, CaF2 1.514 | profile.x 0 floor; profile.y -0.00040165 | - | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT, HIGH_CORRELATION, RESOLUTION_NOT_POSITIVE |
| nac | none | 1.5 | 0.088172 | 49 | 111 | phases.0.lor_size | 2.52 | 1000236 98.486, CaF2 1.514 | profile.x 0 floor; profile.y -0.00040235 | - | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT, HIGH_CORRELATION, RESOLUTION_NOT_POSITIVE |
| nac | noise | protocol | 0.088249 | 46 | 2.08e-06 | phases.0.cell.a | 2.08e-06 | 1000236 98.491, CaF2 1.509 | profile.x 0.0020689; profile.y 0.0041335 | - | FLOOR_HIT |
| cucr_cold | held | protocol | 0.224506 | 72 | 0 | - | 0 | CuCr2O4 99.103, CuO 0.897 | profile.x 0.0022219; profile.y 0.054323 | - | FLOOR_HIT |
| cucr_cold | held | 0.5 | 0.227341 | 74 | 0 | - | 0 | CuCr2O4 99.094, CuO 0.906 | profile.x 0.0028214; profile.y 0.047989 | - | FLOOR_HIT |
| cucr_cold | held | 1.5 | 0.254728 | 73 | 0 | - | 0 | CuCr2O4 99.145, CuO 0.855 | profile.x 0.0056407; profile.y 0.016923 | - | FLOOR_HIT, RESOLUTION_NOT_POSITIVE |
| cucr_cold | floor | protocol | 0.224499 | 71 | 0.32 | instrument.profile.u | 0.0724 | CuCr2O4 99.100, CuO 0.900 | profile.x 0.002034(0.00025); profile.y 0.05574(0.0024) | phases.0.lor_size, phases.0.lor_strain, phases.1.lor_size | FLOOR_HIT |
| cucr_cold | floor | 0.5 | 0.227336 | 74 | 0.268 | instrument.profile.u | 0.0903 | CuCr2O4 99.091, CuO 0.909 | profile.x 0.0026519(0.00025); profile.y 0.049189(0.0025) | phases.0.lor_size, phases.0.lor_strain | FLOOR_HIT |
| cucr_cold | floor | 1.5 | 0.254721 | 73 | 0.165 | phases.0.scale | 0.165 | CuCr2O4 99.140, CuO 0.860 | profile.x 0.0055824(0.00029); profile.y 0.016816(0.003) | phases.0.lor_size, phases.0.lor_strain | FLOOR_HIT, RESOLUTION_NOT_POSITIVE |
| cucr_cold | none | protocol | 0.224499 | 95 | 7.27 | phases.0.lor_size | 0.0707 | CuCr2O4 99.100, CuO 0.900 | profile.x 0.00024533; profile.y 0.055739 | - | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT, HIGH_CORRELATION |
| cucr_cold | none | 0.5 | 0.227336 | 82 | 0.269 | instrument.profile.u | 0.0896 | CuCr2O4 99.091, CuO 0.909 | profile.x 0.002651; profile.y 0.049188 | - | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT, HIGH_CORRELATION |
| cucr_cold | none | 1.5 | 0.254721 | 83 | 0.164 | phases.0.scale | 0.164 | CuCr2O4 99.141, CuO 0.859 | profile.x 0.0055829; profile.y 0.016804 | - | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT, HIGH_CORRELATION, RESOLUTION_NOT_POSITIVE |
| cucr_cold | noise | protocol | 0.224506 | 72 | 2.43e-07 | phases.0.cell.a | 2.43e-07 | CuCr2O4 99.103, CuO 0.897 | profile.x 0.0022219; profile.y 0.054323 | - | FLOOR_HIT |

| family | arm | start shift | row | off the widths | row |
|---|---|---|---|---|---|
| lab6cbn | held | 6.15 | phases.0.atoms.La1.biso | 6.15 | phases.0.atoms.La1.biso |
| lab6cbn | floor | 0.045 | instrument.profile.y | 0.0328 | phases.0.atoms.La1.biso |
| lab6cbn | none | 0.0197 | phases.1.atoms.B1.biso | 0.0197 | phases.1.atoms.B1.biso |
| cpd1a | held | 17.2 | phases.2.lor_strain | 1.92 | phases.1.atoms.Zn.biso |
| cpd1a | floor | 14.7 | phases.2.lor_size | 1.54 | phases.1.atoms.Zn.biso |
| cpd1a | none | 0.0451 | instrument.geometry.axial_sl | 0.0451 | instrument.geometry.axial_sl |
| nac | held | 11.9 | instrument.profile.w | 3.27 | phases.0.atoms.Ca1.biso |
| nac | floor | 3.71 | instrument.profile.y | 1.06 | phases.1.atoms.F.biso |
| nac | none | 0.00408 | phases.1.atoms.F.biso | 0.00408 | phases.1.atoms.F.biso |
| cucr_cold | held | 41.3 | phases.0.scale | 41.3 | phases.0.scale |
| cucr_cold | floor | 41.2 | phases.0.scale | 41.2 | phases.0.scale |
| cucr_cold | none | 41.2 | phases.0.scale | 41.2 | phases.0.scale |

## Floor seeds on cpd-1a's state

| hold | FLOOR_SEEDS | Rwp | W esd | gauss_size esds | gauss_strain esds | flat combination over W's column | codes |
|---|---|---|---|---|---|---|---|
| shipped | x1 | 0.162559 | 218 | 218, 218, 218 | 218, 218, 218 | 5.7e-07 | FLOOR_HIT, HIGH_CORRELATION |
| shipped | x10 | 0.162559 | — | —, —, — | —, —, — | 1.6e-07 | COVARIANCE_DIRECTION_DISCARDED, FLOOR_HIT, HIGH_CORRELATION |
| shipped | x0.1 | 0.162559 | 19.2 | 19.2, 19.2, 19.2 | 19.2, 19.2, 19.2 | 5.77e-06 | FLOOR_HIT, HIGH_CORRELATION |
| w_held | x1 | 0.162560 | — | 0.00797, 0.00117, 0.000633 | 0.0333, 0.00351, 0.000599 | 2.61e-06 | FLOOR_HIT, HIGH_CORRELATION |
| w_held | x10 | 0.162560 | — | 0.00797, 0.00117, 0.000633 | 0.0333, 0.00351, 0.000599 | 2.89e-07 | FLOOR_HIT, HIGH_CORRELATION |
| w_held | x0.1 | 0.162560 | — | 0.00797, 0.00117, 0.000633 | 0.0333, 0.00351, 0.000599 | 2.18e-05 | FLOOR_HIT, HIGH_CORRELATION |
