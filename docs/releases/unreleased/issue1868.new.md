- **A magnetic moment refines on a time-of-flight bank** (issue #1868).
  A commensurate structure stated by its magnetic space group (`Phase.magnetic_symmetry`) now draws its magnetic term on a bank, alone or in a joint fit: |F_⊥|² from the constant-wavelength arm's own function, at s = 1/2d, on the bank's chain (d⁴·sin θ_bank, absorption and extinction at λ_hkl, extinction reading the total |F|²).
  The bank lists the reflections the magnetic group allows and the nuclear one forbids, as a scan does (MnF₂'s (1 0 0), an anti-centred lattice's h+k+l-odd rows).
  `magnetic_lor_size` (K/L in Å⁻¹, as the bank's `lor_size`) and `magnetic_lor_strain` add a Lorentzian to the magnetic lines' γ(d) by the bank's own law, and a joint fit converts the size between a bank and a scan.
  A propagation vector is still refused on a bank, by name; state the order as its magnetic supercell.
