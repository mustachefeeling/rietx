- A fit whose atoms start about a centre of symmetry the space group lacks now says so.
  A polar phase started at its centrosymmetric parent's coordinates is one, and so is a
  flat molecule lying at right angles to the axis of P 2₁. The pattern has no slope there
  that leads off the centre, so the fit can converge about it at a poor Rwp. The new
  warning `COORDINATES_AT_A_CENTRE` names the coordinates that would break the centre and
  tells you to start again off it. A coordinate with no slope of its own keeps its start
  value and has no esd unless a restraint gives one. Before, the solver followed rounding
  noise in them: coordinates ended up to 10¹³ cells away, esds read 10¹², and a rigid body
  lost a turn the data do measure. A few such fits reached the right Rwp by that noise,
  and now stop at the centre with the warning. Distortion-mode amplitudes and magnetic
  phases are fitted as before.
