- `Structure.from_cif` reads the dotted names a macromolecular CIF uses for the symmetry
  symbols, the operator loop, the site label and the anisotropic tensor
  (`_symmetry.space_group_name_H-M`, `_symmetry_equiv.pos_as_xyz`, `_atom_site.id`,
  `_atom_site_anisotrop.U[1][1]`). A serial number in `_atom_site.id` beside
  the labels is not taken for a label. It skipped these names before: an operator loop that
  contradicts the symbol, or an anisotropic tensor, was dropped with no message.
- A CIF whose Hall symbol contradicts its Hermann-Mauguin symbol is refused, naming both,
  unless its symmetry operators show which is right. It was read in the group of the Hall
  symbol before.
- A CIF whose sites have no fractional coordinate, such as one with Cartesian
  coordinates only, is refused. Every atom was placed at 0, 0, 0 before.
