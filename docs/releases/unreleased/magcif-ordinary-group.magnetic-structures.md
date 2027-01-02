- `Structure.from_cif` holds an ordinary space group stated in a magnetic CIF to the file's
  magnetic operators. A symbol, a Hall symbol or an operator loop that builds other atoms
  than the operators do is refused, naming both groups. Where the reader recognised it,
  it replaced the operators' group with no message before, and otherwise it was dropped.
  `nuclear_group="file"` reads such a file under the operators' group.
