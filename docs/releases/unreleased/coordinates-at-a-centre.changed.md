- A fit whose atoms start about a centre of symmetry the space group lacks now says so.
  A polar phase started at its centrosymmetric parent's coordinates is one, and so is a
  flat molecule lying at right angles to the axis of P 2₁. The pattern has no slope there
  in the coordinates that would break the centre, so the fit converges where it started,
  sometimes at a poor Rwp. The new warning `COORDINATES_AT_A_CENTRE` names those
  coordinates and tells you to start again off the centre. They keep their start value and have
  no esd unless a restraint gives one. Before, the solver followed rounding noise in them: coordinates ended up to
  10¹³ cells away, esds read 10¹², and a rigid body lost a turn the data do measure.
  A few such fits reached the right Rwp by that noise, and now stop at the centre with
  the warning. Distortion-mode amplitudes and magnetic phases are fitted as before.
